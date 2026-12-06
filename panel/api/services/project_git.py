"""Git operations on a registered working tree with a panel-owned SSH identity."""

import base64
import contextlib
import fcntl
import hashlib
import os
import re
import selectors
import shlex
import signal
import stat
import subprocess
import tempfile
import time
from pathlib import Path

from config import settings

SAFE_PATH = "/usr/bin:/bin:/usr/local/bin"
HOST = r"[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?"
REMOTE = re.compile(rf"(?:(https)://({HOST})/|(?:ssh://git@({HOST})/|git@({HOST}):))([A-Za-z0-9_./-]+)")
BRANCH = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_./-]{0,199}")
READS = {"open", "diff", "staged-diff", "history", "branches"}
MUTATIONS = {"init", "clone", "set-origin", "stage", "unstage", "commit", "switch", "create-branch", "fetch", "pull", "push"}


def state_dir():
    path = Path(settings.database_path).resolve().parent / "project-git"
    path.mkdir(mode=0o700, exist_ok=True)
    return path


@contextlib.contextmanager
def locked(name):
    digest = hashlib.sha256(str(name).encode()).hexdigest()
    with (state_dir() / (digest + ".lock")).open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ValueError("Another Git operation is running") from exc
        yield


def run(args, cwd=None, extra=None, limit=2_000_000, timeout=90):
    env = {"PATH": SAFE_PATH, "HOME": "/dev/null", "LC_ALL": "C",
           "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null",
           "GIT_ATTR_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0",
           "GIT_LITERAL_PATHSPECS": "1", "GIT_ALLOW_PROTOCOL": "https:ssh",
           **(extra or {})}
    deadline = time.monotonic() + timeout
    output = bytearray()
    error = bytearray()
    with subprocess.Popen(args, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True) as proc:
        try:
            with selectors.DefaultSelector() as streams:
                streams.register(proc.stdout, selectors.EVENT_READ, output)
                streams.register(proc.stderr, selectors.EVENT_READ, error)
                while streams.get_map():
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise ValueError("Git operation timed out")
                    for key, _ in streams.select(remaining):
                        chunk = os.read(key.fd, 65536)
                        if not chunk:
                            streams.unregister(key.fd)
                        elif key.data is error:
                            error.extend(chunk[:max(0, 2048 - len(error))])
                        elif len(output) + len(chunk) > limit:
                            raise ValueError("Git output exceeds the display limit")
                        else:
                            output.extend(chunk)
            proc.wait(timeout=max(0, deadline - time.monotonic()))
        except (ValueError, subprocess.TimeoutExpired) as exc:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(proc.pid, signal.SIGKILL)
            if isinstance(exc, subprocess.TimeoutExpired):
                raise ValueError("Git operation timed out") from exc
            raise
        if proc.returncode:
            raise ValueError(error.decode("utf8", "replace").strip() or "Git operation failed")
        return output.decode("utf8", "replace")


def remote_parts(url):
    match = REMOTE.fullmatch(url)
    if not match or any(p in ("", ".", "..") for p in match[5].split("/")):
        raise ValueError("Enter an HTTPS repository URL or a git@host SSH repository URL")
    return match[2] or match[3] or match[4], bool(match[1])


def identity(create=False):
    key = state_dir() / "id_ed25519"
    with locked("ssh-identity"):
        if create and not key.exists():
            run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "pi-control-projects", "-f", str(key)])
        public = key.with_suffix(".pub")
        return {"public_key": public.read_text().strip() if public.exists() else None}


def host_key(host, fingerprint=""):
    if not re.fullmatch(HOST, host):
        raise ValueError("Invalid SSH hostname")
    scanned = run(["ssh-keyscan", "-T", "5", "-t", "ed25519", host], timeout=12)
    for line in scanned.splitlines():
        fields = line.split()
        if len(fields) == 3 and fields[1] == "ssh-ed25519":
            digest = hashlib.sha256(base64.b64decode(fields[2], validate=True)).digest()
            actual = "SHA256:" + base64.b64encode(digest).decode().rstrip("=")
            if fingerprint:
                if actual != fingerprint:
                    raise ValueError("The server fingerprint differs from the confirmed fingerprint")
                with locked("host:" + host.lower()):
                    target = state_dir() / ("known-" + host.lower())
                    with tempfile.NamedTemporaryFile(dir=state_dir(), mode="w", delete=False) as tmp:
                        tmp.write(f"{host.lower()} ssh-ed25519 {fields[2]}\n")
                    os.replace(tmp.name, target)
            return {"host": host, "fingerprint": actual, "confirmed": bool(fingerprint)}
    raise ValueError("No Ed25519 host key was returned")


def transport(url):
    host, https = remote_parts(url)
    if https:
        return {"GIT_ALLOW_PROTOCOL": "https"}
    key = state_dir() / "id_ed25519"
    hosts = state_dir() / ("known-" + host.lower())
    if not key.exists() or not hosts.exists():
        raise ValueError("Generate the project SSH key and confirm the server fingerprint first")
    ssh = ["ssh", "-F", "/dev/null", "-i", str(key), "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes",
           "-o", "StrictHostKeyChecking=yes", "-o", "GlobalKnownHostsFile=/dev/null",
           "-o", "UserKnownHostsFile=" + str(hosts)]
    return {"GIT_ALLOW_PROTOCOL": "ssh", "GIT_SSH_COMMAND": shlex.join(ssh)}


