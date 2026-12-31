from contextlib import contextmanager
import socket
import httpx
import pytest
from dotlink import diagnostics, events, runtime, wire, health
from test_turns import queued


@pytest.mark.parametrize(
    "code,mode",
    [
        (503, "recover"),
        (429, "recover"),
        (403, "deny"),
        (503, "expired"),
        (503, "changed"),
        (503, "offline"),
        (503, "claimed"),
        (503, "damaged"),
        (503, "missing"),
    ],
)
def test_recovery(tmp_path, monkeypatch, code, mode):
    s, g, t, e = queued(tmp_path, monkeypatch)
    d = s.db

    def fail(*args):
        err = wire.CallbackError()
        err.status = code
        raise err

    monkeypatch.setattr(wire, "send", fail)
    d.execute("update queue set tries=4")
    events.deliver(s)
    runtime.maintenance(s)
    assert d.execute("select state from turns").fetchone()[0] == "held"
    d.execute("update recovery set due=1")
    if mode == "damaged":
        s.put("dbcheck", [0, False], False)
    if mode == "missing":
        d.execute("delete from inbox")
    if mode == "expired":
        d.execute("update recovery set expires=1")
    if mode == "changed":
        d.execute("update queue set sid='old'")
    if mode == "offline":
        s.put("poll", 0, False)
    if mode == "claimed":
        d.execute("insert into claims values('claim',?,0)", (t,))
    runtime.maintenance(s)
    q = d.execute("select * from queue").fetchone()
    assert q["id"] == e
    if mode != "recover":
        assert q["state"] == "closed"
        return
    assert q["state"] == "queued"
    events.deliver(s)
    runtime.maintenance(s)
    assert d.execute("select state,tries from queue").fetchone()[:] == ("closed", 6)
    assert diagnostics.report(s)["last_recovery"]
    assert diagnostics.report(s)["last_hook"]["http"] == code


def test_public_probe(monkeypatch):
    @contextmanager
    def stream(method, url, **kw):
        assert (
            method == "GET"
            and url == "https://dot.example/mcp"
            and not kw["follow_redirects"]
        )
        assert "Authorization" not in kw["headers"]
        yield httpx.Response(200, headers={"X-DotLink": "1"})

    monkeypatch.setattr(httpx, "stream", stream)
    assert diagnostics.probe("https://dot.example")["state"] == "ok"

    def dns(*a, **kw):
        raise httpx.ConnectError("private") from socket.gaierror()

    monkeypatch.setattr(httpx, "stream", dns)
    assert diagnostics.probe("https://dot.example")["state"] == "dns"


def test_dashboard(tmp_path, monkeypatch):
    from test_admin import browser

    c, s, t = browser(tmp_path, monkeypatch)
    s.put(
        "edge",
        dict(at=diagnostics.now(), state="dns", ms=5, failures=3, last_ok=None),
        False,
    )
    health.check(s)
    html = c.get("/diagnostics").text
    assert "本机域名解析失败" in html and "whsec_" not in html
    assert s.db.execute(
        "select 1 from issues where code like '本机访问公网%'"
    ).fetchone()
    c.cookies.clear()
    assert c.get("/diagnostics").status_code == 303
