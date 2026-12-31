from . import events, probe
from .store import now
from .auth import digest
from fastapi import HTTPException

from . import todo_web

TOPIC_OPS = ("rename", "archive", "restore")
TEXT = {
    **todo_web.OPS,
    "rename": "保存会话名称。",
    "archive": "隐藏此会话，保留消息和任务。恢复后可切换。",
    "restore": "恢复到会话列表，不切换当前会话。",
    "new_session": "后续消息从空白上下文开始，原记录和任务保留。",
    "switch_session": "后续消息使用所选会话的历史，原任务继续。",
    "retry": "重新通知 Dot 处理原消息，可能执行原请求。请确认任务从未执行且仍需处理。旧事件将失效。",
    "instructions": "保存以下规则。MCP 版需让 WeDot 重新加载处理指令。分发指令和现行版需要重新复制到 Dot。",
    "instructions_reset": "恢复两段默认指令，覆盖已保存的内容。不会改变现有订阅。",
    "settings": "核对下列通信参数，保存后生效。",
    "reset": "恢复默认参数并覆盖已保存设置。",
    "ack": "标记为已知，不会关闭故障或停止检测。",
    "abandon": "将此轮次标记为失败，不会重发。可能唤醒等待该结果的任务。",
    "confirmed": "仅在手机确实收到完整回复后确认。此轮将标记为已完成，可能唤醒后续任务。",
    "probe": "将触发一次真实的 Dot 后台模拟任务，可能使用额度，不通过微信发信。",
    "unlink": "仅清理当前失效的本地订阅，不删除微信消息或绑定。",
}


def snapshot(s, op, t):
    if op in todo_web.OPS:
        return todo_web.snapshot(s, op, t)
    if op == "retry":
        row = eligible(s, t)
        if not row:
            raise HTTPException(409)
        return digest(str((t, tuple(row))))
    if t and op in (
        "instructions",
        "instructions_reset",
        "settings",
        "reset",
        "probe",
        "unlink",
    ):
        raise HTTPException(400)
    if op in ("instructions", "instructions_reset"):
        from .instructions import current

        return digest(str(current(s)))
    if op in ("settings", "reset"):
        return digest(str(s.options))
    bid = (s.get("binding") or {}).get("id", "")
    if op in ("new_session", "switch_session"):
        from .sessions import current

        if (
            not bid
            or (op == "new_session" and t)
            or (
                op == "switch_session"
                and (not t.isascii() or not t.isdecimal() or len(t) > 9)
            )
        ):
            raise HTTPException(400)
        return digest(str((bid, current(s.db, bid), op, t)))
    if op in TOPIC_OPS:
        from .sessions import metadata, current

        if not bid or not t.isascii() or not t.isdecimal() or len(t) > 9:
            raise HTTPException(400)
        n = int(t)
        if (
            n
            and not s.db.execute(
                "select 1 from topics where bid=? and n=?", (bid, n)
            ).fetchone()
        ):
            raise HTTPException(404)
        meta = metadata(s.db, bid, n)
        if (op == "archive" and (not n or current(s.db, bid) == n)) or bool(
            meta[1]
        ) != (op == "restore"):
            raise HTTPException(409)
        return digest(str((bid, n, op, meta)))
    if op == "ack":
        r = s.db.execute(
            "select opened from issues where bid=? and id=? and closed is null and seen is null",
            (bid, t),
        ).fetchone()
        if not r:
            raise HTTPException(409)
        return digest(str((bid, t, r[0])))
    if op in ("confirmed", "abandon"):
        r = s.db.execute(
            "select t.state,r.id from turns t left join replies r on r.turn=t.id where t.bid=? and t.id=? and t.state in ('held','uncertain')",
            (bid, t),
        ).fetchone()
        if not r or (op == "confirmed" and (not r[1] or r[0] != "uncertain")):
            raise HTTPException(409)
        if not s.get("dbcheck", [0, True], False)[1]:
            raise HTTPException(409)
        return digest(str((bid, t, tuple(r))))
    sub = s.get("sub") or {}
    if op in ("probe", "unlink"):
        if not sub or (op == "probe") != bool(events.current(s)):
            raise HTTPException(409)
        return digest(str(sub))
    raise HTTPException(400)


