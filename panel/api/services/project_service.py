"""Allowlisted project registry with local verified snapshots."""

import asyncio
import hashlib
import json
import os
import shutil
import tarfile
import tempfile
import uuid
import weakref
from pathlib import Path
from typing import Dict, Iterable, List

from db import get_control_db


SNAPSHOT_DIR = Path(os.getenv("PROJECT_SNAPSHOT_DIR", "/opt/pi-control/project-snapshots"))
DEFAULT_ALLOWED_PARENTS = "/home,/srv,/opt/projects"


def allowed_parents() -> List[Path]:
    configured = os.getenv("PROJECT_ALLOWED_ROOTS", DEFAULT_ALLOWED_PARENTS)
    return [Path(item.strip()).resolve() for item in configured.split(",") if item.strip()]


def ensure_within(path: Path, roots: Iterable[Path]) -> Path:
    resolved = path.resolve()
    if not any(resolved == root or root in resolved.parents for root in roots):
        raise ValueError(f"Path is outside allowed project parents: {resolved}")
    return resolved


async def registered_roots() -> List[Path]:
    db = await get_control_db()
    cursor = await db.execute("SELECT root_path FROM projects WHERE enabled=1")
    return [Path(row[0]).resolve() for row in await cursor.fetchall()]


async def ensure_registered_path(path: str) -> Path:
    roots = await registered_roots()
    if not roots:
        raise PermissionError("No project roots are registered")
    try:
        return ensure_within(Path(path), roots)
    except ValueError as exc:
        raise PermissionError(str(exc)) from exc


_project_locks = weakref.WeakValueDictionary()


def project_lock(root: Path) -> asyncio.Lock:
    return _project_locks.setdefault(str(Path(root).resolve()), asyncio.Lock())


def _protected(relative: Path, excludes: set) -> bool:
    return ".git" in relative.parts or any(p.as_posix() in excludes for p in (relative, *relative.parents))


def _preserve_local_entries(root: Path, staging: Path, excludes: set) -> None:
    # Walk the live tree without following links. An archive cannot supply a
    # replacement for repository metadata or excluded working-tree content.
    def fail(error):
        raise error

    for directory, dirs, files in os.walk(root, onerror=fail):
        for name in dirs[:] + files:
            source = Path(directory) / name
            relative = source.relative_to(root)
            if not (_protected(relative, excludes) or source.is_symlink()):
                continue
            if name in dirs:
                dirs.remove(name)
            dest = staging / relative
            dest.parent.mkdir(parents=True, exist_ok=True)
            if dest.exists():
                raise ValueError(f"Snapshot conflicts with preserved local path: {relative}")
            if source.is_symlink():
                dest.symlink_to(os.readlink(source))
            elif source.is_dir():
                shutil.copytree(source, dest, symlinks=True)
            else:
                shutil.copy2(source, dest, follow_symlinks=False)


