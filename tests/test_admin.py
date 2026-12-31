from test_turns import queued
from dotlink import events, wire


def test_ledger(tmp_path, monkeypatch):
    s, g, t, e = queued(tmp_path, monkeypatch)
    monkeypatch.setattr(wire, "send", lambda *a: 204)
    events.deliver(s)
    rows = [
        dict(x)
        for x in s.db.execute("select * from timeline where ref=? order by id", (t,))
    ]
    assert [x["kind"] for x in rows] == ["turns", "queue", "webhook", "queue"]
    assert rows[2]["http"] == 204 and "hello" not in str(rows)


def test_health(tmp_path, monkeypatch):
    from dotlink import health

    s, g, t, e = queued(tmp_path, monkeypatch)
    health.check(s, True)
    health.check(s)
    assert (
        s.db.execute(
            "select count(*) from issues where code='微信未连接' and closed is null"
        ).fetchone()[0]
        == 0
    )
    s.put("expired", "b")
    health.check(s)
    health.check(s)
    s.put("expired", None)
    health.check(s)
    assert (
        s.db.execute(
            "select count(*) from issues where code='微信授权失效' and closed is not null"
        ).fetchone()[0]
        == 1
    )


def browser(tmp_path, monkeypatch):
    from dotlink import auth
    from dotlink.main import service
    from fastapi.testclient import TestClient

    s, g, t, e = queued(tmp_path, monkeypatch)
    s.put("admin", auth.digest("key"))
    c = TestClient(
        service(s, "https://dot.example"),
        base_url="https://dot.example",
        follow_redirects=False,
    )
    c.headers.update({"origin": "https://dot.example"})
    assert c.post("/login", data={"key": "key"}).status_code == 303
    return c, s, t


def test_routes(tmp_path, monkeypatch):
    from dotlink.admin import PAGES

    c, s, t = browser(tmp_path, monkeypatch)
    for p in PAGES:
        r = c.get("/" + p)
        assert r.status_code == 200 and "no-store" in r.headers["cache-control"]
    c.cookies.clear()
    for p in PAGES:
        assert c.get("/" + p).status_code == 303


def test_overview(tmp_path, monkeypatch):
    c, s, t = browser(tmp_path, monkeypatch)
    r = c.get("/")
    assert t in r.text and "缺采" in r.text and "hello" not in r.text


def test_messages(tmp_path, monkeypatch):
    c, s, t = browser(tmp_path, monkeypatch)
    s.db.execute("update inbox set body='<script>evil</script>'")
    assert "&lt;script&gt;evil" in c.get("/messages?q=evil&view=chat").text
    s.put("binding", dict(id="else"))
    assert "evil" not in c.get("/messages").text


def test_trace_scope(tmp_path, monkeypatch):
    c, s, t = browser(tmp_path, monkeypatch)
    assert t in c.get("/traces?state=queued").text
    assert t not in c.get("/traces?state=failed").text
    assert c.get("/traces/" + t).status_code == 200
    s.put("binding", dict(id="new"))
    assert c.get("/traces/" + t).status_code == 404


def test_timeline(tmp_path, monkeypatch):
    c, s, t = browser(tmp_path, monkeypatch)
    monkeypatch.setattr(wire, "send", lambda *a: 204)
    events.deliver(s)
    html = c.get("/traces/" + t).text
    assert "HTTP 204" in html and "首个气泡" in html and html.count("hello") == 2


def test_tasks(tmp_path, monkeypatch):
    from test_concurrency import add
    from dotlink import turns

    c, s, t = browser(tmp_path, monkeypatch)
    add(s, 2)
    b = turns.batch(s)
    s.db.execute(
        "insert into waits values(?,?,?,?,1,'waiting')",
        (b, "req", "a", '["' + t + '"]'),
    )
    html = c.get("/turns").text
    assert "被依赖" in html and "/traces/" + t in html


def test_probe_guard(tmp_path, monkeypatch):
    c, s, t = browser(tmp_path, monkeypatch)
    html = c.get("/subscriptions").text
    assert "whsec_" not in html and "api.openai.com" not in html
    assert c.post("/manage", data={"action": "probe"}).status_code == 403
    import re

    token = re.search('name="csrf" value="([^"]+)"', html)[1]

    def post(**fields):
        return c.post(
            "/manage", data=dict(csrf=token, action="probe", target="", **fields)
        )

    r = post()
    nonce = re.search('name="confirm" value="([^"]+)"', r.text)[1]
    assert post(confirm=nonce).status_code == 303
    assert post(confirm=nonce).status_code == 409
    assert (
        s.db.execute("select count(*) from queue where turn glob 'test_*'").fetchone()[
            0
        ]
        == 1
    )


def test_stale(tmp_path, monkeypatch):
    from dotlink import actions
    from fastapi import HTTPException
    import pytest

    c, s, t = browser(tmp_path, monkeypatch)
    with pytest.raises(HTTPException):
        actions.snapshot(s, "abandon", t)
    s.db.execute("update turns set state='held'")
    stamp = actions.snapshot(s, "abandon", t)
    assert "放弃轮次" in c.get("/issues").text
    actions.apply(s, "abandon", t, {}, stamp)
    with pytest.raises(HTTPException):
        actions.apply(s, "abandon", t, {}, stamp)
    assert s.db.execute("select count(*) from audit").fetchone()[0] == 1


