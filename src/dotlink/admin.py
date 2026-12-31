from datetime import datetime
from pathlib import Path
from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from jinja2 import Environment, FileSystemLoader
from . import home, auth, runtime
from .store import now, uid

ROOT = Path(__file__).parent / "views"
env = Environment(loader=FileSystemLoader(ROOT), autoescape=True)
env.filters["dt"] = lambda t: (
    datetime.fromtimestamp(t).strftime("%m-%d %H:%M:%S") if t else "—"
)
env.filters["tm"] = lambda t: (
    datetime.fromtimestamp(t).strftime("%H:%M:%S") if t else "—"
)
PAGES = {
    "": "运行概览",
    "wechat": "微信登录",
    "todos": "待办事项",
    "messages": "消息记录",
    "sessions": "会话管理",
    "traces": "链路追踪",
    "turns": "任务与依赖",
    "subscriptions": "事件订阅",
    "diagnostics": "链路诊断",
    "issues": "异常中心",
    "metrics": "运行统计",
    "instructions": "指令管理",
    "settings": "系统设置",
}


def data(s, page, p, key, bid):
    if page == "wechat":
        return dict(expired=bool(bid and s.get("expired") == bid))
    if page == "diagnostics":
        from .diagnostics import report

        return dict(diag=report(s))
    if page == "sessions":
        from .sessions import page as topics

        return topics(s.db, bid, p.get("q", "").strip()[:64], p.get("archived") == "1")
    if page == "todos":
        from .todo_web import page as todos

        return todos(s, p)
    if page == "instructions":
        from .instructions import page as instruction_page

        return instruction_page(s)
    if page == "settings":
        return settings(s, p, key, bid)
    if page == "metrics":
        return metrics(s, p, key, bid)
    if page == "issues":
        return issues(s, p, key, bid)
    if page == "subscriptions":
        return subscriptions(s, p, key, bid)
    if page == "turns":
        return turns(s, p, key, bid)
    if page == "traces":
        return traces(s, p, key, bid)
    if page == "messages":
        return messages(s, p, key, bid)
    if page == "":
        return overview(s, p, key, bid)
    return {}


def routes():
    router = APIRouter()
    from . import actions
    from fastapi import HTTPException

    confirmations = {}

    @router.post("/manage")
    async def manage(request: Request):
        sid = home.update_sessions(request)
        if not sid or request.headers.get("origin") != request.app.state.public:
            raise HTTPException(403)
        f = auth.form(await request.body())
        if f.get("csrf") != auth.digest("csrf" + sid):
            raise HTTPException(403)
        op = f.get("action", "")
        t = f.get("target", "")
        if op not in actions.TEXT or len(t) > 80:
            raise HTTPException(400)
        s = request.app.state.store
        if "confirm" in f:
            entry = confirmations.pop(f["confirm"], None)
            if not entry or entry[:3] != (sid, op, t) or entry[3] < now():
                raise HTTPException(409)
            actions.apply(s, op, t, entry[4], entry[5])
            return RedirectResponse("/" + entry[6] + "?saved=1", 303)
        if op == "settings":
            from .preferences import parse

            parse(s, f)
        if op == "instructions":
            from .instructions import parse

            f = {"csrf": f["csrf"], **parse(f)}
        page = {
            "instructions": "instructions",
            "instructions_reset": "instructions",
            **{k: "sessions" for k in actions.TOPIC_OPS},
            "new_session": "sessions",
            "switch_session": "sessions",
            "probe": "subscriptions",
            "unlink": "subscriptions",
            "settings": "settings",
            "reset": "settings",
        }.get(op, "issues")
        with s.lock:
            stamp = actions.snapshot(s, op, t)
            if op.startswith("todo_"):
                from .todo_web import change

                page = "todos"
                f["preview_title"] = change(s, op, t, f, stamp, True)
        nonce = uid()
        if len(confirmations) >= 64:
            confirmations.pop(next(iter(confirmations)))
        confirmations[nonce] = (sid, op, t, now() + 120, f, stamp, page)
        return HTMLResponse(
            env.get_template("confirm.html").render(
                op=op,
                t=t,
                notice=actions.TEXT[op],
                csrf=f["csrf"],
                nonce=nonce,
                fields=f,
                page=page,
                css=(ROOT / "style.css").read_text(),
            ),
            headers=home.HEADERS,
        )

    def show(request: Request, key: str = ""):
        sid = home.update_sessions(request)
        if not sid:
            return RedirectResponse("/login", 303)
        page = request.url.path.strip("/").split("/")[0]
        s = request.app.state.store
        nonce = uid()
        with s.lock:
            bid = (s.get("binding") or {}).get("id", "")
            values = data(s, page, request.query_params, key, bid)
            values["urgent"] = s.db.execute(
                "select code from issues where bid=? and level='严重' and closed is null and seen is null order by opened desc limit 3",
                (bid,),
            ).fetchall()
            v = runtime.status(s)
        headers = dict(home.HEADERS)
        if page == "wechat":
            headers["Content-Security-Policy"] += "; img-src data:"
        headers["Content-Security-Policy"] += (
            f"; script-src 'nonce-{nonce}'; connect-src 'self'; object-src 'none'"
        )
        headers["Referrer-Policy"] = "strict-origin"
        return HTMLResponse(
            env.get_template("base.html").render(
                page=page,
                pages=PAGES,
                nonce=nonce,
                csrf=auth.digest("csrf" + sid),
                saved=request.query_params.get("saved") == "1",
                css=(ROOT / "style.css").read_text(),
                js=(ROOT / "page.js").read_text(),
                v=v,
                ts=now(),
                url=request.app.state.public,
                **values,
            ),
            headers=headers,
        )

    for page in PAGES:
        router.add_api_route("/" + page, show, methods=["GET"])
    router.add_api_route("/traces/{key}", show, methods=["GET"])
    return router


