from test_admin import browser
from dotlink import latency
from dotlink.store import now


def test_latency(tmp_path, monkeypatch):
    c, s, t = browser(tmp_path, monkeypatch)
    assert latency.summary([1, 2, 3]) == (3, 2, 2, 3, 3)
    d = s.db
    d.execute("update turns set state='completed'")
    d.execute("update inbox set at=?", (now() - 172800,))
    d.execute(
        "insert into replies values('rr',?,'rq','ok','accepted_by_ilink',?)",
        (t, now() - 172790),
    )
    d.execute("insert into sent_times values('rr',?)", (now() - 172790,))
    assert not latency.report(d, "b", "1")["slow"]
    assert latency.report(d, "b", "7")["slow"][0][1] == t
    assert "/traces/" + t in c.get("/metrics?period=30").text
    assert c.get("/metrics?period=0").status_code == 400


def test_wake(tmp_path):
    from test_inbox import fixture
    from dotlink import turns, inbox
    from test_events import subscribe
    from unittest.mock import patch

    s, b, m = fixture(tmp_path)
    turns.setup(s)
    import pytest

    with pytest.MonkeyPatch.context() as mp:
        subscribe(s, mp)
    inbox.receive(s, b, dict(msgs=[m]))
    assert s.wakeup.is_set()
    at = s.db.execute("select at from inbox").fetchone()[0]
    with patch("time.time", return_value=at + 0.1):
        assert not turns.batch(s) and s.batch_due == at + 1.5
    with patch("time.time", return_value=at + 1.5):
        assert turns.batch(s)
