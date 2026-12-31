"""Personal todos. Persist instants in UTC, calendar views in Shanghai."""

from datetime import datetime
from zoneinfo import ZoneInfo
import hashlib
import json
from . import schedule
from .store import now

TZ = ZoneInfo("Asia/Shanghai")
FIELDS = ("title", "notes", "tags", "priority", "due_at", "remind_at")
FILTERS = ("open", "today", "tomorrow", "week", "overdue", "done", "archived", "all")


def owner(b):
    if not b or not b.get("owner"):
        raise PermissionError()
    return hashlib.sha256(b["owner"].encode()).hexdigest()


def setup(d):
    d.execute(
        """create table if not exists todos(id integer primary key autoincrement,person text,title text,notes text,tags text,priority text,due_at integer,remind_at integer,state text,rev integer,created integer,updated integer,done_at integer)"""
    )
    schedule.setup(d)
    d.execute("create index if not exists todo_owner on todos(person,state,due_at)")
    d.execute(
        """create table if not exists todo_ops(person text,req text,fp text,result text,at integer,primary key(person,req))"""
    )
    d.execute(
        """create table if not exists reminders(key text primary key,person text,tid integer,scheduled integer,state text,tries integer default 0,next integer default 0,detail text,cid text,updated integer)"""
    )
    d.execute(
        "create index if not exists reminder_history on reminders(person,updated)"
    )
    d.execute("create index if not exists reminder_task on reminders(tid,state)")
    d.execute(
        "create index if not exists reminder_due on reminders(person,state,scheduled)"
    )
    d.execute(
        "create table if not exists digests(person text primary key,clock text,rev integer)"
    )


def local(ts):
    return datetime.fromtimestamp(ts, TZ)


def iso(ts):
    return local(ts).isoformat() if ts is not None else None


def parse(value):
    if value in ("", "clear", None):
        return None
    try:
        dt = datetime.fromisoformat(value)
        if not dt.tzinfo or not 2000 <= dt.year <= 2100:
            raise ValueError()
        return int(dt.timestamp())
    except (ValueError, OverflowError, TypeError) as e:
        raise ValueError("时间需含时区") from e


def get(d, p, i):
    r = d.execute(
        "select * from todos where person=? and id=? and state!='deleted'", (p, i)
    ).fetchone()
    if not r:
        raise ValueError("待办不存在")
    return dict(r)


def view(r):
    return dict(
        id=r["id"],
        revision=r["rev"],
        state=r["state"],
        title=r["title"],
        notes=r["notes"],
        tags=r["tags"],
        priority=r["priority"],
        due_at=iso(r["due_at"]),
        remind_at=iso(r["remind_at"]),
        lead_minutes=r["lead_minutes"],
        snooze_at=iso(r["snooze_at"]),
        repeat=r["repeat"],
        completed_at=iso(r["done_at"]),
    )


def search(d, p, mode="open", query="", limit=30, offset=0):
    if (
        mode not in FILTERS
        or not 1 <= limit <= 100
        or not 0 <= offset <= 100000
        or len(query) > 100
    ):
        raise ValueError("筛选无效")
    today = local(now()).replace(hour=0, minute=0, second=0, microsecond=0)
    day = int(today.timestamp())
    base = "person=? and state!='deleted'"
    args = [p]
    if mode != "all":
        base += " and state=?"
        args.append(mode if mode in ("done", "archived") else "open")
    if mode == "overdue":
        base += " and due_at<?"
        args.append(now())
    if mode in ("today", "tomorrow", "week"):
        start = (
            day + 86400 * {"today": 0, "tomorrow": 1, "week": -today.weekday()}[mode]
        )
        base += " and coalesce(due_at,remind_at)>=? and coalesce(due_at,remind_at)<?"
        args.extend([start, start + (7 if mode == "week" else 1) * 86400])
    if query:
        base += " and instr(lower(title||' '||notes||' '||tags),lower(?))"
        args.append(query)
    total = d.execute("select count(*) from todos where " + base, args).fetchone()[0]
    rows = d.execute(
        "select * from todos where "
        + base
        + " order by coalesce(due_at,remind_at,9999999999),case priority when 'high' then 0 when 'normal' then 1 else 2 end,id desc limit ? offset ?",
        (*args, limit, offset),
    )
    return dict(total=total, items=[view(r) for r in rows], now=iso(now()))


