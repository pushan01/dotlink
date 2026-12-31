"""Local encrypted snapshots. Restore stages a new directory, never swaps live data."""

from pathlib import Path
from io import BytesIO
import os
import sqlite3
import logging
import zipfile
import tempfile
import shutil
from datetime import datetime
from .store import uid, now

from . import persistence
from .persistence import DBS


def folder(s):
    root = s.root / "backups"
    root.mkdir(mode=0o700, exist_ok=True)
    if root.is_symlink() or root.stat().st_mode & 0o077:
        raise PermissionError("backup directory must be private")
    return root


def capture(s):
    buf = BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        with s.tx():
            # Hold the writer reservation on both databases for a common snapshot.
            for name in DBS:
                src = sqlite3.connect(
                    (s.root / name).resolve().as_uri() + "?mode=ro", uri=True
                )
                dst = sqlite3.connect(":memory:")
                try:
                    src.backup(dst)
                    z.writestr(name, dst.serialize())
                finally:
                    dst.close()
                    src.close()
    return s.box.encrypt(buf.getvalue())


def unpack(box, data, target):
    with zipfile.ZipFile(BytesIO(box.decrypt(data))) as z:
        if z.namelist() != list(DBS):
            raise ValueError("invalid archive")
        for name in DBS:
            f = target / name
            with f.open("xb") as out:
                out.write(z.read(name))
            f.chmod(0o600)
            db = sqlite3.connect(f)
            try:
                if db.execute("pragma integrity_check").fetchall() != [("ok",)]:
                    raise ValueError("integrity")
                db.execute("select k from kv limit 1")
            finally:
                db.close()

    persistence.verify(target, box)


def save(s, auto=False):
    root = folder(s)
    prefix = "daily" if auto else "manual"
    filename = prefix + datetime.now().strftime("-%Y%m%d-%H%M%S-") + uid()[:8] + ".dlb"
    with tempfile.TemporaryDirectory(dir=root) as work:
        tmp = Path(work) / "snapshot"
        with tmp.open("xb") as f:
            tmp.chmod(0o600)
            f.write(capture(s))
            f.flush()
            os.fsync(f.fileno())
        unpack(s.box, tmp.read_bytes(), Path(work))
        tmp.replace(root / filename)
    if auto:
        for old in sorted(root.glob("daily-*.dlb"), reverse=True)[7:]:
            old.unlink()
    return filename


def restore(s, name, target):
    if Path(name).name != name or not name.endswith(".dlb"):
        raise ValueError("filename")
    src = folder(s) / name
    if src.is_symlink():
        raise ValueError("source")
    stage(
        src, target, s.box, s.mount, None if s.external_key else s.root / "master.key"
    )


def restore_external(src, target):
    """Restore an encrypted snapshot even if the original databases are gone."""
    mount = persistence.mount_root()
    box = persistence.external_box(mount)
    if not box:
        raise RuntimeError("restore from an absolute path requires DOTLINK_MASTER_KEY")
    stage(Path(src), target, box, mount, None)


def stage(src, target, box, mount, key_file):
    if src.is_symlink() or not src.is_file() or src.suffix != ".dlb":
        raise ValueError("invalid backup source")
    target = Path(target)
    persistence.validate_path(target, mount)
    target.mkdir(mode=0o700)
    try:
        unpack(box, src.read_bytes(), target)
        if key_file is None:
            (target / persistence.MARKER).touch(mode=0o600, exist_ok=False)
        else:
            key = key_file.read_bytes()
            from cryptography.fernet import Fernet

            persistence.verify(target, Fernet(key))
            with (target / "master.key").open("xb") as out:
                os.fchmod(out.fileno(), 0o600)
                out.write(key)
    except BaseException:
        shutil.rmtree(target)
        raise


def monitor(s, stop):
    while not stop.wait(60):
        if now() - s.get("backup_ok", 0, False) < 86400:
            continue
        try:
            save(s, True)
            s.put("backup_ok", now(), False)
            s.put("backup_failed", False, False)
        except Exception as exc:
            logging.warning("backup failed %s", type(exc).__name__)
            s.put("backup_failed", True, False)
            stop.wait(3540)
