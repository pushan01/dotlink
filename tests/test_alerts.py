from dotlink import alerts
from dotlink.store import now
from test_turns import queued


def test_notices(tmp_path, monkeypatch):
    s, *_ = queued(tmp_path, monkeypatch)
    log = []
    monkeypatch.setattr(alerts, "notify", lambda x: log.append(x) or "submitted")
    s.db.execute(
        "insert into issues(bid,code,level,opened,last) values('b','private','严重',?,?)",
        (now(), now()),
    )
    alerts.poll(s)
    assert not log
    s.db.execute("update issues set opened=opened-65")
    alerts.poll(s)
    alerts.poll(s)
    s.db.execute("update issues set closed=?", (now(),))
    alerts.poll(s)
    alerts.poll(s)
    assert log == ["open", "closed"]
