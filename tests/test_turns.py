from test_events import subscribe
from test_inbox import fixture
from dotlink import inbox, turns


def queued(tmp_path, monkeypatch):
    s, b, m = fixture(tmp_path)
    turns.setup(s)
    g, p = subscribe(s, monkeypatch)
    inbox.receive(s, b, {"msgs": [m, dict(m, message_id=2)]})
    assert not turns.batch(s)
    s.db.execute("update inbox set at=at-3")
    t = turns.batch(s)
    assert t and not turns.batch(s)
    return s, g, t, s.db.execute("select id from queue").fetchone()[0]


def test_batch(tmp_path, monkeypatch):
    s, _, t, _ = queued(tmp_path, monkeypatch)
    assert s.db.execute("select n from queue where turn=?", (t,)).fetchone()[0] == 2


def test_claim(tmp_path, monkeypatch):
    from dotlink import rpc
    import pytest

    s, g, t, e = queued(tmp_path, monkeypatch)
    a = dict(turn_id=t, request_id=e)
    v = rpc.call(s, "wechat_turn_start", a, g)
    assert (
        rpc.call(s, "wechat_turn_start", a, g)["duplicate"] and len(v["messages"]) == 2
    )
    s.put("binding", dict(id="other"))
    with pytest.raises(PermissionError):
        rpc.call(s, "wechat_turn_start", a, g)


def test_finish(tmp_path, monkeypatch):
    from dotlink import rpc, sender
    import pytest

    s, g, t, e = queued(tmp_path, monkeypatch)
    v = rpc.call(s, "wechat_turn_start", dict(turn_id=t, request_id=e), g)
    a = dict(turn_id=t, attempt_id=v["attempt_id"], text="ok", request_id="reply")
    sent = []
    monkeypatch.setattr(sender.ilink, "request", lambda *x, **k: sent.append(k))
    assert rpc.call(s, "wechat_reply", a, g)["status"] == "accepted_by_ilink"
    assert rpc.call(s, "wechat_reply", a, g)["duplicate"] and len(sent) == 1
    from dotlink import runtime

    trace = runtime.trace(s)[0]
    assert trace["send_s"] >= 0 and trace["total_s"] >= 3
    with pytest.raises(ValueError):
        rpc.call(s, "wechat_reply", dict(a, text="conflict"), g)
    assert s.db.execute("select state from turns").fetchone()[0] == "completed"


def test_recovery(tmp_path, monkeypatch):
    from dotlink import runtime

    s, g, t, e = queued(tmp_path, monkeypatch)
    s.db.execute("update turns set state='replying'")
    runtime.recover(s)
    assert runtime.status(s)["turns"]["uncertain"] == 1
    runtime.resolve(s, t, "abandon")
    assert runtime.trace(s)[0]["state"] == "failed"
    runtime.maintenance(s)


def test_switch(tmp_path, monkeypatch):
    s, g, t, _ = queued(tmp_path, monkeypatch)
    s.max_active = 1
    v = s.get("sub")
    d = s.db
    cut = v["verified"] - 10
    d.execute("update turns set at=?", (cut - 30,))
    d.execute("update queue set state='accepted'")
    bid = s.get("binding")["id"]
    for key, at in [("before", cut - 1), ("after", cut + 1)]:
        d.execute("insert into inbox(id,bid,at) values(?,?,?)", (key, bid, at))
    assert not turns.batch(s)
    s.put("sub", dict(v, id="new", verified=cut))
    new = turns.batch(s)
    assert new and new != t
    assert d.execute("select turn from inbox where id='after'").fetchone()[0] == new
    assert (
        d.execute(
            "select count(*) from inbox i join turns t on t.id=i.turn where t.state='held'"
        ).fetchone()[0]
        == 3
    )
    assert not turns.batch(s)


def test_switch_does_not_release_claim(tmp_path, monkeypatch):
    s, g, t, _ = queued(tmp_path, monkeypatch)
    s.db.execute("update turns set state='processing',attempt='a',at=0")
    s.put("sub", dict(s.get("sub"), id="next"))
    assert not turns.batch(s)
    assert s.db.execute("select state from turns").fetchone()[0] == "processing"


def test_stalled(tmp_path, monkeypatch):
    from dotlink import runtime

    for case in ["accepted", "failed", "processing"]:
        s, g, t, e = queued(tmp_path / case, monkeypatch)
        d = s.db
        if case == "processing":
            turns.read(s, "wechat_turn_start", dict(turn_id=t, request_id=e), g)
            d.execute("update turns set lease=1")
        else:
            d.execute("update queue set state=?,accepted=1", (case,))
        runtime.maintenance(s)
        state = "uncertain" if case == "processing" else "held"
        assert (
            turns.read(s, "wechat_turn_start", dict(turn_id=t, request_id=e), g)[
                "status"
            ]
            == state
        )
        d.execute("insert into inbox(id,bid,at) select 'next',bid,1 from turns limit 1")
        assert turns.batch(s)
        assert (
            d.execute("select state from queue where turn=?", (t,)).fetchone()[0]
            == "closed"
        )
        runtime.resolve(s, t, "abandon")