def inspect_repo(root):
    meta = root / ".git"
    if not meta.is_dir() or meta.is_symlink():
        raise ValueError("Open a standalone Git working tree or initialize this directory")
    for directory, dirs, files in os.walk(meta):
        for name in dirs + files:
            entry = Path(directory) / name
            info = entry.lstat()
            if stat.S_ISDIR(info.st_mode):
                continue
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise ValueError("Linked or special Git metadata is unsupported")
    for name in ("commondir", "objects/info/alternates", "objects/info/http-alternates", "modules", "worktrees"):
        if (meta / name).exists():
            raise ValueError("External Git object stores, submodules and linked worktrees are unsupported")
    config = run(["git", "config", "--no-includes", "--file", str(meta / "config"), "--null", "--list"], cwd="/")
    origin = None
    for item in config.split("\0"):
        if not item:
            continue
        key, _, value = item.partition("\n")
        if key == "remote.origin.url":
            if origin is not None:
                raise ValueError("Multiple origin URLs are unsupported")
            remote_parts(value)
            origin = value
        elif key == "remote.origin.fetch" and value == "+refs/heads/*:refs/remotes/origin/*":
            continue
        elif key == "core.repositoryformatversion" and value == "0":
            continue
        elif key == "core.bare" and value == "false":
            continue
        elif key in {"core.filemode", "core.logallrefupdates", "core.ignorecase", "core.precomposeunicode", "core.symlinks"} and value in {"true", "false"}:
            continue
        elif re.fullmatch(r"branch\..+\.remote", key) and value == "origin":
            continue
        elif re.fullmatch(r"branch\..+\.merge", key) and value.startswith("refs/heads/") and BRANCH.fullmatch(value[11:]):
            continue
        elif key in {"user.name", "user.email"}:
            continue
        else:
            raise ValueError("Repository has unsupported local Git configuration")
    return origin


def execute(root, action, value="", actor="Panel user"):
    with locked(root):
        return _execute(root, action, value, actor)


def _execute(root, action, value, actor):
    base = ["git", "-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false", "-c", "gc.auto=0",
            "-c", "maintenance.auto=false", "-c", "http.followRedirects=false", "-c", "credential.helper=",
            "-c", "submodule.recurse=false", "-c", "init.defaultBranch=main"]
    def git(*args, extra=None):
        return run(base + list(args), root, {"GIT_CEILING_DIRECTORIES": str(root.parent), **(extra or {})})

    if action in {"init", "clone"}:
        if os.path.lexists(root / ".git"):
            raise ValueError("This directory already contains Git metadata")
        if action == "init":
            git("init", "--template=", "--", ".")
        else:
            if any(root.iterdir()):
                raise ValueError("Clone requires an empty registered directory")
            git("clone", "--template=", "--", value, ".", extra=transport(value))
        return {"operation": action}
    if action == "open" and not os.path.lexists(root / ".git"):
        return {"repository": False}
    origin = inspect_repo(root)
    if action == "open":
        status = git("status", "--porcelain=v1", "-z", "--no-renames", "--untracked-files=all", "--ignore-submodules=all")
        return {"repository": True, "origin": origin, "branch": git("branch", "--show-current").strip(),
                "files": [{"index": s[0], "worktree": s[1], "path": s[3:]} for s in status.split("\0") if s]}
    if action in {"stage", "unstage", "diff", "staged-diff"}:
        if value and (Path(value).is_absolute() or any(p in {"", ".", "..", ".git"} for p in value.lower().split("/")) or "\0" in value):
            raise ValueError("Invalid repository-relative file path")
        if action in {"stage", "unstage"} and not value:
            raise ValueError("Select a file")
        paths = ["--", value] if value else ["--"]
        if action == "stage":
            git("add", *paths)
        elif action == "unstage":
            # Reset also handles files staged before the first commit.
            git("reset", "--quiet", *paths)
        else:
            staged = ["--cached"] if action == "staged-diff" else []
            return {"text": git("diff", "--no-ext-diff", "--no-textconv", "--ignore-submodules=all", *staged, *paths)}
    elif action == "set-origin":
        remote_parts(value)
        git("remote", *(["set-url"] if origin else ["add"]), "origin", value)
    elif action == "commit":
        if not value.strip():
            raise ValueError("Enter a commit message")
        git("-c", "user.name=" + actor, "-c", "user.email=panel@localhost", "commit", "-m", value)
    elif action == "history":
        if not git("branch", "--list").strip() and git("branch", "--show-current").strip():
            return {"text": ""}
        return {"text": git("log", "-50", "--format=%h  %ad  %an  %s", "--date=short")}
    elif action == "branches":
        return {"branches": git("branch", "--format=%(refname:short)").splitlines()}
    elif action in {"switch", "create-branch"}:
        validate_branch(value, git)
        git("switch", *(["-c"] if action == "create-branch" else ["--no-guess"]), value)
    elif action in {"fetch", "pull", "push"}:
        if not origin:
            raise ValueError("No origin remote is configured")
        env = transport(origin)
        if action == "fetch":
            git("fetch", "--no-recurse-submodules", "origin", extra=env)
        else:
            branch = git("branch", "--show-current").strip()
            validate_branch(branch, git)
            if action == "pull":
                git("pull", "--ff-only", "--no-rebase", "--no-recurse-submodules", "origin", branch, extra=env)
            else:
                git("push", "--no-recurse-submodules", "origin", "refs/heads/" + branch, extra=env)
    else:
        raise ValueError("Unknown Git operation")
    return {"operation": action}


def validate_branch(branch, git):
    if not BRANCH.fullmatch(branch):
        raise ValueError("Invalid local branch name")
    git("check-ref-format", "--branch", branch)
