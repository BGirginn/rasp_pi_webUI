import asyncio
import subprocess

import aiosqlite
import pytest

from services import project_service as projects


@pytest.mark.asyncio
async def test_restore_preserves_git_and_excluded_content(tmp_path, monkeypatch):
    root = tmp_path / "work"
    root.mkdir()
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    (root / "readme").write_text("first")
    subprocess.run(["git", "-C", str(root), "add", "readme"], check=True)
    subprocess.run(["git", "-C", str(root), "-c", "user.name=test", "-c",
                    "user.email=test@localhost", "commit", "-qm", "first"], check=True)
    head = ["git", "-C", str(root), "rev-parse", "HEAD"]
    commit = subprocess.check_output(head)
    monkeypatch.setattr(projects, "SNAPSHOT_DIR", tmp_path / "archives")

    async with aiosqlite.connect(":memory:") as db:
        await db.executescript("""
            CREATE TABLE projects(id, name, root_path, excludes_json, enabled);
            CREATE TABLE project_snapshots(id, project_id, filename, checksum, size_bytes,
                                          manifest_json, created_by);
        """)
        await db.execute("INSERT INTO projects VALUES ('p', 'work', ?, ?, 1)",
                         (str(root), '[".git", "build/cache"]'))
        async def get_db():
            return db
        monkeypatch.setattr(projects, "get_control_db", get_db)
        snapshot = await projects.project_service.create_snapshot("p", 1)
        (root / "readme").write_text("changed")
        cache = root / "build" / "cache"
        cache.mkdir(parents=True)
        (cache / "current").write_text("keep")
        (root / "extra").write_text("delete on restore")
        await asyncio.wait_for(projects.project_service.restore_snapshot("p", snapshot["id"], "work", 1), 5)
        assert (root / "readme").read_text() == "first"
        assert not (root / "extra").exists()
        assert (cache / "current").read_text() == "keep"
        assert subprocess.check_output(head) == commit