def test_metrics(tmp_path, monkeypatch):
    from dotlink import runtime

    c, s, t = browser(tmp_path, monkeypatch)
    runtime.sample(s)
    s.db.execute("update samples set minute=minute-1,connected=1,subscribed=1")
    assert "1439 分钟缺采" in c.get("/metrics").text


def test_settings(tmp_path, monkeypatch):
    from dotlink import actions
    from dotlink.store import Store
    import pytest

    c, s, t = browser(tmp_path, monkeypatch)
    assert "通信参数" in c.get("/settings").text
    stamp = actions.snapshot(s, "settings", "")
    f = {"cfg_" + k: str(v) for k, v in s.options.items()}
    with pytest.raises(ValueError):
        actions.apply(s, "settings", "", dict(f, cfg_max_active="99"), stamp)
    actions.apply(s, "settings", "", dict(f, cfg_max_active="1"), stamp)
    assert Store(tmp_path).max_active == s.max_active == 1
    actions.apply(s, "reset", "", {}, actions.snapshot(s, "reset", ""))
    assert s.max_active == 3


def test_no_arbitrary_audit_target():
    import pytest
    from fastapi import HTTPException
    from dotlink import actions

    for op in ("probe", "unlink", "reset", "settings"):
        with pytest.raises(HTTPException) as exc:
            actions.snapshot(None, op, "unexpected")
        assert exc.value.status_code == 400


def test_trace_content(tmp_path, monkeypatch):
    c, s, t = browser(tmp_path, monkeypatch)
    for n, body in enumerate(["<script>bad</script>", "第二次进展"]):
        s.db.execute(
            "insert into progress values(?,?,?,?,1,'sending')", (t, str(n), "a", body)
        )
        s.db.execute("update progress set state='accepted_by_ilink' where turn=?", (t,))
    s.db.execute(
        "insert into replies values('r',?,'req',?,'replying',2)",
        (t, "长文" * 200 + "结尾"),
    )
    for legacy in (False, True):
        if legacy:
            s.db.execute("delete from timeline where ref=?", (t,))
        html = c.get("/traces/" + t).text
        assert html.index("&lt;script&gt;bad") < html.index("第二次进展")
        assert (
            "<script>bad" not in html and html.count("结尾") == 1 and "展开全文" in html
        )
        assert "第二次进展" not in c.get("/traces").text


def test_instructions(tmp_path, monkeypatch):
    import re
    import pytest
    from dotlink import rpc

    c, s, t = browser(tmp_path, monkeypatch)
    import json
    import html

    name = "wechat_bootstrap"

    def read(scopes=("wechat.read",)):
        out = rpc.dispatch(
            s, "tools/call", {"name": name, "arguments": {"role": "worker"}}, scopes
        )
        return json.loads(out["content"][0]["text"])["instructions"]

    with pytest.raises(PermissionError):
        read(["service.status"])
    assert rpc.tools[name][1]["annotations"]["readOnlyHint"]
    default = read()
    page = c.get("/instructions").text
    token = re.search('name="csrf" value="([^"]+)"', page)[1]

    def save(op, **kwargs):
        fields = dict(action=op, csrf=token, **kwargs)
        r = c.post("/manage", data=fields)
        nonce = re.search('name="confirm" value="([^"]+)"', r.text)[1]
        return c.post("/manage", data=dict(action=op, csrf=token, confirm=nonce))

    assert (
        save(
            "instructions",
            dispatch_text="分发示例",
            process_text="正文<script>例</script>",
        ).status_code
        == 303
    )
    assert read().endswith("正文<script>例</script>")
    page = c.get("/instructions").text
    prompts = re.findall(r'id="init[123]">(.*?)</div>', page, re.S)
    assert len(prompts) == 3
    for role, prompt in zip(("all", "coordinator", "worker"), prompts):
        assert f'role="{role}"' in html.unescape(prompt) and name in prompt
        assert "分发示例" not in prompt and "正文" not in prompt
    assert "正文&lt;script&gt;" in page and "复制更新指令" in page
    assert save("instructions_reset").status_code == 303 and read() == default


def test_trace_waiting(tmp_path, monkeypatch):
    c, s, t = browser(tmp_path, monkeypatch)
    monkeypatch.setattr(wire, "send", lambda *a: 204)
    events.deliver(s)
    html = c.get("/traces/" + t).text
    assert html.count("ChatGPT 已接收通知") == 1
    assert 'aria-current="step"' in html and "等待 Dot 领取" in html
    assert "HTTP 204" in html.split("技术详情")[-1]


def test_trace_retry():
    from dotlink.admin import stages

    logs = [
        dict(at=1, kind="webhook", state="failed", seq=3, http=503, ms=400),
        dict(at=2, kind="webhook", state="accepted", seq=3, http=200, ms=1593),
        dict(at=2, kind="queue", state="accepted", seq=3),
        dict(at=5, kind="turns", state="processing"),
        dict(at=6, kind="turns", state="completed"),
    ]
    result = stages(logs, dict(kind="对话", state="completed"), [])
    assert [x["title"] for x in result] == [
        "通知投递失败",
        "ChatGPT 已接收通知",
        "任务已领取，开始处理",
        "处理完成",
    ]
    assert result[1]["duration"] == "1.59 秒" and result[2]["duration"] == "3.00 秒"
    assert not any(x.get("current") for x in result)
