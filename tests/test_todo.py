import pytest
from dotlink import todo, turns
from dotlink.store import Store


@pytest.fixture
def env(tmp_path, monkeypatch):
    s = Store(tmp_path)
    turns.setup(s)
    s.put("binding", dict(id="b", owner="me", bot="bot"))
    monkeypatch.setattr(todo, "now", lambda: 1800000000)
    return s, todo.owner(s.get("binding"))


def test_lifecycle(env):
    s, p = env
    d = s.db
    a = dict(title="开会", tags="工作", remind_at=todo.iso(todo.now() + 90))
    r = todo.mutate(d, p, "add", a, "1")
    assert todo.mutate(d, p, "add", a, "1")["duplicate"]
    assert todo.search(d, p, "today", "工作")["total"] == 1
    assert not todo.search(d, "other")["total"]
    args = dict(id=r["id"], revision=1)
    todo.mutate(d, p, "update", dict(args, remind_at=todo.iso(todo.now() + 180)), "2")
    with pytest.raises(ValueError):
        todo.mutate(d, p, "complete", args, "3")
    for i, op in enumerate(["complete", "reopen", "archive", "delete"], 2):
        todo.mutate(d, p, op, dict(id=r["id"], revision=i), op)
    assert not todo.search(d, p, "all")["total"]
    assert not d.execute("select * from reminders where state='pending'").fetchone()


def test_delivery(env, monkeypatch):
    from dotlink import reminders, runtime, ilink
    from concurrent.futures import ThreadPoolExecutor

    s, p = env
    sent = []
    monkeypatch.setattr(ilink, "request", lambda n, b, msg: sent.append(msg) or {})
    clock = todo.now()
    monkeypatch.setattr(reminders, "now", lambda: clock + 61)
    for i in range(2):
        todo.mutate(
            s.db, p, "add", dict(title="提醒", remind_at=todo.iso(clock + 60)), str(i)
        )
    reminders.tick(s)
    assert not sent
    s.put("poll", clock + 61, False)
    monkeypatch.setattr(reminders, "now", lambda: clock + 80)
    with ThreadPoolExecutor(3) as pool:
        list(pool.map(reminders.tick, [s] * 4))
    assert len(sent) == 2
    assert (
        s.db.execute(
            "select count(*) from reminders where state='accepted_by_ilink'"
        ).fetchone()[0]
        == 2
    )
    s.db.execute("update reminders set state='sending'")
    runtime.recover(s)
    reminders.tick(s)
    assert len(sent) == 2


def test_expired_digest_uncertain(env, monkeypatch):
    from dotlink import reminders, ilink

    s, p = env
    ts = todo.now() + 90000
    monkeypatch.setattr(reminders, "now", lambda: ts)
    s.put("poll", ts, False)
    todo.mutate(
        s.db, p, "add", dict(title="过期", remind_at=todo.iso(todo.now() + 60)), "a"
    )
    s.db.execute("insert into digests values(?,'00:00',1)", (p,))
    calls = []

    def timeout(*a, **kw):
        calls.append(1)
        raise TimeoutError()

    monkeypatch.setattr(ilink, "request", timeout)
    for _ in range(3):
        reminders.tick(s)
    assert len(calls) == 1
    assert {r[0] for r in s.db.execute("select state from reminders")} == {
        "expired",
        "uncertain",
    }


def test_tools(tmp_path, monkeypatch):
    from test_turns import queued
    from test_concurrency import claim
    from dotlink import rpc

    s, g, t, e = queued(tmp_path, monkeypatch)
    a = dict(turn_id=t, attempt_id=claim(s, g, t)["attempt_id"], request_id="one")

    def call(op, **kw):
        return rpc.dispatch(s, "tools/call", dict(name="todo_" + op, arguments=kw), g)[
            "structuredContent"
        ]

    when = todo.iso(todo.now() + 600)
    g.discard("wechat.send")
    assert "error" in call("add", **a, title="开会", remind_at=when)
    g.add("wechat.send")
    r = call("add", **a, title="开会", remind_at=when)
    assert call("add", **a, title="开会", remind_at=when)["duplicate"]
    assert call("query", action="list")["total"] == 1
    assert (
        call("query", action="get", id=r["id"])["last_reminder"]["state"] == "pending"
    )
    assert (
        call(
            "state",
            action="complete",
            **dict(a, request_id="two"),
            id=r["id"],
            revision=1,
        )["state"]
        == "done"
    )
    with pytest.raises(PermissionError):
        call("add", **dict(a, attempt_id="bad"), title="x")


def test_local(env):
    from dotlink import inbox
    from test_commands import message

    s, p = env
    b = s.get("binding")
    msgs = [
        message(
            dict(
                message_type=1, from_user_id="me", to_user_id="bot", context_token="x"
            ),
            i,
            x,
        )
        for i, x in enumerate(
            ["/todo add 买牛奶", "/todo", "/todo today", "/todo done 1"], 1
        )
    ]
    for _ in range(2):
        inbox.receive(s, b, dict(msgs=msgs))
    assert todo.search(s.db, p, "done")["total"] == 1
    assert s.db.execute("select count(*) from local_commands").fetchone()[0] == 4


