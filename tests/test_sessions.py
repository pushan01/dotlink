import pytest
from test_concurrency import add, claim
from test_turns import queued
from test_admin import browser
from dotlink import sessions, turns, actions


def test_session_isolation(tmp_path, monkeypatch):
    s, g, t, e = queued(tmp_path, monkeypatch)
    d = s.db
    add(s, 3)
    sessions.choose(d, "b")
    add(s, 4)
    d.execute("update inbox set at=10 where turn is null")
    b = turns.batch(s)
    c = turns.batch(s)
    assert b and c and sessions.scope(d, b) == 0 and sessions.scope(d, c) == 1
    r = claim(s, g, c)
    assert not r["active_turns"]
    with pytest.raises(PermissionError):
        turns.read(
            s,
            "wechat_turn_status",
            dict(turn_id=c, attempt_id=r["attempt_id"], target_turn_id=t),
            g,
        )
    d.execute("update turns set state='completed' where id=?", (t,))
    assert not turns.read(s, "wechat_get_history", dict(turn_id=c), g)["history"]
    sessions.choose(d, "b", 0)
    assert len(claim(s, g, b)["history"]) == 2


def test_admin_switch(tmp_path, monkeypatch):
    c, s, t = browser(tmp_path, monkeypatch)
    for op, target, n in [("new_session", "", 1), ("switch_session", "0", 0)]:
        stamp = actions.snapshot(s, op, target)
        actions.apply(s, op, target, {}, stamp)
        assert f"当前会话 · #{n}" in c.get("/sessions").text
        assert ("hello" in c.get("/messages?session=" + str(n)).text) == (n == 0)


def test_archive(tmp_path, monkeypatch):
    from fastapi import HTTPException

    c, s, t = browser(tmp_path, monkeypatch)
    sessions.choose(s.db, "b")

    def change(op):
        actions.apply(s, op, "1", {"title": "项目 A"}, actions.snapshot(s, op, "1"))

    change("rename")
    with pytest.raises(HTTPException):
        change("archive")
    sessions.choose(s.db, "b", 0)
    change("archive")
    assert "项目 A" not in c.get("/sessions").text
    assert "项目 A" in c.get("/sessions?archived=1&q=a").text
    with pytest.raises(ValueError):
        sessions.choose(s.db, "b", 1)
    change("restore")
    assert sessions.choose(s.db, "b", 1) == 1
