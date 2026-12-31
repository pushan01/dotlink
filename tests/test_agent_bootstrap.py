import json
import pytest
from dotlink import auth, events, instructions, rpc
from dotlink.store import Store, now


def load(s, role=None, grants=None):
    args = {} if role is None else {"role": role}
    if grants is None:
        grants = set(auth.SCOPES.split()) | {"gid:current"}
    out = rpc.dispatch(
        s, "tools/call", {"name": "wechat_bootstrap", "arguments": args}, grants
    )
    return json.loads(out["content"][0]["text"])


def test_roles(tmp_path, monkeypatch):
    s = Store(tmp_path)
    before = s.db.total_changes
    single = load(s)
    assert single == load(s, "all")
    assert (
        single["dispatch"] == "self" and "wechat_turn_start" in single["instructions"]
    )
    assert (
        "主 Dot" not in single["instructions"] and "WeDot" not in single["instructions"]
    )
    assert single["subscription"]["action"] == "subscribe"
    assert "wechat_process_instruction" not in rpc.tools
    assert "gid:" not in str(single)
    main = load(s, "coordinator")
    assert (
        main["dispatch"] == "delegate"
        and "wechat_turn_start" not in main["instructions"]
    )
    monkeypatch.setattr(
        events, "current", lambda s: pytest.fail("worker read subscription")
    )
    worker = load(s, "worker", {"wechat.read", "wechat.reply"})
    assert "subscription" not in worker and worker["missing_scopes"] == []
    assert "wechat_send" not in worker["tools"]
    assert worker["dispatch"] == "assigned" and "不创建订阅" in worker["instructions"]
    assert s.db.total_changes == before
    with pytest.raises(ValueError):
        load(s, "unknown")


def test_guard_and_reload(tmp_path):
    s = Store(tmp_path)
    blocked = load(s, grants={"wechat.read"})
    assert blocked["subscription"] == {"action": "blocked", "event": events.NAME}
    assert set(blocked["missing_scopes"]) == {
        "wechat.reply",
        "service.status",
        "events.subscribe",
    }
    end = now() + 500
    auth.issue_grant(s, "current", end)
    original = dict(gid="current", until=end, secret="never-export")
    s.put("sub", original)
    first = load(s)
    assert first["subscription"] == dict(
        action="keep", event=events.NAME, same_connection=True, expires=end
    )
    other = load(s, grants=set(auth.SCOPES.split()) | {"gid:other"})
    assert not other["subscription"]["same_connection"]
    assert "never-export" not in str(other)
    s.put(
        "agent_instructions",
        dict(dispatch_text="custom-dispatch", process_text="custom-process"),
    )
    assert "custom-process" not in first["instructions"]
    assert "custom-dispatch" in load(s, "coordinator")["instructions"]
    assert "custom-dispatch" not in load(s)["instructions"]
    assert load(s)["instructions"].endswith("custom-process")
    assert load(s, "worker")["instructions"].endswith("custom-process")
    assert s.get("sub") == original
    s.put("grant:current", 0)
    assert load(s)["subscription"]["action"] == "subscribe"


def test_old_defaults_and_custom_text(tmp_path):
    s = Store(tmp_path)
    custom = dict(
        dispatch_text=instructions.LEGACY_DISPATCH,
        process_text=instructions.LEGACY_PREFIX + "保留自定义正文",
    )
    s.put("agent_instructions", custom)
    assert "主 Dot" not in load(s)["instructions"]
    assert "保留自定义正文" in load(s)["instructions"]
    assert load(s, "worker")["instructions"].count(instructions.LEGACY_PREFIX) == 1
    assert "下列指令" not in load(s, "coordinator")["instructions"]
    assert s.get("agent_instructions") == custom
