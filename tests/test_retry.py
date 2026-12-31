import pytest
from fastapi import HTTPException
from dotlink import actions, turns
from test_turns import queued


def test_retry(tmp_path, monkeypatch):
    s, g, t, e = queued(tmp_path, monkeypatch)
    d = s.db
    d.execute("update queue set state='closed'")
    d.execute("update turns set state='held',reason='claim_timeout'")
    stamp = actions.snapshot(s, "retry", t)
    d.execute("update queue set sid='other'")
    assert not actions.eligible(s, t)
    d.execute("update queue set sid=?", (s.get("sub")["id"],))
    d.execute("insert into claims values('a',?,1)", (t,))
    assert not actions.eligible(s, t)
    d.execute("delete from claims")
    actions.apply(s, "retry", t, {}, stamp)
    with pytest.raises(HTTPException):
        actions.apply(s, "retry", t, {}, stamp)
    with pytest.raises(PermissionError):
        turns.read(s, "wechat_turn_start", dict(turn_id=t, request_id=e), g)
    assert d.execute("select id from past_events").fetchone()[0] == e
    assert d.execute("select id from queue").fetchone()[0] != e
