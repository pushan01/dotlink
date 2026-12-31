from dotlink import instructions, rpc
from dotlink.store import Store


def test_background_policy(tmp_path):
    s = Store(tmp_path)
    p = rpc.dispatch(
        s,
        "tools/call",
        {"name": "wechat_bootstrap", "arguments": {"role": "worker"}},
        {"wechat.read"},
    )["content"][0]["text"]
    assert "后台任务通知" in p and "创建失败" in p and "wechat_send" in p
    assert "后台任务通知" not in instructions.current(s)["dispatch_text"]
    custom = dict(instructions.DEFAULT, process_text="custom")
    s.put("agent_instructions", custom)
    assert instructions.current(s) == custom
