import base64
import pytest
from test_media import png
from test_inbox import fixture
from test_events import subscribe
from dotlink import attachment_index, inbox, media, rpc, sessions, turns


@pytest.fixture
def conversation(tmp_path, monkeypatch):
    s, b, m = fixture(tmp_path)
    turns.setup(s)
    g, _ = subscribe(s, monkeypatch)

    def fetch(url):
        return png() if "pic-secret" in url else b"test"

    monkeypatch.setattr(media, "fetch", fetch)

    def call(name, **kw):
        return rpc.dispatch(
            s, "tools/call", dict(name="wechat_" + name, arguments=kw), g
        )

    def claim(i, items):
        inbox.receive(s, b, dict(msgs=[dict(m, message_id=i, item_list=items)]))
        s.db.execute("update inbox set at=at-5 where turn is null")
        t = turns.batch(s)
        eid = s.db.execute("select id from queue where turn=?", (t,)).fetchone()[0]
        return call("turn_start", turn_id=t, request_id=eid)["structuredContent"]

    first = claim(
        1,
        [
            dict(
                type=4,
                file_item=dict(
                    file_name="大纲.doc",
                    len="4",
                    media=dict(encrypt_query_param="doc-secret"),
                ),
            ),
            dict(type=2, image_item=dict(media=dict(encrypt_query_param="pic-secret"))),
        ],
    )
    s.db.execute("update turns set state='completed'")
    s.db.execute("update queue set state='closed'")

    def follow(i=2):
        return claim(i, [dict(type=1, text_item=dict(text="分析一下"))])

    return s, g, first, follow, call


def test_followup(conversation):
    s, g, first, follow, call = conversation
    data = follow()
    t = data["turn_id"]
    hist = call("get_history", turn_id=t)["structuredContent"]["history"]
    assert data["history"] == hist
    assert hist[0]["attachments"] == first["messages"][0]["attachments"]
    assert "secret" not in str(hist)
    refs = {x["type"]: x for x in hist[0]["attachments"]}
    assert refs["file"]["mime_type"] == "application/msword"
    i = refs["file"]["attachment_id"]
    j = refs["image"]["attachment_id"]
    assert first["files"][0]["file_id"] == i and first["images"][0]["image_id"] == j
    assert (
        base64.b64decode(
            call("attachment_get", turn_id=t, attachment_id=i)["content"][1][
                "resource"
            ]["blob"]
        )
        == b"test"
    )
    assert (
        call("attachment_get", turn_id=t, attachment_id=j)["content"][0]["type"]
        == "image"
    )
    with pytest.raises(PermissionError):
        attachment_index.lookup(s, g, t, j, "file")
    s.db.execute("update pictures set at=0")
    s.db.execute("update attachments set at=0")
    for aid in (i, j):
        with pytest.raises(PermissionError):
            attachment_index.lookup(s, g, t, aid)


def test_new_session(conversation):
    s, g, first, follow, call = conversation
    sessions.choose(s.db, "b")
    data = follow()
    assert not data["history"]
    for x in first["messages"][0]["attachments"]:
        with pytest.raises(PermissionError):
            attachment_index.lookup(s, g, data["turn_id"], x["attachment_id"])


def test_recheck(conversation, monkeypatch):
    s, g, first, follow, call = conversation
    t = follow()["turn_id"]

    def fetch(url):
        s.db.execute("update turns set state='completed'")
        return b"test"

    monkeypatch.setattr(media, "fetch", fetch)
    with pytest.raises(PermissionError):
        call("attachment_get", turn_id=t, attachment_id=first["files"][0]["file_id"])


