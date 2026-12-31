import pytest
from dotlink.rpc import dispatch


def test_rpc():
    g = ["service.status"]
    assert "tools" in dispatch(None, "initialize", {}, g)["capabilities"]
    assert dispatch(None, "tools/list", {}, g)["tools"][0]["name"] == "wechat_status"
    with pytest.raises(NotImplementedError):
        dispatch(None, "bad", {}, g)
    with pytest.raises(PermissionError):
        dispatch(None, "tools/call", {"name": "wechat_status"}, [])


def test_send_discovery_upgrade():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from dotlink.rpc import router

    app = FastAPI()
    app.include_router(router)
    app.state.public = "https://dot.example"
    app.state.store = None
    g = {"wechat.reply", "events.subscribe", "wechat.read", "service.status"}
    app.state.authorize = lambda req: g
    c = TestClient(app)

    def post(method, name="wechat_send"):
        return c.post(
            "/mcp",
            json=dict(jsonrpc="2.0", id=1, method=method, params=dict(name=name)),
        )

    assert len(post("tools/list").json()["result"]["tools"]) == 20
    assert post("tools/call", "wechat_attachment_send").status_code == 403
    r = post("tools/call")
    assert r.status_code == 403
    assert r.headers["www-authenticate"].startswith('Bearer error="insufficient_scope"')
    assert "wechat.send" in r.headers["www-authenticate"]
    assert "events.subscribe" in r.headers["www-authenticate"]
    g.remove("wechat.reply")
    assert "wechat_send" not in str(post("tools/list").json())


def test_attachment_surface():
    g = {
        "wechat.send",
        "wechat.read",
        "wechat.reply",
        "service.status",
        "events.subscribe",
    }
    names = {t["name"] for t in dispatch(None, "tools/list", {}, g)["tools"]}
    assert {k for k in names if "attachment" in k} == {
        "wechat_attachment_list",
        "wechat_attachment_get",
        "wechat_attachment_send",
    }
    for k in (
        "wechat_get_image",
        "wechat_get_file",
        "wechat_send_image",
        "wechat_send_file",
        "wechat_attachment_info",
    ):
        assert k not in names
        with pytest.raises(NotImplementedError):
            dispatch(None, "tools/call", dict(name=k), g)


def test_merged_surface():
    from dotlink import auth, instructions

    g = set(auth.SCOPES.split())

    def names(grants):
        return {
            x["name"]
            for x in dispatch(None, "tools/list", {}, grants)["tools"]
            if x["name"].startswith(("wechat_session_", "todo_"))
        }

    expected = {
        "wechat_session_list",
        "wechat_session_switch",
        "wechat_session_update",
        "todo_query",
        "todo_add",
        "todo_update",
        "todo_state",
    }
    assert names(g) == expected
    assert names({"wechat.read"}) == {"wechat_session_list", "todo_query"}
    assert not names({"wechat.reply"})
    guide = instructions.DEFAULT["process_text"]
    assert all(name in guide for name in expected)
    for name in (
        "wechat_session_current",
        "wechat_session_create",
        "wechat_session_rename",
        "wechat_session_archive",
        "todo_list",
        "todo_get",
        "todo_summary",
        "todo_snooze",
        "todo_complete",
        "todo_archive",
        "todo_reopen",
    ):
        assert name not in guide
        with pytest.raises(NotImplementedError):
            dispatch(None, "tools/call", dict(name=name), g)


def test_emoji_instructions(tmp_path):
    from dotlink import instructions
    from dotlink.store import Store

    s = Store(tmp_path)
    result = dispatch(
        s,
        "tools/call",
        {"name": "wechat_bootstrap", "arguments": {"role": "worker"}},
        {"wechat.read"},
    )
    import json

    text = json.loads(result["content"][0]["text"])["instructions"]
    assert (
        "Unicode Emoji" in text and "🙂 微笑" in text and "保留原有方括号文字" in text
    )
    assert text.endswith(instructions.page(s)["rules"]["process_text"])
    assert "Unicode Emoji" not in instructions.DEFAULT["dispatch_text"]
