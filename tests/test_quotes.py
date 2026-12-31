from test_turns import queued
from test_concurrency import claim
from dotlink import inbox, sessions, turns


def test_quote(tmp_path, monkeypatch):
    s, g, t, e = queued(tmp_path, monkeypatch)
    b = s.get("binding")
    for i in (3, 4):
        if i == 4:
            sessions.choose(s.db, "b")
        m = dict(
            message_type=1,
            message_id=i,
            context_token="a",
            from_user_id="me",
            to_user_id="bot",
            item_list=[
                dict(
                    type=1,
                    text_item=dict(text="/new"),
                    ref_msg=dict(
                        svr_id="1", message_item=dict(text_item=dict(text="ref"))
                    ),
                )
            ],
        )
        inbox.receive(s, b, dict(msgs=[m]))
        s.db.execute("update inbox set at=10 where turn is null")
        x = claim(s, g, turns.batch(s))["messages"][0]["quoted_reference"]
        assert x["text"] == "ref" and bool(x["message_id"]) == (i == 3)
