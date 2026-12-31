import httpx
import pytest

from dotlink import ilink as w


def test_protocol(monkeypatch):
    with pytest.raises(w.ProtocolError):
        w.base(w.BASE + ".invalid")
    for code, ex in [(-14, w.Expired), (1, w.ProtocolError)]:

        def fake(self, url, code=code, **kw):
            assert kw["headers"]["Authorization"] == "Bearer fixture"
            return httpx.Response(
                200, json={"ret": code}, request=httpx.Request("POST", url)
            )

        monkeypatch.setattr(httpx.Client, "post", fake)
        with pytest.raises(ex):
            w.request("getupdates", {"base": w.BASE, "token": "fixture"})


def test_login(tmp_path, monkeypatch):
    from dotlink.store import Store

    s = Store(tmp_path)
    qr = dict(qrcode="q", qrcode_img_content="x")
    seq = iter(
        [
            qr,
            dict(status="expired"),
            qr,
            dict(
                status="confirmed", bot_token="t", ilink_user_id="u", ilink_bot_id="b"
            ),
        ]
    )
    monkeypatch.setattr(w, "request", lambda *a, **k: next(seq))
    w.login(s, lambda text: None)
    assert Store(tmp_path).get("binding")["owner"] == "u"
    w.logout(s)
    assert not s.get("binding")


def test_qr_post(monkeypatch):
    def post(self, url, **kw):
        assert (
            kw["json"] == {"local_token_list": []}
            and self.headers["iLink-App-Id"] == "bot"
        )
        return httpx.Response(
            200, json={"qrcode": "test"}, request=httpx.Request("POST", url)
        )

    monkeypatch.setattr(httpx.Client, "post", post)
    assert w.request("get_bot_qrcode", params={"bot_type": "3"})["qrcode"] == "test"


def test_optional_ret(monkeypatch):
    b = dict(base=w.BASE, token="test")
    data = {"get_updates_buf": "cursor"}

    def post(self, url, **kw):
        return httpx.Response(200, json=data, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx.Client, "post", post)
    assert w.request("getupdates", b) == data
    with pytest.raises(w.ProtocolError):
        w.request("sendmessage", b)
    data["errcode"] = 1
    with pytest.raises(w.ProtocolError):
        w.request("getupdates", b)