def mutate(d, p, op, a, req, *, clock=None):
    if not req or len(req) > 256:
        raise ValueError("请求编号无效")
    fp = hashlib.sha256(json.dumps([op, a], sort_keys=True).encode()).hexdigest()
    prior = d.execute(
        "select fp,result from todo_ops where person=? and req=?", (p, req)
    ).fetchone()
    if prior:
        if prior[0] != fp:
            raise ValueError("请求编号冲突")
        return dict(json.loads(prior[1]), duplicate=True)
    ts = now() if clock is None else clock
    if op == "add":
        r = dict(
            title="",
            notes="",
            tags="",
            priority="normal",
            due_at=None,
            remind_at=None,
            state="open",
            done_at=None,
            rev=0,
        )
    else:
        r = get(d, p, a["id"])
        if d.execute(
            "select 1 from reminders where tid=? and state=?", (r["id"], "sending")
        ).fetchone():
            raise ValueError("提醒正在发送，请稍后再操作")
        if a["revision"] != r["rev"]:
            raise ValueError("待办已变化，请重新查询")
    old = r["remind_at"]
    if op in ("add", "update"):
        for k in FIELDS:
            if k in a:
                v = a[k]
                if k in ("due_at", "remind_at"):
                    v = parse(v)
                else:
                    if len(v) > dict(title=160, notes=2000, tags=120, priority=10)[
                        k
                    ] or any(not c.isprintable() and c != "\n" for c in v):
                        raise ValueError("内容过长或格式无效")
                    v = v.strip()
                r[k] = v
        if (
            not r["title"]
            or "\n" in r["title"]
            or r["priority"] not in ("high", "normal", "low")
        ):
            raise ValueError("标题或优先级无效")
    elif op == "snooze":
        pass
    elif op in ("complete", "roll") and r["repeat"] != "none":
        schedule.advance(
            r,
            ts
            if op == "complete"
            else int(
                local(ts).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
            )
            - 1,
        )
    elif op in ("complete", "archive", "reopen", "delete"):
        r["state"] = dict(
            complete="done", archive="archived", reopen="open", delete="deleted"
        )[op]
        r["done_at"] = ts if op == "complete" else None
        r["remind_at"] = None
        r["repeat"] = "none"
    else:
        raise ValueError("操作无效")
    if (
        r["remind_at"] != old
        and r["remind_at"] is not None
        and (r["remind_at"] <= ts and op != "roll" or r["state"] != "open")
    ):
        raise ValueError("仅未完成事项可设未来提醒")
    schedule.configure(r, a, old)
    schedule.prepare(r, a, op, old, ts)
    r.update(person=p, updated=ts, rev=r["rev"] + 1)
    if op == "add":
        r["id"] = d.execute(
            "insert into todos(person,title,notes,tags,priority,due_at,remind_at,state,rev,created,updated) values(:person,:title,:notes,:tags,:priority,:due_at,:remind_at,:state,:rev,:updated,:updated)",
            r,
        ).lastrowid
    else:
        if op == "delete":
            r.update(title="", notes="", tags="")
        d.execute(
            """update todos set title=:title,notes=:notes,tags=:tags,priority=:priority,due_at=:due_at,remind_at=:remind_at,state=:state,rev=:rev,updated=:updated,done_at=:done_at where id=:id and person=:person""",
            r,
        )
    d.execute(
        "update todos set lead_minutes=:lead_minutes,snooze_at=:snooze_at,repeat=:repeat,anchor=:anchor,roll_at=:roll_at where id=:id",
        r,
    )
    schedule.sync(d, r, ts, op)
    result = dict(
        lead_minutes=r["lead_minutes"],
        snooze_at=iso(r["snooze_at"]),
        repeat=r["repeat"],
        id=r["id"],
        state=r["state"],
        revision=r["rev"],
        remind_at=iso(r["remind_at"]),
    )
    d.execute(
        "insert into todo_ops values(?,?,?,?,?)", (p, req, fp, json.dumps(result), ts)
    )
    return result
