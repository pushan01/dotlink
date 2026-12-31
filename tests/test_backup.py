from test_turns import queued
from dotlink import backup
from dotlink.store import Store
import pytest
from cryptography.fernet import InvalidToken


def test_restore(tmp_path, monkeypatch):
    s, g, t, e = queued(tmp_path / "live", monkeypatch)
    name = backup.save(s)
    target = tmp_path / "clone"
    backup.restore(s, name, target)
    clone = Store(target)
    assert clone.get("binding") == s.get("binding")
    assert (
        clone.db.execute("select id from queue where turn=?", (t,)).fetchone()[0] == e
    )
    with pytest.raises(FileExistsError):
        backup.restore(s, name, target)
    file = backup.folder(s) / name
    assert b"hello" not in file.read_bytes()
    file.write_bytes(file.read_bytes()[:-20])
    with pytest.raises(InvalidToken):
        backup.restore(s, name, tmp_path / "bad")
    assert not (tmp_path / "bad").exists()
    for _ in range(8):
        backup.save(s, True)
    assert len(list(backup.folder(s).glob("daily*"))) == 7
    assert file.exists()