def test_web_todos(tmp_path, monkeypatch):
    import re
    from test_admin import browser

    c, s, _ = browser(tmp_path, monkeypatch)
    html = c.get("/todos").text
    csrf = re.search('name="csrf" value="([^"]+)"', html)[1]

    def post(op, rev=0, target="", **kw):
        return c.post(
            "/manage",
            data=dict(
                csrf=csrf, action="todo_" + op, target=target, revision=str(rev), **kw
            ),
        )

    def confirm(op, rev=0, target="", **kw):
        r = post(op, rev, target, **kw)
        assert r.status_code == 200
        nonce = re.search('name="confirm" value="([^"]+)"', r.text)[1]
        if op == "add":
            assert not s.db.execute("select * from todos").fetchone()
        assert post(op, rev, target, confirm=nonce, **kw).status_code == 303
        assert post(op, rev, target, confirm=nonce, **kw).status_code == 409

    confirm(
        "add",
        title="<b>买牛奶</b>",
        form_id="abc",
        priority="high",
        remind_at="2031-12-31T15:00:00",
    )
    html = c.get("/todos").text
    assert "&lt;b&gt;买牛奶&lt;/b&gt;" in html and "2031-12-31T15:00" in html
    confirm("digest", clock="09:30")
    assert post("digest", clock="10:00").status_code == 409
    confirm("complete", 1, "1")
    assert (
        s.db.execute("select count(*) from reminders where state='pending'").fetchone()[
            0
        ]
        == 0
    )
    confirm("delete", 2, "1")


def test_series(env):
    from dotlink import schedule

    s, p = env
    d = s.db
    a = dict(
        title="月末",
        repeat="monthly",
        remind_at="2032-01-31T10:00+08:00",
        due_at="2032-01-31T11:00+08:00",
    )
    todo.mutate(d, p, "add", a, "a")
    r = todo.mutate(d, p, "complete", dict(id=1, revision=1), "b")
    assert r["remind_at"].startswith("2032-02-29")
    schedule.roll(d, p, todo.parse("2032-03-01T09:00+08:00"))
    v = todo.view(todo.get(d, p, 1))
    assert v["due_at"].startswith("2032-03-31T11")
    todo.mutate(d, p, "archive", dict(id=1, revision=3), "c")
    assert not d.execute("select 1 from reminders where state='pending'").fetchone()
    for rule, day in [("weekdays", 5), ("weekly", 9), ("daily", 3)]:
        r = dict(repeat=rule, remind_at=todo.parse("2027-04-02T09:00+08:00"))
        assert todo.local(schedule.following(r)).day == day


def test_multi_snooze(env, monkeypatch):
    from dotlink import reminders

    s, p = env
    d = s.db
    ts = todo.now()
    sent = []
    monkeypatch.setattr(
        reminders.outbound,
        "send",
        lambda s, text, *args, **kw: (
            sent.append(text) or dict(status="accepted_by_ilink")
        ),
    )
    a = dict(
        title="多次",
        remind_at=todo.iso(ts + 90000),
        lead_minutes="60,1440,60",
        repeat="weekly",
    )
    todo.mutate(d, p, "add", a, "a")

    def pending():
        return [
            r[0] - ts
            for r in d.execute(
                "select scheduled from reminders where state='pending' order by scheduled"
            )
        ]

    assert pending() == [3600, 86400, 90000]

    def tick(delay):
        s.put("poll", ts + delay, False)
        monkeypatch.setattr(reminders, "now", lambda: ts + delay)
        reminders.tick(s)

    tick(3600)
    assert "提前提醒" in sent[0]
    b = dict(id=1, revision=1, minutes=10)
    todo.mutate(d, p, "snooze", b, "b", clock=ts + 3600)
    assert todo.mutate(d, p, "snooze", b, "b", clock=ts + 3699)["duplicate"]
    assert pending() == [4200, 86400, 90000]
    tick(4200)
    tick(4201)
    assert len(sent) == 2 and "延后" in sent[-1]
    todo.mutate(d, p, "complete", dict(id=1, revision=2), "c")
    assert pending() == [604800 + x for x in (3600, 86400, 90000)]
    with pytest.raises(ValueError):
        todo.mutate(d, p, "snooze", dict(id=1, revision=3, minutes=43200), "d")
    with pytest.raises(ValueError):
        todo.mutate(d, p, "add", dict(a, repeat="daily"), "e")


def test_roll_after_sleep(env, monkeypatch):
    from dotlink import reminders

    s, p = env
    a = dict(title="周一", repeat="daily", remind_at="2031-01-01T09:00+08:00")
    todo.mutate(s.db, p, "add", a, "a")
    ts = todo.parse("2031-01-04T10:00+08:00")
    s.put("poll", ts, False)
    sent = []
    monkeypatch.setattr(reminders, "now", lambda: ts)
    monkeypatch.setattr(
        reminders.outbound,
        "send",
        lambda *args, **kw: sent.append(1) or dict(status="accepted_by_ilink"),
    )
    for _ in range(3):
        reminders.tick(s)
    assert sent == [1]
    assert todo.view(todo.get(s.db, p, 1))["remind_at"].startswith("2031-01-04")