def test_unified_tools(conversation, monkeypatch):
    from dotlink import outbound

    s, g, first, follow, call = conversation
    aid = first["files"][0]["file_id"]
    pic = first["images"][0]["image_id"]

    def metadata(op, **kw):
        return call("attachment_" + op, **kw)["structuredContent"]

    assert metadata("list", limit=1)["has_more"]
    assert metadata("get", mode="info", attachment_id=aid)["filename"] == "大纲.doc"
    original = call("attachment_get", attachment_id=pic, mode="original")["content"][0]
    assert (
        original["mimeType"] == "image/png"
        and base64.b64decode(original["data"]) == png()
    )
    assert (
        call("attachment_get", attachment_id=pic)["content"][0]["mimeType"]
        == "image/jpeg"
    )
    t = follow()["turn_id"]
    assert (
        call("attachment_get", turn_id=t, attachment_id=aid)["content"][1]["resource"][
            "mimeType"
        ]
        == "application/msword"
    )
    sent = []
    monkeypatch.setattr(
        outbound,
        "send",
        lambda *a, **kw: sent.append(kw) or dict(status="accepted_by_ilink"),
    )
    g.add("wechat.send")
    call("attachment_send", request_id="a", attachment_id=aid, turn_id=t)
    call("attachment_send", request_id="b", attachment_id=pic)
    assert sent[0]["image"] == b"test" and sent[0]["filename"] == "大纲.doc"
    assert sent[1]["image"].startswith(b"\xff\xd8")
    sessions.choose(s.db, "b")
    assert not metadata("list")["items"]
    assert metadata("get", mode="info", attachment_id=aid)["status"] == "unavailable"
    assert call("attachment_get", attachment_id=pic)["isError"]
    sessions.choose(s.db, "b", 0)
    assert len(metadata("list")["items"]) == 2
    g.discard("wechat.read")
    with pytest.raises(PermissionError):
        call("attachment_send", request_id="c", attachment_id=pic)
    assert len(sent) == 2


def test_expired_and_cdn(conversation, monkeypatch):
    import httpx

    s, g, first, follow, call = conversation
    aid = first["files"][0]["file_id"]

    def gone(url):
        httpx.Response(410, request=httpx.Request("GET", url)).raise_for_status()

    monkeypatch.setattr(media, "fetch", gone)
    r = call("attachment_get", attachment_id=aid)
    assert r["isError"] and "重新发送" in str(r) and "doc-secret" not in str(r)
    s.db.execute("update attachments set at=0")
    assert "7 天" in str(call("attachment_get", attachment_id=aid))
    assert (
        first["images"][0]["image_id"]
        == call("attachment_list")["structuredContent"]["items"][0]["attachment_id"]
    )


def test_owner_and_subscription(conversation):
    s, g, first, follow, call = conversation
    aid = first["files"][0]["file_id"]
    sub = s.get("sub")
    s.put("sub", dict(sub, id="different"))
    assert call("attachment_get", attachment_id=aid)["isError"]
    s.put("sub", sub)
    s.put("grant_owner:g", "different")
    with pytest.raises(PermissionError):
        call("attachment_get", attachment_id=aid)


def test_attachment_modes(conversation, monkeypatch):
    s, g, first, follow, call = conversation
    aid = first["files"][0]["file_id"]
    pic = first["images"][0]["image_id"]
    assert (
        call("attachment_get", attachment_id=pic, mode="preview")["content"][0][
            "mimeType"
        ]
        == "image/jpeg"
    )
    assert (
        call("attachment_get", attachment_id=aid, mode="original")["content"][1]["type"]
        == "resource"
    )
    monkeypatch.setattr(media, "fetch", lambda url: pytest.fail("unexpected download"))
    assert (
        call("attachment_get", mode="info", attachment_id=aid)["structuredContent"][
            "size"
        ]
        == 4
    )
    assert call("attachment_get", mode="preview", attachment_id=aid)["isError"]
    assert call("attachment_get", mode="unknown", attachment_id=aid)["isError"]
    g.add("wechat.send")
    assert call(
        "attachment_send", request_id="r", attachment_id=pic, image_base64="AA=="
    )["isError"]