LABELS = {
    "local_pending": "指令待回复",
    "local_sending": "指令发送中",
    "queued": "排队中",
    "accepted": "已接收",
    "sending": "发送中",
    "waiting": "等待依赖",
    "closed": "已关闭",
    "processing": "处理中",
    "replying": "回复中",
    "completed": "已完成",
    "failed": "失败",
    "held": "已隔离",
    "uncertain": "结果待核对",
    "accepted_by_ilink": "微信接口已接受",
    "abandoned": "已放弃",
    "claimed": "已领取",
    "rejected": "已拒绝",
    "pending": "待处理",
}
env.filters["label"] = lambda state: LABELS.get(state, state or "—")


def overview(s, p, key, bid):
    d = s.db
    start = (
        datetime.now().replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    )

    def count(table):
        return d.execute(
            f"select count(*) from {table} where bid=? and at>=?", (bid, start)
        ).fetchone()[0]

    return dict(
        report=runtime.report(s),
        dbcheck=s.get("dbcheck", None, False),
        today=count("inbox"),
        done=d.execute(
            "select count(*) from turns where bid=? and at>=? and state='completed'",
            (bid, start),
        ).fetchone()[0],
        issues=d.execute(
            "select * from issues where bid=? and closed is null order by opened desc limit 5",
            (bid,),
        ).fetchall(),
        recent=d.execute(
            "select * from turns where bid=? order by rowid desc limit 10", (bid,)
        ).fetchall(),
    )


def listing(d, sql, params, p, kinds):
    from urllib.parse import urlencode

    q = p.get("q", "")[:100]
    kind = p.get("kind", "")
    state = p.get("state", "")[:32]
    page = min(10000, max(1, int(p.get("p", "1"))))
    days = int(p.get("days", "0"))
    if days not in (0, 1, 7, 30):
        raise ValueError()
    start = now() - days * 86400 if days else 0
    rows = d.execute(
        f"""select * from ({sql}) where at>=? and (?='' or kind=?) and (?='' or state=?)
        and (instr(lower(ref),lower(?)) or instr(lower(coalesce(body,'')),lower(?))) order by at desc,ref desc limit 31 offset ?""",
        (*params, start, kind, kind, state, state, q, q, (page - 1) * 30),
    ).fetchall()

    def link(n):
        return "?" + urlencode(dict(p, q=q) | {"p": n})

    return dict(
        rows=rows[:30],
        kinds=kinds,
        q=q,
        kind=kind,
        state=state,
        days=days,
        number=page,
        prev=link(page - 1) if page > 1 else "",
        nextpage=link(page + 1) if len(rows) > 30 else "",
        chat=p.get("view") == "chat",
        states=LABELS,
    )


