"""Project-scoped Git workbench and admin SSH setup."""

import asyncio
import json
import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from db import get_control_db
from routers.auth import get_current_user, require_role
from services import project_git as git
from services.project_service import allowed_parents, ensure_within, project_service, project_lock

router = APIRouter()


class GitInput(BaseModel):
    value: str = Field(default="", max_length=4096)


class HostInput(BaseModel):
    host: str = Field(min_length=1, max_length=253)
    fingerprint: str = Field(default="", max_length=100)


async def invoke(func, *args):
    try:
        return await asyncio.to_thread(func, *args)
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc))
    except (ValueError, OSError) as exc:
        raise HTTPException(400, str(exc))


@router.get("/git/ssh-key")
async def public_key(user: dict = Depends(require_role("admin"))):
    return await invoke(git.identity)


@router.post("/git/ssh-key")
async def generate_key(user: dict = Depends(require_role("admin"))):
    return await invoke(git.identity, True)


@router.post("/git/ssh-host")
async def pin_host(request: HostInput, user: dict = Depends(require_role("admin"))):
    return await invoke(git.host_key, request.host, request.fingerprint)


async def project_root(project_id):
    try:
        project = await project_service._project(project_id)
        root = Path(project["root_path"])
        if root != ensure_within(root, allowed_parents()) or not root.is_dir():
            raise ValueError("Registered directory moved or is unavailable")
        return root
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc))
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@router.get("/{project_id}/git/{operation}")
async def read_repository(project_id: str, operation: str, path: str = "", user: dict = Depends(get_current_user)):
    if operation not in git.READS:
        raise HTTPException(404, "Unknown Git view")
    root = await project_root(project_id)
    async with project_lock(root):
        return await invoke(git.execute, root, operation, path)


@router.post("/{project_id}/git/{operation}")
async def change_repository(project_id: str, operation: str, request: GitInput,
                            user: dict = Depends(require_role("operator", "admin"))):
    if operation not in git.MUTATIONS:
        raise HTTPException(404, "Unknown Git operation")
    if operation in {"set-origin", "clone", "push"} and user["role"] != "admin":
        raise HTTPException(403, "Administrator role required for this remote operation")
    root = await project_root(project_id)
    job_id = uuid.uuid4().hex
    db = await get_control_db()
    async with project_lock(root):
        await db.execute(
            """INSERT INTO jobs (id, name, type, state, config_json, started_by, started_at, cancellable)
               VALUES (?, ?, 'project_git', 'running', ?, ?, CURRENT_TIMESTAMP, 0)""",
            (job_id, f"Git {operation} · {project_id}", json.dumps({"project_id": project_id, "operation": operation}), user["id"]),
        )
        await db.commit()
        try:
            result = await invoke(git.execute, root, operation, request.value, user.get("username") or "Panel user")
        except Exception as exc:
            detail = str(getattr(exc, "detail", exc))
            await db.execute("UPDATE jobs SET state='failed', error=?, completed_at=CURRENT_TIMESTAMP WHERE id=?", (detail, job_id))
            await db.commit()
            raise
        await db.execute("UPDATE jobs SET state='completed', progress=100, result_json=?, completed_at=CURRENT_TIMESTAMP WHERE id=?",
                         (json.dumps(result), job_id))
        await db.execute("INSERT INTO audit_log (user_id, action, details) VALUES (?, ?, ?)",
                         (user["id"], "project.git." + operation, json.dumps({"project_id": project_id, "job_id": job_id})))
        await db.commit()
        return {**result, "job_id": job_id}