class ProjectService:
    async def create_snapshot(self, project_id: str, user_id: int) -> Dict:
        project = await self._project(project_id)
        async with project_lock(project["root_path"]):
            return await self._create_snapshot(project, user_id)

    async def _create_snapshot(self, project: Dict, user_id: int) -> Dict:
        project_id = project["id"]
        root = Path(project["root_path"])
        if not root.is_dir():
            raise FileNotFoundError(f"Project root not found: {root}")
        excludes = set(project["excludes"])
        SNAPSHOT_DIR.mkdir(parents=True, exist_ok=True)
        snapshot_id = str(uuid.uuid4())
        filename = f"{project_id}-{snapshot_id}.tar.gz"
        target = SNAPSHOT_DIR / filename
        temporary = target.with_suffix(".tmp")

        def excluded(tar_info: tarfile.TarInfo):
            if _protected(Path(tar_info.name), excludes) or not (tar_info.isdir() or tar_info.isfile()):
                return None
            return tar_info

        def write_archive():
            try:
                with tarfile.open(temporary, "w:gz") as archive:
                    archive.add(root, arcname=".", recursive=True, filter=excluded)
                checksum = self._checksum(temporary)
                os.replace(temporary, target)
                return checksum
            finally:
                temporary.unlink(missing_ok=True)

        if SNAPSHOT_DIR.resolve().is_relative_to(root.resolve()):
            raise ValueError("Snapshot storage must be outside the project directory")
        checksum = await asyncio.to_thread(write_archive)
        manifest = {
            "version": 1,
            "project_id": project_id,
            "project_name": project["name"],
            "root_path": str(root),
            "excludes": sorted(excludes),
        }
        db = await get_control_db()
        await db.execute(
            """INSERT INTO project_snapshots
               (id, project_id, filename, checksum, size_bytes, manifest_json, created_by)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (snapshot_id, project_id, filename, checksum, target.stat().st_size, json.dumps(manifest), user_id),
        )
        await db.commit()
        return {"id": snapshot_id, "filename": filename, "checksum": checksum, "size_bytes": target.stat().st_size, "manifest": manifest}

    async def restore_snapshot(self, project_id: str, snapshot_id: str, confirmation: str, user_id: int) -> Dict:
        project = await self._project(project_id)
        async with project_lock(project["root_path"]):
            return await self._restore_snapshot(project, snapshot_id, confirmation, user_id)

    async def _restore_snapshot(self, project: Dict, snapshot_id: str, confirmation: str, user_id: int) -> Dict:
        project_id = project["id"]
        if confirmation != project["name"]:
            raise ValueError("Confirmation must exactly match the project name")
        db = await get_control_db()
        cursor = await db.execute(
            "SELECT filename, checksum, manifest_json FROM project_snapshots WHERE id=? AND project_id=?",
            (snapshot_id, project_id),
        )
        row = await cursor.fetchone()
        if not row:
            raise FileNotFoundError("Snapshot not found")
        archive_path = SNAPSHOT_DIR / row[0]
        if not archive_path.is_file() or await asyncio.to_thread(self._checksum, archive_path) != row[1]:
            raise ValueError("Snapshot checksum validation failed")

        pre_restore = await self._create_snapshot(project, user_id)
        excludes = set(project["excludes"]) | set(json.loads(row[2] or "{}").get("excludes", []))
        root = Path(project["root_path"])
        await asyncio.to_thread(self._restore_tree, archive_path, root, excludes)
        return {"restored": True, "snapshot_id": snapshot_id, "pre_restore_snapshot_id": pre_restore["id"]}

    def _restore_tree(self, archive_path: Path, root: Path, excludes: set) -> None:
        parent = root.parent
        staging = Path(tempfile.mkdtemp(prefix=f".{root.name}.restore-", dir=parent))
        previous = parent / f".{root.name}.previous-{uuid.uuid4().hex[:8]}"
        try:
            with tarfile.open(archive_path, "r:gz") as archive:
                self._safe_extract(archive, staging, excludes)
            _preserve_local_entries(root, staging, excludes)
            if root.exists():
                os.replace(root, previous)
            os.replace(staging, root)
            if previous.exists():
                shutil.rmtree(previous)
        except Exception:
            if not root.exists() and previous.exists():
                os.replace(previous, root)
            shutil.rmtree(staging, ignore_errors=True)
            raise

    async def _project(self, project_id: str) -> Dict:
        db = await get_control_db()
        cursor = await db.execute(
            "SELECT id, name, root_path, excludes_json FROM projects WHERE id=? AND enabled=1",
            (project_id,),
        )
        row = await cursor.fetchone()
        if not row:
            raise FileNotFoundError("Project not found")
        return {"id": row[0], "name": row[1], "root_path": row[2], "excludes": json.loads(row[3] or "[]")}

    @staticmethod
    def _checksum(path: Path) -> str:
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()

    @staticmethod
    def _safe_extract(archive: tarfile.TarFile, target: Path, excludes=frozenset()) -> None:
        target_resolved = target.resolve()
        selected = []
        for member in archive.getmembers():
            member_path = (target / member.name).resolve()
            if member_path != target_resolved and target_resolved not in member_path.parents:
                raise ValueError("Unsafe path in project snapshot")
            if Path(member.name).is_absolute() or ".." in Path(member.name).parts:
                raise ValueError("Unsafe path in project snapshot")
            if not (member.isdir() or member.isfile()):
                raise ValueError("Only regular files and directories are allowed in project snapshots")
            if not _protected(Path(member.name), excludes):
                selected.append(member)
        archive.extractall(target, members=selected, filter="data")


project_service = ProjectService()