def messages(s, p, key, bid):
    result = message_list(s, p, key, bid)
    result["rows"] = [dict(x) for x in result["rows"]]
    from .outbound import content

    for row in result["rows"]:
        if row["kind"] == "主动发送":
            row["body"] = content(s, row["ref"])
    return result


def message_list(s, p, key, bid):
    sql = """select i.at,coalesce(i.turn,'') ref,'收到' kind,i.body,coalesce(t.state,'pending') state
        from inbox i left join turns t on t.id=i.turn where i.bid=?
        union all select p.at,p.turn,'进展',p.body,p.state from progress p join turns t on t.id=p.turn where t.bid=?
        union all select r.at,r.turn,'回复',r.body,r.state from replies r join turns t on t.id=r.turn where t.bid=?
        union all select o.at,coalesce(a.turn,o.cid),case when a.turn is null then '主动发送' else '回复' end,
        '〔'||a.kind||'〕',o.state from outbound o left join attachment_replies a on a.cid=o.cid where o.bid=?"""
    if "session" in p:
        n = p["session"]
        if not n.isascii() or not n.isdecimal() or len(n) > 9:
            raise ValueError()
        sql = f"select * from ({sql}) m where ref!='' and coalesce((select n from scopes where scopes.ref=m.ref),0)=?"
        return listing(
            s.db, sql, (bid,) * 4 + (int(n),), p, ["收到", "进展", "回复"]
        ) | dict(topic=int(n))
    return listing(s.db, sql, (bid,) * 4, p, ["收到", "进展", "回复", "主动发送"])


def traces(s, p, key, bid):
    from .events import current

    sid = (current(s) or {}).get("id", "")
    sql = """select t.at,t.id ref,'对话' kind,null body,t.state,
      (select sum(tries) from (select * from queue union all select * from past_events) where turn=t.id) tries,
      (select count(*) from progress where turn=t.id) bubbles,t.reason
      from turns t where bid=?
      union all select at,cid,'主动发送',null,state,null,null,null from outbound where bid=? and cid not in (select cid from attachment_replies)
      union all select at,turn,'模拟',null,state,tries,null,null from queue where sid=? and turn glob 'test_*'"""
    params = (bid, bid, sid)
    if key:
        item = s.db.execute(
            f"select * from ({sql}) m where ref=?", (*params, key)
        ).fetchone()
        if not item:
            from fastapi import HTTPException

            raise HTTPException(404)
        return detail(s, item)
    return listing(s.db, sql, params, p, ["对话", "主动发送", "模拟"])