def apply(s, op, t, fields, expected):
    if op in todo_web.OPS:
        return todo_web.change(s, op, t, fields, expected)
    if op == "retry":
        with s.tx() as d:
            if snapshot(s, op, t) != expected:
                raise HTTPException(409)
            seq, sid, n = eligible(s, t)
            d.execute("insert into past_events select * from queue where seq=?", (seq,))
            d.execute("delete from queue where seq=?", (seq,))
            d.execute("update turns set state='queued',reason=null where id=?", (t,))
            events.enqueue(d, t, n, sid)
            d.execute("insert into audit values(?,?,?)", (now(), op, t))
        return
    if op in ("new_session", "switch_session"):
        from .sessions import choose

        with s.tx() as d:
            if snapshot(s, op, t) != expected:
                raise HTTPException(409)
            try:
                n = choose(d, s.get("binding")["id"], int(t) if t else None)
            except ValueError:
                raise HTTPException(409)
            d.execute("insert into audit values(?,?,?)", (now(), op, str(n)))
        return
    if op in TOPIC_OPS:
        with s.tx() as d:
            if snapshot(s, op, t) != expected:
                raise HTTPException(409)
            bid = s.get("binding")["id"]
            d.execute(
                "insert or ignore into topic_info(bid,n) values(?,?)", (bid, int(t))
            )
            if op == "rename":
                title = fields.get("title", "").strip()
                if not 1 <= len(title) <= 48 or not title.isprintable():
                    raise HTTPException(400)
                d.execute(
                    "update topic_info set title=?,rev=rev+1 where bid=? and n=?",
                    (title, bid, int(t)),
                )
            else:
                d.execute(
                    "update topic_info set archived=?,rev=rev+1 where bid=? and n=?",
                    (int(op == "archive"), bid, int(t)),
                )
            d.execute("insert into audit values(?,?,?)", (now(), op, t))
        return
    with s.lock:
        if snapshot(s, op, t) != expected:
            raise HTTPException(409)
        if op in ("instructions", "instructions_reset"):
            from .instructions import DEFAULT, parse

            s.put(
                "agent_instructions", parse(fields) if op == "instructions" else DEFAULT
            )
        elif op in ("settings", "reset"):
            from .preferences import parse

            values = parse(s, fields if op == "settings" else None)
            s.put("preferences", values, False)
            s.options = values
            s.max_active = values["max_active"]
        elif op == "ack":
            s.db.execute("update issues set seen=? where id=?", (now(), t))
        elif op in ("confirmed", "abandon"):
            from .runtime import resolve

            resolve(s, t, op)
        elif op == "probe":
            probe.create(s)
        elif op == "unlink":
            s.put("sub", None)
        else:
            raise HTTPException(400)
        s.db.execute("insert into audit values(?,?,?)", (now(), op, t[:64]))


def eligible(s, t):
    from .turns import occupancy

    b = (s.get("binding") or {}).get("id")
    sub = events.current(s)
    if (
        not b
        or not sub
        or s.get("expired") == b
        or not s.get("dbcheck", [0, True], False)[1]
        or occupancy(s.db, b) >= s.max_active
    ):
        return None
    return s.db.execute(
        """select q.seq,q.sid,q.n from turns t join queue q on q.turn=t.id
    where t.id=? and t.bid=? and t.state='held' and t.reason in ('claim_timeout','delivery_failed')
    and t.at>? and q.sid=? and q.state='closed' and t.attempt is null and t.lease is null
    and q.n>0 and q.n=(select count(*) from inbox where turn=t.id and bid=t.bid)
    and not exists(select 1 from claims where turn=t.id)
    and not exists(select 1 from waits where turn=t.id)
    and not exists(select 1 from replies where turn=t.id)
    and not exists(select 1 from progress where turn=t.id)""",
        (t, b, now() - 604800, sub["id"]),
    ).fetchone()
