from fastapi.testclient import TestClient
from fastapi import FastAPI
from dotlink import auth
from dotlink.store import Store
import re


def client(path):
    a = FastAPI()
    a.state.public = "https://dot.example"
    a.state.store = Store(path)
    a.state.store.put("admin", auth.digest("owner"))
    a.include_router(auth.router)
    return TestClient(a, follow_redirects=False)


def begin(c, challenge="A" * 43):
    url = "https://chatgpt.com/connector/oauth/"
    cid = c.post("/oauth/register", json={"redirect_uris": [url]}).json()["client_id"]
    p = dict(
        response_type="code",
        code_challenge_method="S256",
        code_challenge=challenge,
        redirect_uri=url,
        client_id=cid,
    )
    assert (
        c.get("/oauth/authorize", params=dict(p, redirect_uri=url + "evil")).status_code
        == 400
    )
    r = c.get("/oauth/authorize", params=p)
    return re.search('nonce value="([^"]+)', r.text)[1], p


def test_consent(tmp_path):
    c = client(tmp_path)
    nonce, _ = begin(c)
    r = c.post("/oauth/authorize", data=dict(nonce=nonce, choice="no"))
    assert "access_denied" in r.headers["location"]
    assert c.post("/oauth/authorize", data=dict(nonce=nonce)).status_code == 400


def grant(c, key="owner"):
    import hashlib
    import base64
    from urllib.parse import urlsplit, parse_qs

    verifier = "a" * 50
    n, p = begin(
        c,
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
        .decode()
        .rstrip("="),
    )
    loc = c.post("/oauth/authorize", data=dict(nonce=n, key=key, choice="yes")).headers[
        "location"
    ]
    data = dict(
        grant_type="authorization_code",
        code=parse_qs(urlsplit(loc).query)["code"][0],
        client_id=p["client_id"],
        redirect_uri=p["redirect_uri"],
        code_verifier=verifier,
    )
    assert (
        c.post("/oauth/token", data=dict(data, code_verifier="bad")).status_code == 400
    )
    t = c.post("/oauth/token", data=data).json()
    assert c.post("/oauth/token", data=data).status_code == 400
    return t, p


def test_tokens(tmp_path):
    from dotlink.main import service

    s = Store(tmp_path)
    s.put("admin", auth.digest("owner"))
    c = TestClient(
        service(s, "https://dot.example"),
        base_url="https://dot.example",
        follow_redirects=False,
    )
    t, p = grant(c)
    data = dict(
        grant_type="refresh_token",
        client_id=p["client_id"],
        refresh_token=t["refresh_token"],
    )
    assert c.post("/oauth/token", data=data).status_code == 200
    assert c.post("/oauth/token", data=data).status_code == 400
    h = {"authorization": "Bearer " + t["access_token"]}
    q = dict(jsonrpc="2.0", id=1, method="tools/list")
    assert "result" in c.post("/mcp", headers=h, json=q).json()
    c.post("/oauth/revoke", data={"token": t["access_token"]})
    assert c.post("/mcp", headers=h, json=q).status_code == 401


def test_deploy(tmp_path):
    from dotlink.main import service

    c = TestClient(
        service(Store(tmp_path), "https://dot.example"), base_url="https://dot.example"
    )
    assert "DotLink" in c.get("/").text
    assert c.get("/health").headers["x-dotlink"] == "0.1.0"
    assert c.get("/mcp", headers={"accept": "text/event-stream"}).status_code == 405
    assert c.get("/mcp", headers={"accept": "text/html"}).status_code == 200
    assert c.post("/mcp", json={}).status_code == 401
    assert c.get("/", headers={"host": "evil.example"}).status_code == 403
    assert c.post("/mcp", content=b"0" * 132000).status_code == 413


def test_home(tmp_path, monkeypatch):
    from dotlink import home
    from dotlink.main import service

    url = "https://dot.example"
    s = Store(tmp_path)
    c = TestClient(service(s, url), base_url=url, follow_redirects=False)

    def post(path, key="secret"):
        return c.post(path, data={"key": key}, headers={"Origin": url})

    assert c.get("/").headers["location"] == "/login"
    assert post("/login").status_code == 401
    s.put("admin", auth.digest("secret"))
    assert post("/login", "wrong").status_code == 401
    assert c.post("/login", data={"key": "secret"}).status_code == 403
    r = post("/login")
    assert r.status_code == 303 and all(
        x in r.headers["set-cookie"] for x in ("Secure", "HttpOnly", "SameSite=strict")
    )
    assert "私人消息通道" in c.get("/").text
    assert c.post("/mcp", json={}).status_code == 401
    token = c.cookies.get(home.COOKIE)
    post("/logout")
    assert c.get("/", headers={"cookie": home.COOKIE + "=" + token}).status_code == 303
    post("/login")
    s.put("admin", auth.digest("changed"))
    assert c.get("/").status_code == 303
    monkeypatch.setattr(home, "TTL", 0)
    post("/login", "changed")
    assert c.get("/").status_code == 303
    assert c.get("/.well-known/oauth-authorization-server").status_code == 200


