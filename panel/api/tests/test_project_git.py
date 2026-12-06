import hashlib
import base64
import subprocess
from unittest.mock import patch

import pytest

from services import project_git as git


@pytest.fixture
def checkout(tmp_path, monkeypatch):
    monkeypatch.setattr(git.settings, "database_path", str(tmp_path / "control.db"))
    root = tmp_path / "work"
    root.mkdir()
    return root


def test_local_workflow(checkout):
    def action(name, value=""):
        return git.execute(checkout, name, value, "Operator")
    assert action("open") == {"repository": False}
    action("init")
    assert action("history")["text"] == ""
    file = checkout / "-notes with spaces"
    file.write_text("first\n")
    assert action("open")["files"][0]["worktree"] == "?"
    action("stage", file.name)
    assert "+first" in action("staged-diff", file.name)["text"]
    action("unstage", file.name)
    assert action("open")["files"][0]["index"] == "?"
    action("stage", file.name)
    action("commit", "Initial commit")
    assert "Initial commit" in action("history")["text"]
    action("create-branch", "feature/work")
    assert set(action("branches")["branches"]) == {"main", "feature/work"}
    action("switch", "main")
    file.write_text("second\n")
    assert "+second" in action("diff", file.name)["text"]
    with pytest.raises(ValueError):
        action("stage", "../outside")
    with pytest.raises(ValueError):
        action("create-branch", "--bad")
    with git.locked(checkout), pytest.raises(ValueError, match="running"):
        action("open")


def test_remote_workflow(checkout, tmp_path, monkeypatch):
    remote = tmp_path / "origin.git"
    subprocess.run(["git", "init", "--bare", "--initial-branch=main", str(remote)], check=True)
    url = "https://example.test/team/project.git"

    # Keep the production URL/config validation and substitute a local transport.
    monkeypatch.setattr(git, "transport", lambda incoming: {
        "GIT_ALLOW_PROTOCOL": "file", "GIT_CONFIG_COUNT": "1",
        "GIT_CONFIG_KEY_0": "url." + remote.as_uri() + ".insteadOf", "GIT_CONFIG_VALUE_0": incoming,
    })
    git.execute(checkout, "init")
    git.execute(checkout, "set-origin", url)
    (checkout / "a").write_text("1")
    git.execute(checkout, "stage", "a")
    git.execute(checkout, "commit", "first")
    git.execute(checkout, "push")
    clone = tmp_path / "clone"
    clone.mkdir()
    git.execute(clone, "clone", url)
    (clone / "a").write_text("2")
    git.execute(clone, "stage", "a")
    git.execute(clone, "commit", "second")
    git.execute(clone, "push")
    git.execute(checkout, "fetch")
    git.execute(checkout, "pull")
    assert (checkout / "a").read_text() == "2"
    for repo, filename in ((checkout, "local"), (clone, "remote")):
        (repo / filename).write_text(filename)
        git.execute(repo, "stage", filename)
        git.execute(repo, "commit", filename)
    git.execute(clone, "push")
    with pytest.raises(ValueError):
        git.execute(checkout, "pull")
    assert not (checkout / "remote").exists()


def test_rejects_unsafe_metadata_and_configs(checkout):
    git.execute(checkout, "init")
    metadata = checkout / ".git"
    (metadata / "info").mkdir(exist_ok=True)
    (metadata / "info" / "outside").symlink_to(checkout.parent)
    with pytest.raises(ValueError, match="metadata"):
        git.execute(checkout, "open")
    (metadata / "info" / "outside").unlink()
    with (metadata / "config").open("a") as out:
        out.write("\n[include]\n path = /etc/gitconfig\n")
    with pytest.raises(ValueError, match="unsupported local Git configuration"):
        git.execute(checkout, "open")
    for url in ["file:///tmp/work", "https://user:token@example.org/project", "ext::command", "git@-option:repo"]:
        with pytest.raises(ValueError):
            git.transport(url)


def test_ssh_identity_and_confirmed_pin(checkout):
    key = git.identity(True)["public_key"]
    assert key.startswith("ssh-ed25519 ")
    assert git.identity(True)["public_key"] == key
    url = "git@example.org:team/project.git"
    with pytest.raises(ValueError, match="fingerprint"):
        git.transport(url)
    host_key = key.split()[1]
    fingerprint = "SHA256:" + base64.b64encode(hashlib.sha256(base64.b64decode(host_key)).digest()).decode().rstrip("=")
    with patch.object(git, "run", return_value=f"example.org ssh-ed25519 {host_key}"):
        assert git.host_key("example.org")["confirmed"] is False
        with pytest.raises(ValueError, match="differs"):
            git.host_key("example.org", "incorrect")
        assert git.host_key("example.org", fingerprint)["confirmed"]
    assert "StrictHostKeyChecking=yes" in git.transport(url)["GIT_SSH_COMMAND"]


@pytest.mark.asyncio
async def test_api_records_jobs_and_enforces_remote_role(checkout, monkeypatch):
    import aiosqlite
    from fastapi import HTTPException
    from routers import project_git as routes
    from services import project_service

    monkeypatch.setenv("PROJECT_ALLOWED_ROOTS", str(checkout.parent))
    admin = {"id": 1, "role": "admin", "username": "owner"}
    operator = {"id": 2, "role": "operator", "username": "operator"}
    async with aiosqlite.connect(":memory:") as db:
        await db.executescript("""
            CREATE TABLE projects(id, name, root_path, excludes_json, enabled);
            CREATE TABLE jobs(id, name, type, state, config_json, started_by, started_at,
                              cancellable, error, progress, result_json, completed_at);
            CREATE TABLE audit_log(user_id, action, details);
        """)
        await db.execute("INSERT INTO projects VALUES ('app', 'app', ?, '[]', 1)", (str(checkout),))

        async def get_db():
            return db
        monkeypatch.setattr(routes, "get_control_db", get_db)
        monkeypatch.setattr(project_service, "get_control_db", get_db)
        result = await routes.change_repository("app", "init", routes.GitInput(), admin)
        assert (await routes.read_repository("app", "open", "", admin))["repository"]
        with pytest.raises(HTTPException) as forbidden:
            await routes.change_repository("app", "push", routes.GitInput(), operator)
        assert forbidden.value.status_code == 403
        with pytest.raises(HTTPException):
            await routes.change_repository("app", "switch", routes.GitInput(value="missing"), operator)
        rows = await (await db.execute("SELECT id,state FROM jobs ORDER BY rowid")).fetchall()
        assert rows[0] == (result["job_id"], "completed")
        assert rows[1][1] == "failed"
        assert len(rows) == 2
