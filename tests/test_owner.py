import pytest
from test_turns import queued
from dotlink import events, rpc, auth
from dotlink.store import now, Store


def pair(tmp_path, monkeypatch):
    s, g, t, e = queued(tmp_path, monkeypatch)
    auth.issue_grant(s, "second", now() + 900)
    return s, (g - {"gid:g"}) | {"gid:second"}, dict(turn_id=t, request_id=e)


def test_second_grant(tmp_path, monkeypatch):
    s, g, a = pair(tmp_path, monkeypatch)
    assert rpc.call(s, "wechat_turn_start", a, g)["status"] == "processing"


@pytest.mark.parametrize(
    "key,value",
    [
        ("grant_owner:second", "foreign"),
        ("grant_owner:second", None),
        ("grant:second", 0),
        ("grant:g", 0),
        ("grant_owner:g", "foreign"),
    ],
)
def test_denied(tmp_path, monkeypatch, key, value):
    s, g, a = pair(tmp_path, monkeypatch)
    s.put(key, value)
    with pytest.raises(PermissionError):
        rpc.call(s, "wechat_turn_start", a, g)
    assert not s.db.execute("select count(*) from claims").fetchone()[0]


def test_subscription_and_event(tmp_path, monkeypatch):
    s, g, a = pair(tmp_path, monkeypatch)
    sub = events.current(s)
    p = dict(name=events.NAME, delivery=dict(mode="webhook", url=sub["url"]))
    events.subscribe(s, "events/unsubscribe", p, g)
    assert events.current(s) == sub
    with pytest.raises(ValueError):
        events.subscribe(s, "events/subscribe", p, g)
    with pytest.raises(PermissionError, match="scope"):
        rpc.dispatch(
            s,
            "tools/call",
            dict(name="wechat_turn_start", arguments=a),
            g - {"wechat.read"},
        )
    with pytest.raises(PermissionError, match="event") as err:
        rpc.call(s, "wechat_turn_start", dict(a, request_id="wrong"), g)
    rpc.log_rejection(s, dict(name="wechat_turn_start", arguments=a), err.value)
    assert (
        s.db.execute("select state from timeline where kind='claim_denied'").fetchone()[
            0
        ]
        == "event"
    )
    assert rpc.call(s, "wechat_turn_start", a, g)["status"] == "processing"


def test_legacy(tmp_path):
    s = Store(tmp_path)
    s.db.execute("delete from access.kv where k='owner_id'")
    s.put("grant:legacy", now() + 500)
    s.put("grant:expired", 0)
    s.db.close()
    s = Store(tmp_path)
    owner = s.get("owner_id")
    assert owner and s.get("grant_owner:legacy") == owner
    assert s.get("grant_owner:expired") is None
    s.put("grant:unknown", now() + 500)
    s.db.close()
    s = Store(tmp_path)
    assert s.get("owner_id") == owner and s.get("grant_owner:unknown") is None
