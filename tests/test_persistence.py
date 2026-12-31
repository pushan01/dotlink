import base64
import sys
from pathlib import Path
import pytest
from cryptography.fernet import Fernet, InvalidToken

from dotlink import persistence, backup, cli, turns
from dotlink.store import Store


@pytest.fixture
def disk(tmp_path, monkeypatch):
    root = tmp_path.resolve() / "volume"
    root.mkdir()
    monkeypatch.setenv("RENDER", "true")
    monkeypatch.setenv("DOTLINK_MOUNT", str(root))
    monkeypatch.delenv("DOTLINK_HOME", raising=False)
    monkeypatch.setenv(
        "DOTLINK_MASTER_KEY", base64.b64encode(bytes(range(224, 256))).decode()
    )
    monkeypatch.setattr(persistence, "mounted", lambda path: path == root)
    return root


def test_reopen_backup_and_restore(disk, monkeypatch, capsys):
    s = Store()
    turns.setup(s)
    assert s.root == disk / "dotlink" and s.external_key
    s.put("binding", {"id": "private-test-binding"})
    name = backup.save(s, True)
    src = backup.folder(s) / name
    assert b"private-test-binding" not in src.read_bytes()
    backup.restore(s, name, disk / "staged")
    with pytest.raises(FileExistsError):
        backup.restore(s, name, disk / "staged")
    s.db.close()
    for home in (disk / "dotlink", disk / "staged"):
        s = Store(home)
        assert s.get("binding")["id"] == "private-test-binding"
        s.db.close()
    assert not list(disk.rglob("master.key"))
    monkeypatch.setattr(sys, "argv", ["dotlink", "doctor"])
    cli.main()
    result = capsys.readouterr().out
    assert '"key_source": "environment"' in result and '"mount_checked": true' in result
    assert "private-test-binding" not in result


def test_missing_mount(tmp_path, monkeypatch):
    root = tmp_path.resolve()
    monkeypatch.setenv("DOTLINK_MOUNT", str(root))
    monkeypatch.setenv("DOTLINK_MASTER_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("DOTLINK_HOME", str(root / "data"))
    with pytest.raises(RuntimeError, match="mounted"):
        Store()
    assert not (root / "data").exists()


def test_require_render_mount(monkeypatch):
    monkeypatch.setenv("RENDER", "true")
    monkeypatch.delenv("DOTLINK_MOUNT", raising=False)
    monkeypatch.setattr(persistence, "mounted", lambda _: False)
    with pytest.raises(RuntimeError, match="mounted"):
        Store()


@pytest.mark.parametrize(
    "key", ["", "bad", "!" * 44, base64.b64encode(b"x" * 31).decode()]
)
def test_bad_environment(disk, monkeypatch, key):
    if key is None:
        monkeypatch.delenv("DOTLINK_MASTER_KEY")
    else:
        monkeypatch.setenv("DOTLINK_MASTER_KEY", key)
    with pytest.raises(RuntimeError, match="DOTLINK_MASTER_KEY"):
        Store()
    assert not list(disk.iterdir())


def test_paths(disk):
    (disk / "escape").symlink_to(disk.parent)
    for path in [
        disk,
        disk.parent / "external",
        disk / "escape" / "other",
        Path("relative"),
    ]:
        with pytest.raises(RuntimeError, match="below"):
            Store(path)
    s = Store()
    name = backup.save(s)
    with pytest.raises(RuntimeError, match="below"):
        backup.restore(s, name, disk.parent / "bad")
    assert not (disk.parent / "bad").exists()


def test_wrong_key(disk, monkeypatch):
    s = Store()
    s.put("check", 1)
    s.db.close()
    before = [(s.root / k).read_bytes() for k in persistence.DBS]
    wrong = Fernet.generate_key().decode()
    monkeypatch.setenv("DOTLINK_MASTER_KEY", wrong)
    with pytest.raises(RuntimeError, match="does not match") as e:
        Store()
    assert wrong not in str(e.value)
    assert before == [(s.root / k).read_bytes() for k in persistence.DBS]


@pytest.mark.parametrize("lost", [persistence.DBS, *[(k,) for k in persistence.DBS]])
def test_missing_databases(disk, lost):
    s = Store()
    s.db.close()
    for name in lost:
        (s.root / name).unlink()
    with pytest.raises(RuntimeError):
        Store()
    for name in lost:
        assert not (s.root / name).exists()


def test_external_disaster_recovery(disk, monkeypatch):
    s = Store()
    owner = s.get("owner_id")
    name = backup.save(s)
    src = backup.folder(s) / name
    s.db.close()
    (s.root / "access.sqlite").unlink()
    target = disk / "restored"
    monkeypatch.setattr(
        sys, "argv", ["dotlink", "restore", "--file", str(src), "--to", str(target)]
    )
    with monkeypatch.context() as m:
        m.setenv("DOTLINK_MASTER_KEY", Fernet.generate_key().decode())
        with pytest.raises(InvalidToken):
            cli.main()
    assert not target.exists()
    cli.main()
    assert not (s.root / "access.sqlite").exists()
    assert Store(target).get("owner_id") == owner
    assert not (target / "master.key").exists()


def test_local_to_cloud(tmp_path, monkeypatch):
    s = Store(tmp_path / "local")
    owner = s.get("owner_id")
    key = (s.root / "master.key").read_text()
    src = backup.folder(s) / backup.save(s)
    s.db.close()
    monkeypatch.setenv("DOTLINK_MASTER_KEY", key)
    with pytest.raises(RuntimeError, match="conflicting"):
        Store(s.root)
    target = tmp_path / "cloud"
    backup.restore_external(src, target)
    assert Store(target).get("owner_id") == owner
    monkeypatch.delenv("DOTLINK_MASTER_KEY")
    with pytest.raises(RuntimeError, match="missing key"):
        Store(target)
    assert not (target / "master.key").exists()
    assert Store(s.root).get("owner_id") == owner


def test_linux_bind_mount(monkeypatch):
    import io

    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(persistence.os.path, "ismount", lambda p: False)
    monkeypatch.setattr(
        Path,
        "open",
        lambda self: io.StringIO(
            "11 10 0:1 / /var/data\\040disk rw - ext4 /dev/example rw\n"
        ),
    )
    assert persistence.mounted(Path("/var/data disk"))
    assert not persistence.mounted(Path("/var/data"))


def test_wrong_local_key(tmp_path):
    s = Store(tmp_path)
    s.db.close()
    (tmp_path / "master.key").write_bytes(Fernet.generate_key())
    with pytest.raises(RuntimeError, match="does not match"):
        Store(tmp_path)


def test_mount_auto_key(disk, monkeypatch):
    monkeypatch.delenv("DOTLINK_MASTER_KEY")
    monkeypatch.setenv("DOTLINK_DATA_DIR", str(disk / "custom"))
    s = Store()
    assert s.root == disk / "custom"
    owner = s.get("owner_id")
    key = s.root / "master.key"
    assert key.stat().st_mode & 0o777 == 0o600
    s.db.close()
    s = Store()
    assert s.get("owner_id") == owner
    s.db.close()
    key.unlink()
    with pytest.raises(RuntimeError, match="missing key"):
        Store()
    assert not key.exists()
