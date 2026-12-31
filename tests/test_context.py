import pytest
from test_turns import queued
from test_concurrency import add, claim
from dotlink import turns, rpc, ilink


def test_live(tmp_path, monkeypatch):
    s, g, a, e = queued(tmp_path, monkeypatch)
    monkeypatch.setattr(ilink, "request", lambda *x, **kw: dict(ret=0))
    va = claim(s, g, a)
    args = dict(turn_id=a, attempt_id=va["attempt_id"], request_id="p", text="working")
    rpc.call(s, "wechat_progress", args, g)
    add(s, 1)
    b = turns.batch(s)
    vb = claim(s, g, b)
    assert vb["active_turns"][0]["latest_progress"] == "working" and not vb["history"]
    q = dict(turn_id=b, attempt_id=vb["attempt_id"], target_turn_id=a)
    with pytest.raises(PermissionError):
        rpc.call(s, "wechat_turn_status", dict(q, attempt_id="invalid"), g)
    with pytest.raises(PermissionError):
        rpc.call(s, "wechat_turn_status", dict(args, target_turn_id=b), g)
    rpc.call(s, "wechat_reply", dict(args, text="done", request_id="final"), g)
    assert rpc.call(s, "wechat_turn_status", q, g)["result"] == "done"
    assert all(
        x["turn_id"] == a and x["text"] != "working"
        for x in rpc.call(s, "wechat_get_history", dict(turn_id=b), g)["history"]
    )
    s.db.execute("update queue set sid='old' where turn=?", (a,))
    with pytest.raises(PermissionError):
        rpc.call(s, "wechat_turn_status", q, g)