def detail(s, item):
    d = s.db
    t = item["ref"]
    kinds = dict(
        turns="轮次",
        queue="事件",
        parts="回复分段",
        replies="最终回复",
        progress="进展气泡",
        outbound="主动发送",
        attachment="附件回复",
        webhook="Webhook",
        claim_denied="领取被拒",
    )
    logs = [
        dict(r)
        for r in d.execute("select * from timeline where ref=? order by at,id", (t,))
    ]
    if item["kind"] == "对话":
        for row in d.execute(
            """select l.at,l.state,a.kind from attachment_replies a
            join timeline l on l.ref=a.cid where a.turn=? and l.kind='outbound' order by l.at,l.id""",
            (t,),
        ):
            logs.append(
                dict(
                    at=row["at"],
                    kind="attachment",
                    state=row["state"],
                    body=row["kind"],
                )
            )
        logs.sort(key=lambda x: x["at"])
    if item["kind"] == "主动发送":
        from .outbound import content

        body = content(s, t)
        if logs and body:
            logs[0]["body"] = body
        elif body:
            logs.append(
                dict(kind="outbound", state=item["state"], at=item["at"], body=body)
            )
    rows = [
        dict(r)
        for r in d.execute(
            "select * from (select * from past_events union all select * from queue) where turn=? order by seq",
            (t,),
        )
    ]
    for row in rows:
        row.pop("sid", None)
    incoming = d.execute(
        "select i.at,i.body,q.body refbody from inbox i left join quotes q on q.mid=i.id where i.turn=? order by i.at,i.rowid",
        (t,),
    ).fetchall()
    received = incoming[0]["at"] if incoming else None
    first = received or item["at"]
    logs[:0] = [
        dict(
            at=r["at"],
            kind="微信收信",
            state="已收到",
            body=r["body"],
            quote=r["refbody"],
        )
        for r in incoming
    ]
    if not any(e["kind"] == "queue" for e in logs):
        for q in rows:
            logs.append(dict(at=q["at"], kind="创建事件", state="queued", seq=q["seq"]))
            if q["accepted"]:
                logs.append(
                    dict(
                        at=q["accepted"], kind="Webhook", state="accepted", seq=q["seq"]
                    )
                )
    if item["kind"] == "模拟":
        probe = s.get(t, {})
        for k, title in [("claimed_at", "模拟领取"), ("finished_at", "模拟完成")]:
            if probe.get(k):
                logs.append(dict(at=probe[k], kind=title, state="simulated"))
    sent = d.execute(
        "select st.at from replies r join sent_times st on st.reply=r.id where r.turn=?",
        (t,),
    ).fetchone()
    if sent and not any(x["kind"] == "replies" for x in logs):
        logs.append(dict(at=sent[0], kind="最终回复", state="accepted_by_ilink"))
    logs.sort(key=lambda x: x["at"])

    def elapsed(a, b):
        return round((b - a) * 1000) if a and b and b >= a else None

    def find(kind, state, after=0):
        return next(
            (
                e["at"]
                for e in logs
                if e["kind"] == kind and e["state"] == state and e["at"] >= after
            ),
            None,
        )

    def last(kind, state):
        return next(
            (
                e["at"]
                for e in reversed(logs)
                if e["kind"] == kind and e["state"] == state
            ),
            None,
        )

    ack = last("outbound", "accepted_by_ilink") or (sent[0] if sent else None)
    bubble = find("progress", "accepted_by_ilink")
    waits = [
        elapsed(e["at"], find("turns", "queued", e["at"]))
        for e in logs
        if e["kind"] == "turns" and e["state"] == "waiting"
    ]
    claimed = last("turns", "processing")
    durations = {
        "消息聚合": elapsed(received, find("turns", "queued")),
        "最近投递": next(
            (e["ms"] for e in reversed(logs) if e["kind"] == "webhook"), None
        ),
        "最近等待领取": elapsed(last("queue", "accepted"), claimed),
        "最近执行": elapsed(claimed, last("turns", "replying")),
        "依赖等待": sum(waits) if waits and None not in waits else None,
        "最终发送": elapsed(
            last("replies", "replying") or last("outbound", "sending"), ack
        ),
        "首个气泡": elapsed(first, bubble or ack)
        if bubble or not item["bubbles"]
        else None,
        "总耗时": elapsed(first, ack),
    }
    # Attach text once, after timing calculations. Older traces can lack send events.
    if item["kind"] == "对话":
        for kind, initial in (("progress", "sending"), ("replies", "replying")):
            messages = d.execute(
                f"select at,body from {kind} where turn=? order by rowid", (t,)
            ).fetchall()
            starts = sorted(
                (e for e in logs if e["kind"] == kind and e["state"] == initial),
                key=lambda e: e["id"],
            )
            # Inserts and their SQLite triggers share the same transaction and order.
            if len(starts) == len(messages):
                for e, msg in zip(starts, messages, strict=True):
                    e["body"] = msg["body"]
            else:
                for msg in messages:
                    logs.append(
                        dict(
                            at=msg["at"], kind=kind, state="记录正文", body=msg["body"]
                        )
                    )
        logs.sort(key=lambda e: e["at"])
    return dict(
        item=item,
        stages=stages(logs, item, rows),
        logs=logs,
        kinds=kinds,
        events=rows,
        durations=durations,
    )


def turns(s, p, key, bid):
    import json

    data = listing(
        s.db,
        "select at,id ref,'轮次' kind,null body,state,lease,reason from turns where bid=?",
        (bid,),
        p,
        ["轮次"],
    )
    ids = {x["ref"] for x in data["rows"]}
    deps = {i: set() for i in ids}
    reverse = {i: set() for i in ids}
    for t, targets in s.db.execute(
        "select w.turn,w.targets from waits w join turns t on t.id=w.turn where t.bid=?",
        (bid,),
    ):
        for other in json.loads(targets):
            if t in ids:
                deps[t].add(other)
            if other in ids:
                reverse[other].add(t)
    data.update(
        deps=deps,
        reverse=reverse,
        updates={
            i: s.db.execute(
                "select at,state,body from progress where turn=? order by rowid", (i,)
            ).fetchall()
            for i in ids
        },
    )
    return data


