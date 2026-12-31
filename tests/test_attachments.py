import base64
from contextlib import contextmanager
import httpx
import pytest
from test_inbox import fixture
from test_events import subscribe
from dotlink import attachments, ilink, inbox, media, rpc, turns, runtime


def test_file_roundtrip(tmp_path, monkeypatch):
    s, b, m = fixture(tmp_path)
    turns.setup(s)
    g, _ = subscribe(s, monkeypatch)
    payload = b"%PDF-1.4\x00\xff"
    sent = []
    bodies = []

    def request(route, b, **kw):
        if route == "getuploadurl":
            assert kw["media_type"] == 3 and kw["rawsize"] == len(payload)
            return dict(upload_param="upload")
        assert route == "sendmessage"
        sent.append(kw["msg"]["item_list"][0])
        return {}

    @contextmanager
    def stream(method, url, **kw):
        bodies.append(kw["content"])
        yield httpx.Response(
            200,
            headers={"x-encrypted-param": "private"},
            request=httpx.Request(method, url),
        )

    monkeypatch.setattr(media.httpx, "stream", stream)
    monkeypatch.setattr(media, "fetch", lambda url: bodies[0])
    monkeypatch.setattr(ilink, "request", request)

    def call(name, **kw):
        return rpc.dispatch(
            s, "tools/call", dict(name="wechat_" + name, arguments=kw), g
        )

    a = dict(
        filename="测试.pdf",
        file_base64=base64.b64encode(payload).decode(),
        request_id="r",
    )
    g.discard("wechat.send")
    with pytest.raises(PermissionError):
        call("attachment_send", **a)
    g.add("wechat.send")
    assert (
        call("attachment_send", **a)["structuredContent"]["status"]
        == "accepted_by_ilink"
    )
    assert call("attachment_send", **a)["structuredContent"]["duplicate"]
    assert (
        call("attachment_send", **dict(a, filename="new.pdf"))["structuredContent"][
            "status"
        ]
        == "request_conflict"
    )
    assert len(sent) == 1 and sent[0]["type"] == 4 and bodies[0] != payload
    m["item_list"] = sent.copy()
    inbox.receive(s, b, dict(msgs=[m, m]))
    assert b"private" not in s.db.execute("select ref from attachments").fetchone()[0]
    s.db.execute("update inbox set at=at-4")
    t = turns.batch(s)
    eid = s.db.execute("select id from queue").fetchone()[0]
    r = call("turn_start", turn_id=t, request_id=eid)["structuredContent"]
    assert len(r["files"]) == 1 and "private" not in str(r)
    f = dict(turn_id=t, attachment_id=r["files"][0]["file_id"])
    assert (
        base64.b64decode(call("attachment_get", **f)["content"][1]["resource"]["blob"])
        == payload
    )
    assert call("attachment_get", turn_id=t, attachment_id="another")["isError"]
    g.discard("wechat.send")
    call("attachment_send", **f, attempt_id=r["attempt_id"], request_id="forward")
    assert len(sent) == 2 and sent[1]["file_item"]["file_name"] == "测试.pdf"
    s.db.execute("update turns set state='completed'")
    with pytest.raises(PermissionError):
        call("attachment_get", **f)
    s.db.execute("update attachments set at=0")
    runtime.maintenance(s)
    assert not s.db.execute("select * from attachments").fetchone()


def test_limits(tmp_path):
    s, _, _ = fixture(tmp_path)
    for name in ("../secret", "a\\b", "\n", "evil\u202epdf", "https://example.com"):
        with pytest.raises(ValueError):
            attachments.filename(name)
    with pytest.raises(ValueError):
        attachments.send(
            s,
            dict(
                filename="test",
                file_base64=base64.b64encode(b"a" * (attachments.DIRECT + 1)),
                request_id="x",
            ),
            {"wechat.send"},
        )


def test_send_text_and_bounds(tmp_path, monkeypatch):
    from dotlink import outbound

    s, b, _ = fixture(tmp_path)
    seen = []
    monkeypatch.setattr(
        outbound,
        "send",
        lambda *a, **kw: seen.append(kw) or dict(status="accepted_by_ilink"),
    )

    def call(**fields):
        return rpc.dispatch(
            s,
            "tools/call",
            dict(
                name="wechat_attachment_send",
                arguments=dict(request_id="doc", **fields),
            ),
            {"wechat.send"},
        )

    call(filename="汇总.md", file_text="# 昨日")
    assert seen[0]["image"] == "# 昨日".encode()
    assert call(filename="a.pdf", file_text="bad")["isError"]
    assert call(filename="a.txt", file_text="bad", file_base64="YQ==")["isError"]
    result = call(
        filename="a.pdf",
        file_base64=base64.b64encode(b"x" * (attachments.DIRECT + 1)).decode(),
    )
    assert result["isError"] and "2 MiB" in result["content"][0]["text"]
    assert len(seen) == 1
