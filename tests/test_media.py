import io
import pytest
from PIL import Image
from test_inbox import fixture
from test_events import subscribe
from dotlink import inbox, media, turns, rpc


def png():
    f = io.BytesIO()
    Image.new("RGB", (6, 4), "red").save(f, "PNG")
    return f.getvalue()


def test_bounds():
    with pytest.raises(ValueError):
        media.endpoint("https://example.com", "download", None)
    with pytest.raises(ValueError):
        media.normalize(b"x" * (media.MAX + 1))
    with pytest.raises(OSError):
        media.normalize(b"bad")


@pytest.mark.parametrize("ok", [True, False])
def test_receive(tmp_path, monkeypatch, ok):
    s, b, m = fixture(tmp_path)
    turns.setup(s)
    g, p = subscribe(s, monkeypatch)
    m["item_list"].append(
        dict(type=2, image_item=dict(media=dict(encrypt_query_param="private")))
    )
    inbox.receive(s, b, {"msgs": [m, m]})
    assert s.db.execute("select count(*) from pictures").fetchone()[0] == 1
    s.db.execute("update inbox set at=at-3")
    t = turns.batch(s)
    eid = s.db.execute("select id from queue").fetchone()[0]
    monkeypatch.setattr(media, "fetch", lambda url: png() if ok else b"bad")
    r = rpc.dispatch(
        s,
        "tools/call",
        dict(name="wechat_turn_start", arguments=dict(turn_id=t, request_id=eid)),
        g,
    )
    assert r["structuredContent"]["messages"][0]["text"] == "hello"
    assert r["structuredContent"]["images"][0]["attached"] == ok
    assert "private" not in str(r)
    if ok:
        assert r["content"][1]["mimeType"] == "image/jpeg"
    pic = r["structuredContent"]["images"][0]["image_id"]
    with pytest.raises(PermissionError):
        media.read(s, t, g, "another")
    s.db.execute("update turns set state='completed'")
    with pytest.raises(PermissionError):
        media.read(s, t, g, pic)


def test_roundtrip(tmp_path, monkeypatch):
    import base64
    from contextlib import contextmanager
    import httpx
    from dotlink import ilink

    s, b, m = fixture(tmp_path)
    turns.setup(s)
    calls = []
    payload = {}

    def request(route, b, **kw):
        calls.append(route)
        if route == "getuploadurl":
            assert kw["to_user_id"] == "me" and kw["media_type"] == 1
            return {"upload_param": "upload"}
        payload["msg"] = kw["msg"]
        return {"ret": 0}

    @contextmanager
    def stream(method, url, **kw):
        assert method == "POST" and url.startswith(media.CDN + "/upload?")
        payload["cipher"] = kw["content"]
        yield httpx.Response(
            200,
            headers={"x-encrypted-param": "download"},
            request=httpx.Request(method, url),
        )

    monkeypatch.setattr(media.httpx, "stream", stream)
    monkeypatch.setattr(ilink, "request", request)
    p = dict(
        name="wechat_attachment_send",
        arguments=dict(
            request_id="pic1", image_base64=base64.b64encode(png()).decode()
        ),
    )
    with pytest.raises(PermissionError):
        rpc.dispatch(s, "tools/call", p, {"wechat.reply"})
    for duplicate in [False, True]:
        v = rpc.dispatch(s, "tools/call", p, {"wechat.send"})["structuredContent"]
        assert v["status"] == "accepted_by_ilink" and v["duplicate"] == duplicate
    assert calls == ["getuploadurl", "sendmessage"]
    assert payload["msg"]["to_user_id"] == "me"
    pic = payload["msg"]["item_list"][0]["image_item"]
    monkeypatch.setattr(media, "fetch", lambda url: payload["cipher"])
    assert media.download(pic).startswith(b"\xff\xd8")


def test_upload_failure(tmp_path, monkeypatch):
    import base64
    from dotlink import ilink

    s, b, m = fixture(tmp_path)
    turns.setup(s)
    calls = []

    def fail(route, *a, **kw):
        calls.append(route)
        raise TimeoutError()

    monkeypatch.setattr(ilink, "request", fail)
    data = dict(request_id="failed", image_base64=base64.b64encode(png()).decode())
    for _ in range(2):
        assert media.send(s, data, {"wechat.send"})["status"] == "uncertain"
    assert calls == ["getuploadurl"]


def test_image_only(tmp_path):
    s, b, m = fixture(tmp_path)
    turns.setup(s)
    m["item_list"] = [
        dict(type=2, image_item=dict(media=dict(encrypt_query_param="testprivate")))
    ]
    inbox.receive(s, b, dict(msgs=[dict(m, group_id="group", message_id=99), m]))
    assert s.db.execute("select body from inbox").fetchone()[0] == "[图片]"
    assert s.db.execute("select count(*) from pictures").fetchone()[0] == 1
    assert b"testprivate" not in s.db.execute("select ref from pictures").fetchone()[0]
