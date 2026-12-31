import re
import base64
import pytest
from fastapi.testclient import TestClient
from dotlink import auth, ilink
from dotlink.store import Store
from dotlink.main import service

URL = "https://dot.example"


@pytest.fixture
def flow(tmp_path, monkeypatch):
    s = Store(tmp_path)
    s.put("admin", auth.digest("owner"))
    c = TestClient(service(s, URL), base_url=URL, follow_redirects=False)
    c.headers["origin"] = URL
    assert c.get("/wechat").status_code == 303
    assert c.post("/wechat/pair", data={"op": "start"}).status_code == 403
    assert c.post("/login", data={"key": "owner"}).status_code == 303
    html = c.get("/wechat").text
    csrf = re.search('data-csrf="([^"]+)"', html)[1]
    statuses = []

    def fake(route, params, **kw):
        if route == "get_bot_qrcode":
            return dict(qrcode="private", qrcode_img_content="https://example.com/qr")
        assert params["qrcode"] == "private"
        reply = statuses.pop(0)
        if reply.get("status") == "confirmed" and reply.pop("check", False):
            assert params["verify_code"] == "345"
        return reply

    monkeypatch.setattr(ilink, "request", fake)

    def post(op, **kw):
        return c.post("/wechat/pair", data=dict(op=op, csrf=csrf, **kw))

    return c, s, post, statuses


def confirmed():
    return dict(
        status="confirmed",
        bot_token="secret",
        ilink_bot_id="bot",
        ilink_user_id="owner",
    )


def test_qr(flow):
    c, s, post, statuses = flow
    assert c.post("/wechat/pair", data=dict(op="start")).status_code == 403
    r = post("start")
    assert "private" not in r.text and base64.b64decode(r.json()["image"]).startswith(
        b"\x89PNG"
    )
    i = r.json()["id"]
    assert post("poll", id="wrong").status_code == 403
    statuses.extend(
        [
            dict(status="scaned_but_redirect", redirect_host="ilinkai2.weixin.qq.com"),
            dict(status="need_verifycode"),
            dict(confirmed(), check=True),
        ]
    )
    assert post("poll", id=i).json()["status"] == "scaned"
    assert post("poll", id=i).json()["status"] == "need_verifycode"
    assert post("poll", id=i, code="no").status_code == 400
    assert post("poll", id=i, code="345").json() == dict(status="confirmed")
    assert s.get("binding")["token"] == "secret"
    assert "微信已绑定" in c.get("/wechat").text
    assert post("start").status_code == 409


@pytest.mark.parametrize(
    "mode", ["different", "rebind", "redirect", "cancel", "timeout", "logout"]
)
def test_pairing_guards(flow, mode):
    c, s, post, statuses = flow
    old = dict(owner="owner", bot="bot", id="old", token="old")
    s.put("binding", old)
    s.put("expired", "old")
    i = post("start").json()["id"]
    if mode == "cancel":
        assert post("cancel", id=i).json()["status"] == "cancelled"
        assert post("poll", id=i).status_code == 403
    elif mode == "logout":
        c.post("/logout")
        assert post("poll", id=i).status_code == 403
    elif mode == "timeout":
        s.pairing["until"] = 0
        assert post("poll", id=i).json()["status"] == "expired"
    elif mode == "redirect":
        statuses.append(dict(status="scaned_but_redirect", redirect_host="bad.example"))
        assert post("poll", id=i).json()["status"] == "error"
    elif mode == "different":
        statuses.append(dict(confirmed(), ilink_user_id="other"))
        assert post("poll", id=i).json()["status"] == "different"
    else:
        statuses.append(confirmed())
        assert post("poll", id=i).json()["status"] == "confirmed"
        assert s.get("binding")["id"] == "old" and not s.get("expired")
        return
    assert s.get("binding") == old
