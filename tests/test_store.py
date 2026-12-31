import pytest

from dotlink.store import Store


def test_store(tmp_path):
    s = Store(tmp_path)
    s.put("key", "secret")
    with pytest.raises(RuntimeError), s.tx():
        s.put("key", "oops")
        raise RuntimeError()
    assert Store(tmp_path).get("key") == "secret"
    assert b"secret" not in s.db.execute("select v from access.kv").fetchone()[0]
