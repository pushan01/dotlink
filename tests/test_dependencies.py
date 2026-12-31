import pytest
from test_turns import queued
from test_concurrency import add, claim
from dotlink import rpc, runtime, ilink, turns, events
from dotlink.store import Store


def args(v):
    return dict(
        turn_id=v["turn_id"],
        attempt_id=v["attempt_id"],
        request_id="req_" + v["attempt_id"],
    )


def test_workflow(tmp_path, monkeypatch):
    s, g, a, e = queued(tmp_path, monkeypatch)
    sent = []

    def send(route, b, msg):
        sent.append(msg["item_list"][0]["text_item"]["text"])
        return dict(ret=0)

    monkeypatch.setattr(ilink, "request", send)
    va = claim(s, g, a)
    rpc.call(s, "wechat_progress", dict(args(va), text="first"), g)
    s.db.execute("update progress set at=at-4")
    rpc.call(s, "wechat_progress", dict(args(va), request_id="next", text="second"), g)
    add(s, 1)
    b = turns.batch(s)
    vb = claim(s, g, b)
    add(s, 2)
    c = turns.batch(s)
    vc = claim(s, g, c)
    original = s.db.execute("select * from queue where turn=?", (c,)).fetchone()

    def defer(targets):
        return rpc.dispatch(
            s,
            "tools/call",
            dict(
                name="wechat_turn_defer", arguments=dict(args(vc), depends_on=targets)
            ),
            g,
        )["structuredContent"]

    for bad in ([c], [a, a], [], ["missing"]):
        with pytest.raises((PermissionError, ValueError)):
            defer(bad)
    assert defer([a, b])["status"] == "waiting"
    assert defer([a, b])["duplicate"]
    add(s, 3)
    d = turns.batch(s)
    vd = claim(s, g, d)
    assert (
        rpc.call(s, "wechat_turn_status", dict(args(vd), target_turn_id=a), g)[
            "latest_progress"
        ]
        == "second"
    )
    with pytest.raises(PermissionError):
        rpc.call(s, "wechat_turn_defer", dict(args(va), depends_on=[c]), g)

    def reply(v, text):
        return rpc.call(s, "wechat_reply", dict(args(v), text=text), g)

    reply(vb, "B")
    assert not turns.batch(s)
    reply(va, "A")
    s = Store(tmp_path)
    turns.setup(s)
    runtime.recover(s)
    assert turns.batch(s) == c
    assert not turns.batch(s)
    assert s.db.execute("select count(*) from past_events").fetchone()[0] == 1
    with pytest.raises(PermissionError):
        turns.read(
            s, "wechat_turn_start", dict(turn_id=c, request_id=original["id"]), g
        )
    resume = claim(s, g, c)
    assert resume["attempt_id"] != vc["attempt_id"]
    assert {x["result"] for x in resume["dependencies"]} == {"A", "B"}
    with pytest.raises(PermissionError):
        reply(vc, "stale")
    reply(resume, "C")
    assert reply(resume, "C")["duplicate"]
    assert sent == ["first", "second", "B", "A", "C"]
    assert not events.resume(s, original["sid"], str(original["seq"]))[1]


@pytest.mark.parametrize("mode", ["ready", "failed", "expired", "switch"])
def test_edge(tmp_path, monkeypatch, mode):
    s, g, a, e = queued(tmp_path, monkeypatch)
    va = claim(s, g, a)
    add(s, 1)
    b = turns.batch(s)
    vb = claim(s, g, b)

    def fail():
        rpc.call(
            s, "wechat_turn_fail", dict(args(va), reason="other", retryable=False), g
        )

    if mode == "ready":
        fail()
    r = rpc.call(s, "wechat_turn_defer", dict(args(vb), depends_on=[a]), g)
    if mode == "ready":
        assert r["status"] == "ready" and r["dependencies"][0]["status"] == "failed"
        return
    if mode == "failed":
        fail()
        assert turns.batch(s) == b
        assert claim(s, g, b)["dependencies"][0]["status"] == "failed"
        return
    if mode == "expired":
        s.db.execute("update waits set at=1")
        runtime.maintenance(s)
    else:
        s.put("sub", dict(s.get("sub"), id="other"))
        turns.batch(s)
    assert (
        s.db.execute("select state from turns where id=?", (b,)).fetchone()[0] == "held"
    )


def test_late_ack_and_serial(tmp_path, monkeypatch):
    from dotlink import wire

    s, g, t, e = queued(tmp_path, monkeypatch)
    s.max_active = 1
    add(s, 1)
    assert not turns.batch(s)

    def during_callback(*args):
        claim(s, g, t)

    monkeypatch.setattr(wire, "send", during_callback)
    events.deliver(s)
    assert s.db.execute("select state from queue").fetchone()[0] == "claimed"
    assert not turns.batch(s)


def test_scope_and_rebind(tmp_path, monkeypatch):
    s, g, a, e = queued(tmp_path, monkeypatch)
    add(s, 1)
    b = turns.batch(s)
    vb = claim(s, g, b)
    data = dict(args(vb), depends_on=[a])
    with pytest.raises(PermissionError):
        rpc.call(s, "wechat_turn_defer", data, g - {"wechat.read"})
    rpc.call(s, "wechat_turn_defer", data, g)
    s.put("binding", dict(id="other"))
    assert not turns.batch(s)
    assert (
        s.db.execute("select state from turns where id=?", (b,)).fetchone()[0] == "held"
    )
