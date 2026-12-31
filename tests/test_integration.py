from test_auth import grant
from dotlink import auth, events, wire, turns, ilink, inbox
from dotlink.main import service
from dotlink.store import Store
from fastapi.testclient import TestClient
import base64
import json


def test_dialog(tmp_path, monkeypatch):
    s = Store(tmp_path)
    s.put("admin", auth.digest("owner"))
    turns.setup(s)
    c = TestClient(
        service(s, "https://dot.example"),
        base_url="https://dot.example",
        follow_redirects=False,
    )
    token, _ = grant(c)

    def rpc(method, **p):
        r = c.post(
            "/mcp",
            headers={"authorization": "Bearer " + token["access_token"]},
            json=dict(jsonrpc="2.0", id=1, method=method, params=p),
        )
        return r.json()["result"]

    def call(name, **a):
        return rpc("tools/call", name=name, arguments=a)["structuredContent"]

    assert len(rpc("tools/list")["tools"]) == 20
    received = []

    def callback(sub, body, mid):
        received.append(body)
        return json.dumps(body)

    monkeypatch.setattr(wire, "send", callback)
    rpc(
        "events/subscribe",
        name=events.NAME,
        arguments={},
        delivery=dict(
            mode="webhook",
            url="https://api.openai.com/example",
            secret="whsec_" + base64.b64encode(b"x" * 32).decode(),
        ),
    )
    b = {"id": "owner", "owner": "user", "bot": "bot"}
    s.put("binding", b)
    assert call("wechat_session_list")["current"]["session_id"] == 0
    assert call("wechat_session_list")["total"] == 1
    sent = []
    monkeypatch.setattr(ilink, "request", lambda *a, **kw: sent.append(kw["msg"]))
    for i, question in enumerate(["3827", "乘三", "减百"], 1):
        inbox.receive(
            s,
            b,
            {
                "msgs": [
                    dict(
                        message_id=i,
                        from_user_id="user",
                        to_user_id="bot",
                        message_type=1,
                        context_token="c",
                        item_list=[dict(type=1, text_item=dict(text=question))],
                    )
                ]
            },
        )
        s.db.execute("update inbox set at=at-3 where turn is null")
        turn = turns.batch(s)
        events.deliver(s)
        event = received[-1]
        assert event["data"]["turn_id"] == turn and question not in json.dumps(
            event, ensure_ascii=False
        )
        v = call("wechat_turn_start", turn_id=turn, request_id=event["eventId"])
        assert len(v["history"]) == 2 * (i - 1)
        assert v["messages"][0]["text"] == question
        call(
            "wechat_reply",
            turn_id=turn,
            attempt_id=v["attempt_id"],
            request_id=turn,
            text=["3827", "11481", "11381"][i - 1],
        )
    assert len(sent) == 3 and sent[-1]["item_list"][0]["text_item"]["text"] == "11381"
