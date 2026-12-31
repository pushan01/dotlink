from fastapi.testclient import TestClient
from dotlink.store import Store
from dotlink.main import service
from dotlink.auth import digest


def test_setup(tmp_path, monkeypatch):
    s = Store(tmp_path)
    url = "https://dot.example"
    c = TestClient(service(s, url), base_url=url, follow_redirects=False)
    key = "a" * 32
    fields = dict(setup="b" * 32, key=key, confirm=key)
    assert "/setup" not in c.get("/login").text
    monkeypatch.setenv("DOTLINK_SETUP_KEY", fields["setup"])
    page = c.get("/login").text
    assert "/setup" in page and fields["setup"] not in page
    assert c.post("/setup", data=fields).status_code == 403
    c.headers["Origin"] = url
    for change in (
        {"setup": "wrong"},
        {"confirm": "mismatch"},
        {"key": "x", "confirm": "x"},
    ):
        assert c.post("/setup", data={**fields, **change}).status_code == 403
    assert not s.get("admin")
    assert c.post("/setup", data=fields).status_code == 303
    assert s.get("admin") == digest(key)
    assert c.post("/login", data={"key": key}).status_code == 303
    assert c.post("/setup", data=fields).status_code == 403
    s.put("admin", None)
    assert c.post("/setup", data=fields).status_code == 403