def subscriptions(s, p, key, bid):
    from .events import current

    sub = s.get("sub")
    if not sub:
        return {"sub": None}
    sid = sub["id"]
    return dict(
        sub=dict(
            verified=sub["verified"],
            until=sub["until"],
            grant=s.get("grant:" + sub["gid"], 0),
            active=bool(current(s)),
        ),
        attempts=s.db.execute(
            """select l.*,q.tries from timeline l join
            (select * from queue union all select * from past_events) q on q.seq=l.seq
            where q.sid=? and l.kind='webhook' order by l.id desc limit 30""",
            (sid,),
        ).fetchall(),
        claimed=s.db.execute(
            "select max(c.started) from claims c join queue q on q.turn=c.turn where q.sid=?",
            (sid,),
        ).fetchone()[0],
    )


def issues(s, p, key, bid):
    from .actions import eligible

    d = s.db
    return dict(
        notices=d.execute(
            "select n.phase,n.at,n.result,i.code from notices n join issues i on i.id=n.issue where i.bid=? order by n.at desc limit 8",
            (bid,),
        ).fetchall(),
        alerts=d.execute(
            "select * from issues where bid=? order by closed is null desc,last desc limit 60",
            (bid,),
        ).fetchall(),
        retryable={
            x[0]
            for x in d.execute(
                "select id from turns where bid=? and state='held' order by at desc limit 60",
                (bid,),
            )
            if eligible(s, x[0])
        },
        stalled=d.execute(
            """select t.id,t.state,t.reason,t.at,r.id reply from turns t left join replies r on t.id=r.turn
        where t.bid=? and t.state in ('uncertain','held') order by t.at desc limit 60""",
            (bid,),
        ).fetchall(),
        audit=d.execute("select * from audit order by rowid desc limit 30").fetchall(),
    )


def metrics(s, p, key, bid):

    end = now() // 60
    d = s.db
    hourly = {}
    if d.execute("select 1 from sqlite_master where name='samples'").fetchone():
        hourly = {
            r[0]: r
            for r in d.execute(
                """select (minute-?)/60,count(*),sum(connected and subscribed),max(pending),max(blocked)
                from samples where minute>=? and minute<? group by 1""",
                (end - 1440, end - 1440, end),
            )
        }
    bars = [
        (
            datetime.fromtimestamp((end - 1440 + i * 60) * 60).strftime("%H:%M"),
            *hourly.get(i, (i, 0, 0, 0, 0))[1:],
        )
        for i in range(24)
    ]
    from .latency import report as timings

    return dict(
        report=runtime.report(s),
        bars=bars,
        **timings(d, bid, p.get("period", "1")),
    )


def settings(s, p, key, bid):
    from .preferences import SPEC

    return dict(spec=SPEC, options=s.options)


