from dotlink import runtime, turns
from dotlink.store import Store


def test_window(tmp_path, monkeypatch):
    s = Store(tmp_path)
    turns.setup(s)
    monkeypatch.setattr(runtime, "now", lambda: 2000 * 60)
    assert runtime.report(s)["missing_minutes"] == 1440
    runtime.sample(s)
    with s.tx() as d:
        d.executemany(
            "insert into samples values(?,?,1,0,0)",
            [(559, 1), (560, 1), (1996, 0), (1997, 1), (1999, 1), (2001, 1)],
        )
    v = runtime.report(s)
    assert (v["observed_minutes"], v["ready_minutes"], v["trailing_ready_minutes"]) == (
        4,
        3,
        1,
    )
    assert s.db.execute("select count(*) from samples").fetchone()[0] == 7


def test_duration(tmp_path, monkeypatch):
    s = Store(tmp_path)
    turns.setup(s)
    monkeypatch.setattr(runtime, "now", lambda: 120000)
    s.put("binding", {"id": "me"})
    with s.tx() as d:
        for n in range(24):
            k = str(n)
            bid = "other" if n == 22 else "me"
            at = 110000 + n
            d.execute(
                "insert into turns values(?,?,'completed',null,null,?,?)",
                (k, bid, at, "manual" if n == 23 else None),
            )
            d.execute(
                "insert into replies values(?,?,?,null,'accepted_by_ilink',?)",
                (k, k, k, at),
            )
            d.execute(
                "insert into inbox(id,bid,at,turn) values(?,?,?,?)", (k, bid, at - n, k)
            )
    assert runtime.report(s)["receive_to_submit_seconds"] == dict(
        count=20, median=11.5, p95=20
    )
