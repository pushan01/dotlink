from . import events
from .store import uid, now


def create(s):
    with s.tx() as d:
        sub = events.current(s)
        if not sub:
            raise ValueError("no active subscription")
        turn = "test_" + uid()
        events.enqueue(d, turn, 1, sub["id"])
        s.put(turn, dict(status="waiting", at=now(), sid=sub["id"]))
        return turn


def handle(s, name, a, g):
    t = a["turn_id"]
    with s.tx() as d:
        v = s.get(t)
        sub = events.current(s)
        if (
            not v
            or not sub
            or v["sid"] != sub["id"]
            or not events.can_process(s, g, sub)
        ):
            raise PermissionError()
        if name == "wechat_turn_start":
            if not d.execute(
                "select 1 from queue where id=? and turn=?", (a["request_id"], t)
            ).fetchone():
                raise ValueError()
            if v["status"] == "completed":
                return {"status": "completed"}
            v.setdefault("claimed_at", now())
            v.setdefault("attempt_id", uid())
            v.update(
                status="processing",
                messages=[dict(text="DotLink 模拟测试，请回复 OK")],
                history=[],
                turn_id=t,
            )
            d.execute("update queue set state='claimed' where turn=?", (t,))
        elif name == "wechat_reply" and v.get("attempt_id") == a["attempt_id"]:
            v.update(status="completed", simulated=True, finished_at=now())
            d.execute("update queue set state='closed' where turn=?", (t,))
        else:
            raise ValueError()
        s.put(t, v)
        return v
