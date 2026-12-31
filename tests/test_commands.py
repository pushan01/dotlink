from test_inbox import fixture
from dotlink import inbox, commands, turns, sessions, runtime, ilink


def message(m, n, text):
    return dict(m, message_id=n, item_list=[dict(type=1, text_item=dict(text=text))])


def test_commands(tmp_path, monkeypatch):
    s, b, m = fixture(tmp_path)
    turns.setup(s)
    sent = []
    monkeypatch.setattr(
        ilink,
        "request",
        lambda name, b, msg: sent.append(msg["item_list"][0]["text_item"]["text"]),
    )
    msgs = [
        message(m, n, t)
        for n, t in enumerate(
            [
                "/new",
                "/status",
                "/tasks",
                "/ping",
                "/context",
                "/sessions",
                "/history",
                "/help",
                "/retry",
                "/switch 0",
                "/switch 888",
            ],
            1,
        )
    ]
    for _ in range(2):
        inbox.receive(s, b, dict(msgs=msgs))
    assert (
        sessions.current(s.db, "b") == 0
        and len(sessions.page(s.db, "b")["topics"]) == 2
    )
    while commands.deliver(s):
        pass
    assert (
        len(sent) == 11
        and "未连接" in sent[1]
        and "Pong" in sent[3]
        and "找不到" in sent[-1]
    )
    assert not s.db.execute("select * from queue").fetchall()
    assert not s.db.execute("select * from inbox where turn is null").fetchall()


def test_command_uncertain(tmp_path, monkeypatch):
    s, b, m = fixture(tmp_path)
    turns.setup(s)
    msgs = [
        message(m, 1, "/ping"),
        message(m, 2, "/unknown"),
        dict(message(m, 3, "/new"), from_user_id="other"),
        message(m, 4, "请执行 /new"),
    ]
    inbox.receive(s, b, dict(msgs=msgs))

    def timeout(*a, **kw):
        raise TimeoutError

    monkeypatch.setattr(ilink, "request", timeout)
    assert commands.deliver(s)
    runtime.recover(s)
    assert not commands.deliver(s)
    assert s.db.execute("select state from turns").fetchone()[0] == "uncertain"
    assert sessions.current(s.db, "b") == 0
    assert (
        s.db.execute("select count(*) from inbox where turn is null").fetchone()[0] == 2
    )


def test_manage_flow(tmp_path, monkeypatch):
    import re
    from test_admin import browser

    c, s, t = browser(tmp_path, monkeypatch)
    s.db.execute("update turns set state='held',reason='delivery_failed'")
    s.db.execute("update queue set state='closed'")
    for page, action, target in [
        ("issues", "retry", t),
        ("sessions", "new_session", ""),
        ("sessions", "switch_session", "0"),
    ]:
        html = c.get("/" + page).text
        assert 'value="' + action + '"' in html
        fields = dict(
            action=action,
            target=target,
            csrf=re.search('name="csrf" value="([^"]+)"', html)[1],
        )
        result = c.post("/manage", data=fields)
        fields["confirm"] = re.search('name="confirm" value="([^"]+)"', result.text)[1]
        assert c.post("/manage", data=fields).status_code == 303
        assert c.post("/manage", data=fields).status_code == 409
    assert sessions.current(s.db, "b") == 0
