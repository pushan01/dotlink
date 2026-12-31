from test_admin import browser
from test_concurrency import add, claim
from dotlink import outbound, ilink, turns, sessions


def test_flow(tmp_path, monkeypatch):
    c, s, t = browser(tmp_path, monkeypatch)
    monkeypatch.setattr(ilink, "request", lambda *a, **kw: {"ret": 0})
    cid = outbound.send(s, "<test-quoted>", "active_1")["send_id"]
    assert "&lt;test-quoted&gt;" in c.get("/traces/" + cid).text
    s.db.execute("update outbound set at=at-2")
    add(s, 2)
    turn = turns.batch(s)
    g = {"gid:g", "wechat.read"}
    assert claim(s, g, turn)["recent_outbound"][0]["text"] == "<test-quoted>"
    sessions.choose(s.db, "b")
    add(s, 3)
    assert claim(s, g, turns.batch(s))["recent_outbound"] == []
    assert "test-quoted" not in c.get("/messages?session=1").text
