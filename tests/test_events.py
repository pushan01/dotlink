from dotlink import events as e, wire, auth
from dotlink.store import Store, now
import pytest
import base64
import json


def subscribe(s, monkeypatch, scopes=None):
    auth.issue_grant(s, "g", now() + 1000)
    g = set((scopes or auth.SCOPES).split() + ["gid:g"])
    p = dict(
        name=e.NAME,
        delivery=dict(
            mode="webhook",
            url="https://api.openai.com/test",
            secret="whsec_" + base64.b64encode(b"x" * 32).decode(),
        ),
    )
    monkeypatch.setattr(wire, "send", lambda v, b, i: json.dumps(b))
    a = e.subscribe(s, "events/subscribe", p, g)
    assert a["id"] == e.subscribe(s, "events/subscribe", p, g)["id"]
    return g, p


def test_events(tmp_path, monkeypatch):
    s = Store(tmp_path)
    g, p = subscribe(s, monkeypatch)
    with pytest.raises(ValueError):
        wire.target("https://127.0.0.1/")
    e.subscribe(s, "events/unsubscribe", p, g)
    assert not e.current(s)


@pytest.mark.parametrize(
    "status,expected",
    [(429, "queued"), (503, "queued"), (410, "failed"), (413, "failed")],
)
def test_retry(tmp_path, monkeypatch, status, expected):
    s = Store(tmp_path)
    e.setup(s)
    subscribe(s, monkeypatch)
    with s.tx() as d:
        e.enqueue(d, "turn", 1, e.current(s)["id"])

    def fail(*args):
        x = wire.CallbackError()
        x.status = status
        raise x

    monkeypatch.setattr(wire, "send", fail)
    e.deliver(s)
    assert s.db.execute("select state from queue").fetchone()[0] == expected
    assert bool(e.current(s)) == (status != 410)


def test_probe(tmp_path, monkeypatch):
    from dotlink import rpc, probe

    s = Store(tmp_path)
    e.setup(s)
    g, p = subscribe(s, monkeypatch)
    t = probe.create(s)
    eid = s.db.execute("select id from queue").fetchone()[0]
    e.deliver(s)
    v = rpc.call(s, "wechat_turn_start", dict(turn_id=t, request_id=eid), g)
    assert rpc.call(
        s,
        "wechat_reply",
        dict(turn_id=t, attempt_id=v["attempt_id"], text="OK", request_id="r"),
        g,
    )["simulated"]


def test_rotation_and_renew(tmp_path, monkeypatch):
    s = Store(tmp_path)
    e.setup(s)
    g, p = subscribe(s, monkeypatch)
    sub = e.current(s)
    with s.tx() as d:
        e.enqueue(d, "t", 1, sub["id"])
    p["delivery"]["secret"] = "whsec_" + base64.b64encode(b"y" * 32).decode()
    v = e.subscribe(s, "events/subscribe", dict(p, cursor="99"), g)
    assert v["truncated"] and v["cursor"] == "0"
    assert e.current(s)["previous"] == sub["secret"]
    s.put("grant:g", 0)
    assert not e.current(s)


def test_signature_and_pinning(monkeypatch):
    import socket
    import http.client
    import hmac

    class Success:
        status = 204

    def verify(conn, method, path, body, h):
        assert (
            h["webhook-signature"]
            == "v1,"
            + base64.b64encode(
                hmac.digest(
                    b"x" * 32,
                    b"m." + h["webhook-timestamp"].encode() + b"." + body,
                    "sha256",
                )
            ).decode()
        )
        with pytest.raises(wire.CallbackError):
            conn._create_connection(("test", 443), 1)

    monkeypatch.setattr(
        socket, "getaddrinfo", lambda *a: [(0, 0, 0, 0, ("127.0.0.1", 443))]
    )
    monkeypatch.setattr(http.client.HTTPSConnection, "request", verify)
    monkeypatch.setattr(
        http.client.HTTPSConnection, "getresponse", lambda conn: Success()
    )
    wire.send(
        dict(
            id="s",
            secret="whsec_" + base64.b64encode(b"x" * 32).decode(),
            url="https://api.openai.com/events",
        ),
        {"eventId": "m"},
        "m",
    )


def test_original_grant_without_send(tmp_path, monkeypatch):
    from dotlink import rpc

    s = Store(tmp_path)
    e.setup(s)
    subscribe(
        s, monkeypatch, "wechat.read wechat.reply events.subscribe service.status"
    )
    g = {"wechat.read", "wechat.reply", "events.subscribe", "service.status", "gid:g"}
    assert rpc.dispatch(s, "events/list", {}, g)["events"][0]["name"] == e.NAME
    with pytest.raises(PermissionError):
        rpc.dispatch(s, "tools/call", {"name": "wechat_send"}, g)
    with pytest.raises(PermissionError):
        rpc.dispatch(s, "events/list", {}, g - {"events.subscribe"})