def stages(logs, item, events):
    titles = {
        "claim_denied.event": "领取被拒 · 事件编号不匹配",
        "claim_denied.owner": "领取被拒 · 授权归属不匹配或已失效",
        "claim_denied.turn": "领取被拒 · 轮次与当前绑定或订阅不匹配",
        "claim_denied.scope": "领取被拒 · 缺少读取权限",
        "claim_denied.inactive": "领取被拒 · 绑定或订阅失效",
        "claim_denied.other": "领取被拒 · 其他校验失败",
        "微信收信": "收到微信消息",
        "turns.local_pending": "已识别本地指令",
        "turns.local_sending": "准备回复指令",
        "turns.queued": "消息聚合完成",
        "queue.queued": "准备通知 Dot",
        "创建事件": "准备通知 Dot",
        "webhook.accepted": "ChatGPT 已接收通知",
        "Webhook": "ChatGPT 已接收通知",
        "queue.accepted": "ChatGPT 已接收通知",
        "webhook.failed": "通知投递失败",
        "turns.processing": "任务已领取，开始处理",
        "turns.waiting": "等待前序任务",
        "turns.replying": "准备最终回复",
        "turns.completed": "处理完成",
        "turns.held": "任务已隔离",
        "turns.uncertain": "回复结果待核实",
        "turns.failed": "任务失败",
        "progress.sending": "发送进展气泡",
        "progress.accepted_by_ilink": "微信接口已接受进展",
        "replies.replying": "发送最终回复",
        "replies.accepted_by_ilink": "微信接口已接受最终回复",
        "attachment.sending": "发送附件回复",
        "attachment.accepted_by_ilink": "微信接口已接受附件回复",
        "attachment.reply_expired": "轮次失效，已停止发送附件",
        "attachment.uncertain": "附件回复结果待核实",
        "outbound.sending": "主动发送消息",
        "outbound.accepted_by_ilink": "微信接口已接受消息",
        "progress.记录正文": "进展正文",
        "replies.记录正文": "最终回复正文",
    }
    receipts = {
        e["seq"] for e in logs if e["kind"] == "webhook" and e["state"] == "accepted"
    }
    result = []
    start = {}
    for e in logs:
        k, state = e["kind"], e["state"]
        key = k + "." + state
        if (
            k == "parts"
            and state in ("pending", "accepted_by_ilink")
            and any(x["kind"] == "replies" for x in logs)
        ):
            continue
        if (
            key == "queue.closed"
            and item["kind"] == "对话"
            and any(x["kind"] == "turns" for x in logs)
        ):
            continue
        if key == "turns.replying" and any(
            x["kind"] == "replies" and x["state"] == "replying" for x in logs
        ):
            if "processing" in start:
                start["work"] = start.pop("processing")
            continue
        if key == "queue.accepted" and e.get("seq") in receipts:
            continue
        if (
            key == "queue.claimed"
            and item["kind"] == "对话"
            and any(
                r["kind"] == "turns"
                and r["state"] == "processing"
                and abs(r["at"] - e["at"]) < 0.1
                for r in logs
            )
        ):
            continue
        title = titles.get(key, titles.get(k))
        if key == "turns.queued" and "waiting" in start:
            title = "依赖等待结束，重新排队"
        node = dict(e, title=title)
        timing = {
            "turns.local_pending": "已识别本地指令",
            "turns.local_sending": "准备回复指令",
            "turns.queued": "waiting" if "waiting" in start else "received",
            "turns.processing": "accepted",
            "turns.replying": "processing",
            "progress.accepted_by_ilink": "progress",
            "replies.accepted_by_ilink": "replies",
            "outbound.accepted_by_ilink": "outbound",
        }.get(key)
        if key == "replies.replying":
            timing = "work"
        node["caption"] = {
            "accepted": "等待领取 ",
            "processing": "处理 ",
            "work": "处理 ",
            "waiting": "依赖等待 ",
            "received": "聚合 ",
        }.get(timing, "")
        if timing in start:
            node["ms"] = round((e["at"] - start.pop(timing)) * 1000)
        if k == "微信收信":
            start.setdefault("received", e["at"])
        if key in ("queue.queued", "turns.queued"):
            start["queued"] = e["at"]
            start.pop("accepted", None)
        if key in ("webhook.accepted", "queue.accepted") or k == "Webhook":
            start["accepted"] = e["at"]
        if key in ("turns.processing", "turns.waiting"):
            start[state] = e["at"]
        if key in ("progress.sending", "replies.replying", "outbound.sending"):
            if k != "progress":
                start[state] = e["at"]
            start[k] = e["at"]
        result.append(node)
    state = item["state"]
    q = events[-1] if events else {}
    current = {
        "waiting": "等待前序任务",
        "processing": "正在处理",
        "replying": "正在发送最终回复",
        "sending": "正在发送消息",
    }.get(state)
    if state in ("queued", "accepted"):
        current = "等待 Dot 领取" if q.get("state") == "accepted" else "等待通知投递"
    if current:
        since = q.get("accepted") if current == "等待 Dot 领取" else start.get(state)
        result.append(
            dict(
                title=current,
                current=True,
                at=None,
                ms=max(0, now() - since) * 1000 if since else None,
            )
        )
    for node in result:
        if node.get("ms") is not None:
            ms = node["ms"]
            node["duration"] = f"{ms:.0f} ms" if ms < 1000 else f"{ms / 1000:.2f} 秒"
    return result
