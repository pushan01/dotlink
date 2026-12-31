import pytest
from test_turns import queued
from test_concurrency import claim
from dotlink import rpc, progress, runtime, ilink
from concurrent.futures import ThreadPoolExecutor


def test_bubbles(tmp_path, monkeypatch):
    s, g, t, e = queued(tmp_path, monkeypatch)
    v = claim(s, g, t)
    clock = vclock = progress.now()
    monkeypatch.setattr(progress, "now", lambda: clock)
    calls = []

    def send(route, b, msg):
        calls.append(msg["item_list"][0]["text_item"]["text"])
        return {"ret": 0}

    monkeypatch.setattr(ilink, "request", send)
    a = dict(turn_id=t, attempt_id=v["attempt_id"], request_id="1", text="first")
    with ThreadPoolExecutor(2) as pool:
        results = list(
            pool.map(lambda _: rpc.call(s, "wechat_progress", a, g), range(2))
        )
    assert sum(bool(x["duplicate"]) for x in results) == 1
    with pytest.raises(ValueError):
        progress.send(s, dict(a, text="other"), g)
    a.update(request_id="2", text="second")
    assert progress.send(s, a, g)["retry_after"] == 3
    clock += 3
    assert progress.send(s, a, g)["lease_until"] == vclock + 603
    assert (
        rpc.call(s, "wechat_reply", dict(a, text="final", request_id="3"), g)["status"]
        == "accepted_by_ilink"
    )
    assert calls == ["first", "second", "final"]
    with pytest.raises(PermissionError):
        progress.send(s, dict(a, request_id="4"), g)


def test_cap(tmp_path, monkeypatch):
    s, g, t, e = queued(tmp_path, monkeypatch)
    v = claim(s, g, t)
    start = s.db.execute("select started from claims").fetchone()[0]
    monkeypatch.setattr(progress, "now", lambda: clock)
    monkeypatch.setattr(ilink, "request", lambda *a, **kw: dict(ret=0))
    for i in range(11):
        clock = start + i * 390
        if i == 10:
            clock = start + 3550
        a = dict(turn_id=t, attempt_id=v["attempt_id"], request_id=str(i), text="ok")
        r = progress.send(s, a, g)
        if i == 9:
            assert r["lease_until"] == start + 3600
    assert r["status"] == "limit"
    s.db.execute("update progress set state='sending'")
    runtime.recover(s)
    assert progress.send(s, dict(a, request_id="1"), g)["status"] == "uncertain"


def test_timeout(tmp_path, monkeypatch):
    s, g, t, e = queued(tmp_path, monkeypatch)
    v = claim(s, g, t)
    calls = []

    def timeout(*args, **kw):
        calls.append(1)
        raise TimeoutError()

    monkeypatch.setattr(ilink, "request", timeout)
    a = dict(
        turn_id=t, attempt_id=v["attempt_id"], request_id="timeout", text="checking"
    )
    assert progress.send(s, a, g)["status"] == "uncertain"
    assert progress.send(s, a, g)["duplicate"] and len(calls) == 1
    s.db.execute("update turns set lease=0")
    with pytest.raises(PermissionError):
        progress.send(s, dict(a, request_id="later"), g)
