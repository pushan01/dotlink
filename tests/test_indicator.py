from test_turns import queued
from dotlink import indicator, turns
import pytest


def test_typing(tmp_path, monkeypatch):
    s, g, t, e = queued(tmp_path, monkeypatch)
    calls = []

    def request(route, b, **kw):
        assert kw["ilink_user_id"] == "me"
        calls.append((route, kw.get("status")))
        if route == "getconfig":
            assert kw["context_token"] == "ctx"
            return {"typing_ticket": "ticket"}
        assert kw["typing_ticket"] == "ticket"

    monkeypatch.setattr(indicator.ilink, "request", request)
    i = indicator.Indicator()
    i.tick(s)
    assert not calls
    turns.read(s, "wechat_turn_start", dict(turn_id=t, request_id=e), g)
    i.tick(s)
    i.tick(s)
    i.due = 0
    i.tick(s)
    s.db.execute("update turns set state='completed'")
    i.tick(s)
    i.tick(s)
    assert calls == [
        ("getconfig", None),
        ("sendtyping", 1),
        ("sendtyping", 1),
        ("sendtyping", 2),
    ]


def test_rebind(tmp_path, monkeypatch):
    s, g, t, e = queued(tmp_path, monkeypatch)
    turns.read(s, "wechat_turn_start", dict(turn_id=t, request_id=e), g)
    i = indicator.Indicator()

    def request(route, b, **kw):
        assert route == "getconfig"
        s.put("binding", dict(b, id="other"))
        return {"typing_ticket": "old"}

    monkeypatch.setattr(indicator.ilink, "request", request)
    i.tick(s)
    i.tick(s)
    assert i.ticket is None


def test_error(tmp_path, monkeypatch):
    s, g, t, e = queued(tmp_path, monkeypatch)
    turns.read(s, "wechat_turn_start", dict(turn_id=t, request_id=e), g)
    i = indicator.Indicator()

    def fail(*args, **kwargs):
        raise TimeoutError

    monkeypatch.setattr(indicator.ilink, "request", fail)
    with pytest.raises(TimeoutError):
        i.tick(s)
    i.tick(s)
    assert s.db.execute("select state from turns").fetchone()[0] == "processing"
