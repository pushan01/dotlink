"""Validate storage and encryption configuration before opening writable SQLite."""

import base64
import binascii
import json
import os
from pathlib import Path
import sqlite3
import sys
from contextlib import closing

from cryptography.fernet import Fernet, InvalidToken

DBS = ("messages.sqlite", "access.sqlite")
MARKER = ".dotlink-external-key"


def mounted(path):
    if os.path.ismount(path):
        return True
    # Linux bind mounts may share their parent device.
    if sys.platform.startswith("linux"):
        try:
            escaped = (
                str(path)
                .replace(chr(92), r"\134")
                .replace(" ", r"\040")
                .replace("\t", r"\011")
                .replace("\n", r"\012")
            )
            with Path("/proc/self/mountinfo").open() as lines:
                return any(line.split()[4] == escaped for line in lines)
        except (OSError, IndexError):
            return False
    return False


def mount_root():
    value = os.getenv("DOTLINK_MOUNT")
    if value is None and os.getenv("RENDER", "").lower() == "true":
        value = "/var/data"
    if value is None:
        return None
    mount = Path(value)
    if (
        not mount.is_absolute()
        or mount == Path("/")
        or mount.resolve() != mount
        or not mount.is_dir()
        or not mounted(mount)
    ):
        raise RuntimeError("DOTLINK_MOUNT must be a mounted persistent directory")
    return mount


def validate_path(path, mount):
    if mount and (
        not path.is_absolute()
        or path.resolve() != path
        or path == mount
        or not path.is_relative_to(mount)
    ):
        raise RuntimeError(
            "data directory must be below DOTLINK_MOUNT without symlinks"
        )


def external_box(mount):
    key = os.getenv("DOTLINK_MASTER_KEY")
    if key is None:
        return None
    try:
        raw = base64.b64decode(key, altchars=b"-_", validate=True)
        if len(raw) != 32 or key.encode() not in (
            base64.b64encode(raw),
            base64.urlsafe_b64encode(raw),
        ):
            raise ValueError()
        return Fernet(base64.urlsafe_b64encode(raw))
    except (ValueError, binascii.Error):
        raise RuntimeError(
            "DOTLINK_MASTER_KEY must be a base64-encoded 32-byte key"
        ) from None


def verify(root, box, *, require_owner=True):
    for name in DBS:
        path = root / name
        if not path.is_file() or path.is_symlink() or not path.stat().st_size:
            raise RuntimeError("incomplete DotLink database pair")
        with closing(
            sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
        ) as db:
            if db.execute("pragma user_version").fetchone()[0] > 1:
                raise RuntimeError("newer schema")
            db.execute("select k from kv limit 1")
            if name == "access.sqlite":
                row = db.execute("select v from kv where k='owner_id'").fetchone()
                if not row and not require_owner:
                    row = db.execute("select v from kv limit 1").fetchone()
                    if not row:
                        continue
                if not row:
                    raise RuntimeError("missing encrypted owner identity")
                try:
                    value = json.loads(box.decrypt(row[0]))
                    if require_owner and (not isinstance(value, str) or not value):
                        raise ValueError()
                except (InvalidToken, ValueError, TypeError):
                    raise RuntimeError(
                        "master key does not match access database"
                    ) from None


def default_home():
    legacy = Path.home() / "Library/Application Support/DotLink"
    return legacy if legacy.exists() else Path.home() / ".dotlink"


def prepare(path=None):
    mount = mount_root()
    box = external_box(mount)
    root = Path(
        path
        or os.getenv("DOTLINK_DATA_DIR")
        or os.getenv("DOTLINK_HOME")
        or (mount / "dotlink" if mount else default_home())
    )
    validate_path(root, mount)
    if root.is_symlink() or (root.exists() and root.stat().st_mode & 0o077):
        raise PermissionError("private directory required")
    k = root / "master.key"
    marker = root / MARKER
    existing = any((root / name).exists() or (root / name).is_symlink() for name in DBS)
    if not existing and (
        marker.exists() or k.exists() or (box and root.is_dir() and any(root.iterdir()))
    ):
        raise RuntimeError("refusing to initialize over existing storage")
    if k.is_symlink() or marker.is_symlink():
        raise PermissionError("unsafe key path")
    external = box is not None
    if external:
        if k.exists():
            raise RuntimeError(
                "conflicting key sources: use a separate restored directory"
            )
    elif marker.exists() or (existing and not k.exists()):
        raise RuntimeError("missing key")
    elif k.exists():
        box = Fernet(k.read_bytes())
    if existing:
        verify(root, box, require_owner=external)
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    if external:
        if not marker.exists():
            marker.touch(mode=0o600, exist_ok=False)
    elif box is None:
        with k.open("xb") as f:
            os.fchmod(f.fileno(), 0o600)
            key = Fernet.generate_key()
            f.write(key)
        box = Fernet(key)
    return root, box, external, mount