def test_reminder_issues(env):
    from dotlink import reminders

    s, p = env
    ts = todo.now()
    for state in ("pending", "expired", "uncertain", "rejected", "accepted_by_ilink"):
        s.db.execute(
            "insert into reminders(key,person,scheduled,state,updated) values(?,?,?,?,?)",
            (state, p, ts - 180, state, ts),
        )
    assert len(reminders.issues(s.db, p, ts)) == 4
    assert not reminders.issues(s.db, "other", ts)
    s.db.execute("update reminders set state='cancelled' where state='pending'")
    assert not reminders.issues(s.db, p, ts + 86401)


def test_schedule_tools(tmp_path, monkeypatch):
    from test_turns import queued
    from test_concurrency import claim
    from dotlink import rpc, todo_tools

    s, g, t, _ = queued(tmp_path, monkeypatch)
    aid = claim(s, g, t)["attempt_id"]

    def call(op, req, **kw):
        if req:
            kw.update(turn_id=t, attempt_id=aid, request_id=req)
        return rpc.dispatch(s, "tools/call", dict(name="todo_" + op, arguments=kw), g)[
            "structuredContent"
        ]

    g.add("wechat.send")
    r = call(
        "add",
        "a",
        title="开会",
        repeat="weekly",
        lead_minutes="1440,60",
        remind_at=todo.iso(todo.now() + 172800),
    )
    i = r["id"]
    assert len(call("query", None, action="get", id=i)["pending_reminders"]) == 3
    g.remove("wechat.send")
    assert "error" in call("update", "b", action="snooze", id=i, revision=1, minutes=10)
    assert "error" in call("state", "c", action="complete", id=i, revision=1)
    g.add("wechat.send")
    assert call("update", "b", action="snooze", id=i, revision=1, minutes=10)[
        "snooze_at"
    ]
    assert len(call("query", None, action="get", id=i)["pending_reminders"]) == 4
    assert "error" in call(
        "update", "d", action="update", id=i, revision=2, lead_minutes="0"
    )
    assert "再提醒" in todo_tools.command(s, s.db, "local1", f"/todo snooze {i} 5")
    assert "下期" in todo_tools.command(s, s.db, "local2", f"/todo done {i}")
    assert call("state", "e", action="archive", id=i, revision=4)["state"] == "archived"
    assert not call("query", None, action="get", id=i)["pending_reminders"]


def test_coalesce_and_roll_lead(env, monkeypatch):
    from dotlink import reminders

    s, p = env
    a = dict(
        title="早会",
        repeat="daily",
        lead_minutes="720,30",
        remind_at="2031-01-01T09:00+08:00",
    )
    todo.mutate(s.db, p, "add", a, "a")
    sent = []
    monkeypatch.setattr(
        reminders.outbound,
        "send",
        lambda s, text, *args, **kw: (
            sent.append(text) or dict(status="accepted_by_ilink")
        ),
    )
    for h in ("09:01", "09:02", "21:00", "21:01"):
        ts = todo.parse("2031-01-01T" + h + "+08:00")
        s.put("poll", ts, False)
        monkeypatch.setattr(reminders, "now", lambda ts=ts: ts)
        reminders.tick(s)
    assert len(sent) == 2
    assert "提前提醒" not in sent[0] and "提前提醒" in sent[1]


def test_merged_todo_actions(tmp_path, monkeypatch):
    from test_turns import queued
    from test_concurrency import claim
    from dotlink import rpc

    s, g, t, _ = queued(tmp_path, monkeypatch)
    aid = claim(s, g, t)["attempt_id"]

    def call(name, req=None, **kw):
        if req:
            kw.update(turn_id=t, attempt_id=aid, request_id=req)
        return rpc.dispatch(
            s, "tools/call", dict(name="todo_" + name, arguments=kw), g
        )["structuredContent"]

    assert "summary" in call("query", action="summary")
    for args in [
        dict(action="list", id=1),
        dict(action="get"),
        dict(action="summary", mode="today"),
        dict(action="complete"),
        {},
    ]:
        with pytest.raises(ValueError):
            call("query", **args)
    i = call("add", "a", title="旧")["id"]
    for args in [
        dict(action="update"),
        dict(action="snooze"),
        dict(action="snooze", minutes=10, title="bad"),
        dict(action="update", minutes=10, title="bad"),
        dict(action="complete"),
    ]:
        with pytest.raises(ValueError):
            call("update", "b", id=i, revision=1, **args)
    assert (
        call("update", "b", id=i, revision=1, action="update", title="新")["revision"]
        == 2
    )
    assert call("query", action="get", id=i)["title"] == "新"
    assert call("state", "c", id=i, revision=2, action="complete")["state"] == "done"
    assert call("state", "c", id=i, revision=2, action="complete")["duplicate"]
    assert "error" in call("state", "c", id=i, revision=2, action="archive")
    assert call("state", "d", id=i, revision=3, action="reopen")["state"] == "open"
