from concurrent.futures import ThreadPoolExecutor
import pytest
from test_turns import queued
from test_concurrency import claim, add
from dotlink import auth, rpc, turns, sessions, instructions
from dotlink.store import now


def call(s, g, op, **args):
    return rpc.dispatch(
        s, "tools/call", dict(name="wechat_session_" + op, arguments=args), g
    )["structuredContent"]


def test_lifecycle(tmp_path, monkeypatch):
    s, g, t, e = queued(tmp_path, monkeypatch)
    auth.issue_grant(s, "agent", now() + 300)
    g = (g - {"gid:g"}) | {"gid:agent"}
    r = claim(s, g, t)
    assert r["session"]["session_id"] == r["current_session_id"] == 0
    a = dict(turn_id=t, attempt_id=r["attempt_id"])
    create = dict(**a, expected_session_id=0, request_id="create", title="收件箱")
    with ThreadPoolExecutor(2) as pool:
        pair = list(
            pool.map(
                lambda _: call(s, g, "switch", action="create", **create), range(2)
            )
        )
    assert sum(bool(x.get("duplicate")) for x in pair) == 1
    assert (
        call(s, g, "switch", action="create", **dict(create, title="conflict"))[
            "status"
        ]
        == "request_conflict"
    )
    assert call(s, g, "list", query="收件")["total"] == 1
    assert call(s, g, "list", query="无匹配")["current"]["session_id"] == 1
    assert (
        call(
            s,
            g,
            "switch",
            action="switch",
            **a,
            expected_session_id=0,
            session_id=0,
            request_id="late",
        )["status"]
        == "session_changed"
    )
    add(s, 3)
    b = turns.batch(s)
    current = claim(s, g, b)
    a = dict(turn_id=b, attempt_id=current["attempt_id"])
    assert current["session"]["title"] == "收件箱"
    assert (
        call(
            s,
            g,
            "update",
            **a,
            request_id="p",
            session_id=1,
            revision=1,
            action="archive",
        )["status"]
        == "protected"
    )
    assert (
        call(
            s,
            g,
            "update",
            action="rename",
            **a,
            request_id="r",
            session_id=1,
            revision=1,
            title="工作",
        )["session"]["revision"]
        == 2
    )
    assert (
        call(
            s,
            g,
            "switch",
            action="switch",
            **a,
            expected_session_id=1,
            session_id=0,
            request_id="switch",
        )["status"]
        == "ok"
    )
    assert (
        call(
            s,
            g,
            "update",
            **a,
            request_id="z",
            session_id=1,
            revision=1,
            action="archive",
        )["status"]
        == "revision_changed"
    )
    assert (
        call(
            s,
            g,
            "update",
            **a,
            request_id="x",
            session_id=1,
            revision=2,
            action="archive",
        )["status"]
        == "ok"
    )
    assert call(s, g, "list", archived=True)["sessions"][0]["title"] == "工作"
    assert (
        call(
            s,
            g,
            "update",
            **a,
            request_id="y",
            session_id=1,
            revision=3,
            action="restore",
        )["status"]
        == "ok"
    )
    assert sessions.current(s.db, "b") == 0


@pytest.mark.parametrize(
    "problem", ["scope", "binding", "lease", "attempt", "test", "ended"]
)
def test_reject(tmp_path, monkeypatch, problem):
    s, g, t, e = queued(tmp_path, monkeypatch)
    a = claim(s, g, t)["attempt_id"]
    if problem == "scope":
        g.remove("wechat.reply")
    if problem == "binding":
        s.put("binding", dict(id="other"))
    if problem == "lease":
        s.db.execute("update turns set lease=1")
    if problem == "attempt":
        a = "bad"
    if problem == "test":
        t = "test_probe"
    if problem == "ended":
        s.db.execute("update turns set state='completed'")
    with pytest.raises(PermissionError):
        call(
            s,
            g,
            "switch",
            action="create",
            turn_id=t,
            attempt_id=a,
            request_id="a",
            expected_session_id=0,
        )
    assert not s.db.execute("select * from topics").fetchall()


def test_discovery():
    names = {k for k in rpc.tools if k.startswith("wechat_session_")}
    assert len(names) == 3 and all(
        k in instructions.DEFAULT["process_text"] for k in names
    )
    assert instructions.parse(instructions.DEFAULT) == instructions.DEFAULT
    visible = rpc.dispatch(None, "tools/list", {}, ["wechat.read"])["tools"]
    assert {t["name"] for t in visible} & names == {
        "wechat_session_list",
    }


def test_reject_mixed_actions(tmp_path, monkeypatch):
    s, g, t, _ = queued(tmp_path, monkeypatch)
    a = dict(turn_id=t, attempt_id=claim(s, g, t)["attempt_id"], request_id="one")
    for args in [
        dict(action="switch"),
        dict(action="create", session_id=0),
        dict(action="switch", session_id=0, title="bad"),
        dict(action="rename"),
        {},
    ]:
        with pytest.raises(ValueError):
            call(s, g, "switch", **a, expected_session_id=0, **args)
    for args in [
        dict(action="rename"),
        dict(action="restore", title="bad"),
        dict(action="archive", title="bad"),
        dict(action="switch"),
    ]:
        with pytest.raises(ValueError):
            call(s, g, "update", **a, session_id=0, revision=0, **args)
    assert not s.db.execute("select 1 from session_ops").fetchone()
    assert call(s, g, "list", archived=True)["current"]["session_id"] == 0
