import base64
import json
import pytest
from fastapi.testclient import TestClient
from test_turns import queued
from test_concurrency import claim
from test_media import png
from dotlink import ilink, media, rpc, admin
from dotlink.main import service


def prepare(tmp_path, monkeypatch):
    s, g, t, _ = queued(tmp_path, monkeypatch)
    g.discard("wechat.send")
    v = claim(s, g, t)
    a = dict(
        turn_id=t,
        attempt_id=v["attempt_id"],
        request_id="avatar",
        image_base64=base64.b64encode(png()).decode(),
    )
    return s, g, a


def send(s, g, a):
    return rpc.dispatch(
        s, "tools/call", dict(name="wechat_attachment_send", arguments=a), g
    )["structuredContent"]


def test_turn_media(tmp_path, monkeypatch):
    s, g, a = prepare(tmp_path, monkeypatch)
    t = a["turn_id"]
    s.db.execute(
        "insert into inbox(id,bid,at,body,ctx) values('later','b',9999999999,'next',?)",
        (s.box.encrypt(b"other"),),
    )
    calls = []
    monkeypatch.setattr(
        media, "upload", lambda b, data, filename=None: dict(type=4 if filename else 2)
    )
    monkeypatch.setattr(ilink, "request", lambda route, b, msg: calls.append(msg) or {})
    assert send(s, g, a)["status"] == "accepted_by_ilink"
    assert send(s, g, a)["duplicate"]
    file = dict(a, filename="test.txt", file_text="hello")
    del file["image_base64"]
    assert send(s, g, file)["status"] == "request_conflict"
    assert send(s, g, dict(file, request_id="file"))["status"] == "accepted_by_ilink"
    assert [m["item_list"][0]["type"] for m in calls] == [2, 4]
    assert all(m["context_token"] == "ctx" for m in calls)
    assert (
        s.db.execute("select state from turns where id=?", (t,)).fetchone()[0]
        == "processing"
    )
    assert "微信接口已接受附件回复" in str(admin.traces(s, {}, t, "b"))
    result = rpc.call(
        s,
        "wechat_reply",
        dict(turn_id=t, attempt_id=a["attempt_id"], request_id="end", text="完成"),
        g,
    )
    assert result["status"] == "accepted_by_ilink"
    with pytest.raises(PermissionError):
        send(s, g, dict(a, request_id="closed"))


def test_reply_rejections(tmp_path, monkeypatch):
    s, g, a = prepare(tmp_path, monkeypatch)
    monkeypatch.setattr(media, "upload", lambda *args: pytest.fail("unexpected upload"))
    for bad in [
        dict(a, attempt_id="wrong"),
        dict(a, turn_id="test_fake"),
        dict(a, turn_id="other"),
        {"attempt_id": "x", "request_id": "test"},
    ]:
        with pytest.raises(PermissionError):
            send(s, g | {"wechat.send"}, bad)
    for grants in (
        g - {"wechat.reply"},
        g - {"gid:g"},
        (g - {"gid:g"}) | {"gid:other"},
    ):
        with pytest.raises(PermissionError):
            send(s, grants, a)
    s.db.execute("update turns set lease=0")
    with pytest.raises(PermissionError):
        send(s, g, a)


def test_lease_during_upload(tmp_path, monkeypatch):
    s, g, a = prepare(tmp_path, monkeypatch)

    def upload(*args):
        s.db.execute("update turns set lease=0")
        return {"type": 2}

    monkeypatch.setattr(media, "upload", upload)
    monkeypatch.setattr(ilink, "request", lambda *a, **k: pytest.fail("expired send"))
    assert send(s, g, a)["status"] == "reply_expired"


def test_reply_http(tmp_path, monkeypatch):
    s, g, a = prepare(tmp_path, monkeypatch)
    api = service(s, "https://dot.example")
    api.state.authorize = lambda r: g
    c = TestClient(
        api, base_url=api.state.public, headers={"authorization": "Bearer fake"}
    )

    def post(args, name="wechat_attachment_send"):
        return c.post(
            "/mcp",
            json=dict(
                jsonrpc="2.0",
                id=1,
                method="tools/call",
                params=dict(name=name, arguments=args),
            ),
        )

    assert (
        post({"request_id": "send", "image_base64": a["image_base64"]}).status_code
        == 403
    )
    info = json.loads(
        post({"role": "worker"}, "wechat_bootstrap").json()["result"]["content"][0][
            "text"
        ]
    )
    assert (
        "wechat_attachment_send" in info["tools"] and "wechat_send" not in info["tools"]
    )
    assert "🤭" in info["instructions"] and "attempt_id" in info["instructions"]
    monkeypatch.setattr(media, "upload", lambda *a: {"type": 4})
    monkeypatch.setattr(ilink, "request", lambda *a, **k: {})
    del a["image_base64"]
    result = post(
        dict(
            a, filename="demo.pdf", file_base64=base64.b64encode(b"x" * 160000).decode()
        )
    )
    assert result.json()["result"]["structuredContent"]["status"] == "accepted_by_ilink"
