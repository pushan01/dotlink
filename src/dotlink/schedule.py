"""One open occurrence per series. Calendar anchored in Shanghai."""

from calendar import monthrange
from datetime import timedelta
from . import todo
from .store import uid

RULES = dict(
    none="单次", daily="每天", weekdays="周一至周五", weekly="每周", monthly="每月"
)


def setup(d):
    columns = {r[1] for r in d.execute("pragma table_info(todos)")}
    for name, typ in {
        "repeat": "text default 'none'",
        "anchor": "integer",
        "lead_minutes": "text default ''",
        "snooze_at": "integer",
        "roll_at": "integer",
    }.items():
        if name not in columns:
            d.execute(f"alter table todos add column {name} {typ}")
    d.execute("create index if not exists series_due on todos(person,roll_at)")


def following(r):
    dt = todo.local(r["remind_at"])
    rule = r["repeat"]
    if rule == "monthly":
        first = (dt.replace(day=1) + timedelta(days=32)).replace(day=1)
        return int(
            first.replace(
                day=min(r["anchor"], monthrange(first.year, first.month)[1])
            ).timestamp()
        )
    dt += timedelta(days=7 if rule == "weekly" else 1)
    while rule == "weekdays" and dt.weekday() >= 5:
        dt += timedelta(days=1)
    return int(dt.timestamp())


def advance(r, ts):
    old = r["remind_at"]
    while True:
        r["remind_at"] = following(r)
        if r["remind_at"] > ts:
            break
    if r["due_at"] is not None:
        r["due_at"] += r["remind_at"] - old


def configure(r, a, old):
    rule = r["repeat"] = a.get("repeat", r.get("repeat", "none"))
    r["roll_at"] = None
    if rule not in RULES:
        raise ValueError("周期无效")
    if rule == "none":
        r["anchor"] = None
        return
    if not r["remind_at"] or r["state"] != "open":
        raise ValueError("周期事项需要主提醒时间")
    dt = todo.local(r["remind_at"])
    if rule == "weekdays" and dt.weekday() > 4:
        raise ValueError("首次提醒应为周一至周五")
    if not r.get("anchor") or old != r["remind_at"] and "remind_at" in a:
        r["anchor"] = dt.day
    r["roll_at"] = int(
        (dt + timedelta(days=1))
        .replace(hour=0, minute=0, second=0, microsecond=0)
        .timestamp()
    )


def roll(d, p, ts):
    for row in d.execute(
        "select * from todos where person=? and roll_at<=? and state='open' limit 50",
        (p, ts),
    ).fetchall():
        r = dict(row)
        if d.execute(
            "select 1 from reminders where tid=? and state='sending'", (r["id"],)
        ).fetchone():
            continue
        d.execute(
            "update reminders set state='expired',updated=? where tid=? and state='pending'",
            (ts, r["id"]),
        )
        todo.mutate(
            d,
            p,
            "roll",
            dict(id=r["id"], revision=r["rev"]),
            f"roll:{r['id']}:{r['rev']}",
            clock=ts,
        )


def leads(raw):
    if raw in ("", "clear"):
        return []
    parts = raw.replace("，", ",").split(",")
    if len(parts) > 8 or any(
        not x.strip().isascii()
        or not x.strip().isdigit()
        or len(x) > 8
        or not 1 <= int(x) <= 43200
        for x in parts
    ):
        raise ValueError("请输入最多 8 个提前分钟数（1–43200）")
    return sorted(set(map(int, parts)), reverse=True)


def times(r):
    base = r["remind_at"]
    extra = r["snooze_at"]
    result = {base - n * 60 for n in [0, *leads(r["lead_minutes"])]} if base else set()
    if extra:
        result = {t for t in result if t > extra} | {extra}
    return sorted(result)


def prepare(r, a, op, old, ts):
    raw = r.get("lead_minutes", "")
    extra = r.get("snooze_at")
    if op == "snooze":
        minutes = a["minutes"]
        if r["state"] != "open" or not 1 <= minutes <= 43200:
            raise ValueError("仅可延迟未完成事项，范围 1–43200 分钟")
        extra = ts + minutes * 60
    elif old != r["remind_at"] or r["state"] != "open":
        extra = None
    if not r["remind_at"]:
        raw = ""
    offsets = leads(a.get("lead_minutes", raw))
    if offsets and not r["remind_at"]:
        raise ValueError("提前提醒需要主提醒时间")
    if offsets and r["roll_at"]:
        cap = dict(daily=1, weekdays=1, weekly=7, monthly=28)[r["repeat"]] * 1440
        if offsets[0] >= cap:
            raise ValueError("提前时间须短于最短周期")
        r["roll_at"] = min(r["roll_at"], following(r) - offsets[0] * 60)
    if extra and r["roll_at"] and extra >= r["roll_at"]:
        if extra >= following(r) - max(offsets, default=0) * 60:
            raise ValueError("延迟时间不能跨入下期提醒")
        r["roll_at"] = min(extra + 3600, following(r) - max(offsets, default=0) * 60)
    r.update(lead_minutes=",".join(map(str, offsets)), snooze_at=extra)
    if op in ("add", "update") and offsets:
        for n in set(offsets) - set(leads(raw) if old == r["remind_at"] else []):
            if r["remind_at"] - n * 60 <= ts:
                raise ValueError("新增的提前提醒已过时")


def sync(d, r, ts, op):
    wanted = set(times(r))
    existing = set()
    for job in d.execute(
        "select key,scheduled from reminders where tid=? and state='pending'",
        (r["id"],),
    ).fetchall():
        if job["scheduled"] in wanted:
            existing.add(job["scheduled"])
        else:
            d.execute(
                "update reminders set state='cancelled',updated=? where key=?",
                (ts, job["key"]),
            )
    latest = max((t for t in wanted if t <= ts), default=None)
    for when in sorted(wanted - existing):
        if when <= ts and (op != "roll" or when != latest):
            continue
        d.execute(
            "insert into reminders(key,person,tid,scheduled,state,updated) values(?,?,?,?,'pending',?)",
            ("todo_" + uid(), r["person"], r["id"], when, ts),
        )
