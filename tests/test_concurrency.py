from concurrent.futures import ThreadPoolExecutor
import pytest
from test_turns import queued
from dotlink import events, runtime, turns


def add(s, i):
    s.db.execute(
        "insert into inbox(id,bid,at,body,ctx) select ?,bid,?, ?,ctx from inbox limit 1",
        (str(i), i * 10, str(i)),
    )


def claim(s, g, t):
    e = s.db.execute("select id from queue where turn=?", (t,)).fetchone()[0]
    return turns.read(s, "wechat_turn_start", dict(turn_id=t, request_id=e), g)


def test_slots(tmp_path, monkeypatch):
    s, g, a, e = queued(tmp_path, monkeypatch)
    for i in range(1, 4):
        add(s, i)
    with ThreadPoolExecutor(4) as pool:
        ts = list(filter(None, pool.map(lambda _: turns.batch(s), range(4))))
        results = list(pool.map(lambda _: claim(s, g, a), range(2)))
    assert len(ts) == 2 and sum(r["reply_allowed"] for r in results) == 1
    assert runtime.status(s)["active_turns"] == 3
    b = claim(s, g, ts[0])
    turns.finish(
        s,
        "wechat_turn_fail",
        dict(
            turn_id=ts[0], attempt_id=b["attempt_id"], reason="other", retryable=False
        ),
        g,
    )
    assert turns.batch(s)
    s.max_active = 1
    add(s, 5)
    assert not turns.batch(s)


def test_backoff(tmp_path, monkeypatch):
    s, g, a, e = queued(tmp_path, monkeypatch)
    s.db.execute("update queue set due=9999999999")
    add(s, 1)
    b = turns.batch(s)
    events.deliver(s)
    assert (
        s.db.execute("select state from queue where turn=?", (b,)).fetchone()[0]
        == "accepted"
    )


def test_invalid_limit(tmp_path, monkeypatch):
    monkeypatch.setenv("DOTLINK_MAX_ACTIVE_TURNS", "6")
    with pytest.raises(ValueError):
        queued(tmp_path, monkeypatch)
