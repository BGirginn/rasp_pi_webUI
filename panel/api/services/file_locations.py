"""File locations available to the API process in its own mount namespace."""

import hashlib
import os
import pwd
import sys
from pathlib import Path

from services.agent_client import agent_client


def sensitive(name):
    value = name.casefold()
    return (
        value in {"project-git", ".git", ".ssh", ".gnupg", ".aws", ".config", ".kube", ".docker",
                  ".netrc", ".npmrc", ".pypirc", ".git-credentials", ".local", ".codex",
                  ".bash_history", ".zsh_history", ".password-store", "credentials.json",
                  "token.json", "secrets.json", "keyring", "id_rsa", "id_ed25519"}
        or value.startswith((".env", "id_ecdsa", "id_dsa"))
        or value.endswith((".pem", ".key", ".p12", ".pfx", ".kdbx"))
    )


def user_folders():
    if sys.platform != "linux":
        return []
    folders = []
    for account in pwd.getpwall():
        home = Path(account.pw_dir)
        if home.parent != Path("/home") or account.pw_uid < 1000 or home.is_symlink():
            continue
        for name in ("Desktop", "Documents", "Downloads", "Pictures", "Music", "Videos", "Public", "Projects"):
            folder = home / name
            if folder.is_dir() and not folder.is_symlink():
                folders.append(folder)
    return folders


def external_path(path):
    return any(Path(root) in Path(path).parents or Path(path) == Path(root)
               for root in ("/mnt", "/media", "/run/media"))


def mount_id(fd):
    for line in Path(f"/proc/self/fdinfo/{fd}").read_text().splitlines():
        if line.startswith("mnt_id:"):
            return line.split()[1]
    raise PermissionError("Mount identity unavailable")


async def storage_inventory():
    return await agent_client.call("storage.list")


async def volume_locations(disks=None):
    if disks is None:
        disks = await storage_inventory()
    locations = []
    for disk in disks:
        if disk.get("system"):
            continue
        for volume in disk.get("partitions", []):
            for mount in volume.get("mount_points", []):
                if not external_path(mount) or Path(mount).resolve() != Path(mount):
                    continue
                try:
                    fd = os.open(mount, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
                    try:
                        device = os.fstat(fd).st_dev
                        if f"{os.major(device)}:{os.minor(device)}" != volume.get("major_minor"):
                            continue
                        mounted = mount_id(fd)
                        read_only = bool(os.fstatvfs(fd).f_flag & os.ST_RDONLY)
                    finally:
                        os.close(fd)
                except (OSError, PermissionError):
                    continue
                identity = "|".join([disk["fingerprint"], volume["path"], volume.get("uuid") or "", mounted])
                locations.append({"path": mount, "label": volume.get("label") or volume["name"],
                                  "kind": "volume", "fingerprint": disk["fingerprint"], "uuid": volume.get("uuid"), "identity": hashlib.sha256(identity.encode()).hexdigest(),
                                  "mount_id": mounted, "read_only": read_only or disk["read_only"] or volume["read_only"]})
    return locations