def test_origin_policy(tmp_path):
    from dotlink.main import service

    url = "https://dot.example"
    s = Store(tmp_path)
    s.put("admin", auth.digest("owner"))
    c = TestClient(service(s, url), base_url=url, follow_redirects=False)
    assert c.get("/login").headers["referrer-policy"] == "strict-origin"
    for origin in ("null", "https://other.example"):
        assert (
            c.post(
                "/login", headers={"Origin": origin}, data={"key": "owner"}
            ).status_code
            == 403
        )
    assert (
        c.post("/login", headers={"Origin": url}, data={"key": "owner"}).status_code
        == 303
    )
    assert c.get("/").headers["referrer-policy"] == "strict-origin"
    assert c.post("/logout", headers={"Origin": url}).status_code == 303


def test_callback_policy(tmp_path):
    c = client(tmp_path)
    n, p = begin(c)
    r = c.get("/oauth/authorize", params=p)
    assert (
        "form-action 'self' https://chatgpt.com;"
        in r.headers["content-security-policy"]
    )
    data = dict(nonce=n, choice="yes", key="bad")
    bad = c.post("/oauth/authorize", data=data)
    assert bad.status_code == 401 and "本机授权码不正确" in bad.text
    data["key"] = "owner"
    ok = c.post("/oauth/authorize", data=data)
    assert ok.status_code == 303 and ok.headers["location"].startswith(
        p["redirect_uri"] + "?"
    )
    assert "已使用或已过期" in c.post("/oauth/authorize", data=data).text


def test_web_remember(tmp_path, monkeypatch):
    from dotlink import home
    from dotlink.main import service

    url = "https://dot.example"

    def client_for(store):
        return TestClient(
            service(store, url),
            base_url=url,
            follow_redirects=False,
            headers={"origin": url},
        )

    s = Store(tmp_path)
    s.put("admin", auth.digest("secret"))
    c = client_for(s)
    assert "记住这台设备" in c.get("/login").text
    data = {"key": "secret"}
    assert "Max-Age=28800" in c.post("/login", data=data).headers["set-cookie"]
    old = c.cookies.get(home.COOKIE)
    data["remember"] = "yes"
    assert "Max-Age=2592000" in c.post("/login", data=data).headers["set-cookie"]
    token = c.cookies.get(home.COOKIE)
    assert token not in str(s.get("web_sessions"))
    new = client_for(Store(tmp_path))

    def check(value):
        return new.get("/", headers={"cookie": home.COOKIE + "=" + value}).status_code

    assert check(old) == 303 and check(token) == 200
    c.post("/logout")
    assert check(token) == 303
    c.post("/login", data=data)
    token = c.cookies.get(home.COOKIE)
    future = home.time.time() + home.REMEMBER + 1
    monkeypatch.setattr(home.time, "time", lambda: future)
    assert check(token) == 303


def test_loopback_oauth_events(tmp_path, monkeypatch):
    import json
    import base64
    from dotlink import bootstrap, events, wire
    from dotlink.main import service

    origin = "http://127.0.0.1:8767"
    s = Store(tmp_path)
    key = "a" * 32
    monkeypatch.setenv("DOTLINK_ADMIN_KEY", key)
    bootstrap.configure_admin(s)
    c = TestClient(
        service(s, origin, local_port=8767), base_url=origin, follow_redirects=False
    )
    assert c.get("/health", headers={"host": "evil.example"}).status_code == 403
    assert (
        c.post(
            "/login", headers={"origin": "https://evil.example"}, data={"key": key}
        ).status_code
        == 403
    )
    assert (
        c.post("/login", headers={"origin": origin}, data={"key": key}).status_code
        == 303
    )
    assert c.get("/").status_code == 200
    assert c.post("/mcp", json={}).status_code == 401
    assert c.get("/.well-known/oauth-authorization-server").json()["issuer"] == origin
    t, p = grant(c, key)
    token = c.post(
        "/oauth/token",
        data=dict(
            grant_type="refresh_token",
            client_id=p["client_id"],
            refresh_token=t["refresh_token"],
        ),
    ).json()
    h = {"authorization": "Bearer " + token["access_token"]}

    def rpc(method, **params):
        return c.post(
            "/mcp",
            headers=h,
            json=dict(jsonrpc="2.0", id=1, method=method, params=params),
        ).json()["result"]

    assert rpc("tools/list")["tools"]
    assert rpc("events/list")["events"][0]["name"] == events.NAME
    monkeypatch.setattr(wire, "send", lambda v, b, i: json.dumps(b))
    delivery = dict(
        mode="webhook",
        url="https://api.openai.com/test",
        secret="whsec_" + base64.b64encode(b"x" * 32).decode(),
    )
    sub = rpc("events/subscribe", name=events.NAME, delivery=delivery)
    assert sub["id"] == events.current(s)["id"]
    rpc("events/unsubscribe", name=events.NAME, delivery=delivery)
    assert not events.current(s)
    monkeypatch.setenv("DOTLINK_ADMIN_KEY", "b" * 32)
    bootstrap.configure_admin(s)
    assert c.get("/").status_code == 303
