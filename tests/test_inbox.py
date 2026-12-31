import pytest
from dotlink.store import Store
from dotlink import inbox


def fixture(tmp_path):
    s = Store(tmp_path)
    inbox.setup(s)
    b = dict(id="b", owner="me", bot="bot")
    s.put("binding", b)
    m = dict(
        message_id=1,
        from_user_id="me",
        to_user_id="bot",
        message_type=1,
        context_token="ctx",
        item_list=[{"type": 1, "text_item": {"text": "hello"}}],
    )
    return s, b, m


def test_receive(tmp_path):
    s, b, m = fixture(tmp_path)
    inbox.receive(
        s,
        b,
        dict(
            msgs=[
                m,
                m,
                dict(m, from_user_id="x", message_id=2),
                dict(m, group_id="g", message_id=3),
            ],
            get_updates_buf="one",
        ),
    )
    with pytest.raises(AttributeError):
        inbox.receive(
            s,
            b,
            dict(
                msgs=[
                    dict(m, message_id=4),
                    {},
                    dict(m, message_id=5, item_list=[{}], context_token=2),
                    dict(m, message_id=6, context_token={1}),
                ],
                get_updates_buf="two",
            ),
        )
    assert s.get("cursor:b", None, False) == "one"
    assert s.db.execute("select count(*) from inbox").fetchone()[0] == 1


def test_send(tmp_path, monkeypatch):
    from dotlink import sender

    s, b, m = fixture(tmp_path)
    sender.setup(s)
    inbox.receive(s, b, {"msgs": [m]})
    row = s.db.execute("select * from inbox").fetchone()
    calls = []

    def send(route, b, msg):
        calls.append(msg)
        if len(calls) > 1:
            raise TimeoutError()

    monkeypatch.setattr(sender.ilink, "request", send)
    for _ in range(2):
        assert sender.send(s, "t", "r", "a" * 4001, b, row)["status"] == "uncertain"
    assert len(calls) == 2 and calls[0]["to_user_id"] == "me"
