"""Local direct delivery. Never replay an ambiguous network send."""

import logging
from . import todo, outbound, schedule
from .store import now


def digest(d, p, ts):
    row = d.execute("select clock from digests where person=?", (p,)).fetchone()
    if not row or not row[0]:
        return
    dt = todo.local(ts)
    h, m = map(int, row[0].split(":"))
    due = int(dt.replace(hour=h, minute=m, second=0, microsecond=0).timestamp())
    if due <= ts:
        key = f"daily_{p[:24]}_{dt:%Y%m%d}"
        d.execute(
            "insert or ignore into reminders(key,person,scheduled,state,updated) values(?,?,?,'pending',?)",
            (key, p, due, ts),
        )


def summary(d, p):
    today = todo.search(d, p, "today", limit=8)
    late = todo.search(d, p, "overdue", limit=5)
    lines = [f"今日待办 {today['total']} 项 · 逾期 {late['total']} 项（可能重叠）"]
    seen = set()
    for r in today["items"] + late["items"]:
        if r["id"] not in seen:
            lines.append(f"#{r['id']} {r['title'][:50]}")
            seen.add(r["id"])
    return "\n".join(lines)


def reconcile(d):
    d.execute(
        """update reminders set state=coalesce((select state from outbound where req=reminders.key and state!='sending'),'uncertain'),
    cid=(select cid from outbound where req=reminders.key),updated=? where state='sending'""",
        (now(),),
    )


def tick(s):
    with s.send_lock:
        with s.tx() as d:
            b = s.get("binding")
            if not b:
                return
            p = todo.owner(b)
            ts = now()
            schedule.roll(d, p, ts)
            digest(d, p, ts)
            d.execute(
                "update reminders set state='expired',updated=? where person=? and state='pending' and (scheduled<? or (tid is null and scheduled<?))",
                (
                    ts,
                    p,
                    ts - 86400,
                    int(
                        todo.local(ts)
                        .replace(hour=0, minute=0, second=0, microsecond=0)
                        .timestamp()
                    ),
                ),
            )
            # A later due reminder supersedes older unsent ones for the same task.
            d.execute(
                """update reminders as old set state='expired',detail='superseded',updated=?
                where old.person=? and old.state='pending' and old.scheduled<=? and old.tid is not null
                and exists(select 1 from reminders as newer where newer.tid=old.tid and newer.person=old.person
                    and newer.state='pending' and newer.scheduled>old.scheduled and newer.scheduled<=?)""",
                (ts, p, ts, ts),
            )
            job = d.execute(
                "select * from reminders where person=? and state='pending' and scheduled<=? and next<=? order by scheduled limit 1",
                (p, ts, ts),
            ).fetchone()
            if not job:
                return
            key = job["key"]
            if (
                s.get("expired") == b["id"]
                or s.get("poll_error", None, False)
                or ts - s.get("poll", 0, False) > 100
            ):
                d.execute(
                    "update reminders set next=?,detail='offline',updated=? where key=?",
                    (ts + 15, ts, key),
                )
                return
            if job["tid"] is None:
                text = summary(d, p)
            else:
                r = todo.get(d, p, job["tid"])
                if r["state"] != "open" or job["scheduled"] not in schedule.times(r):
                    d.execute(
                        "update reminders set state='cancelled' where key=?", (key,)
                    )
                    return
                text = f"⏰ 待办提醒 #{r['id']}\n{r['title']}\n{todo.local(job['scheduled']):%m月%d日 %H:%M}"
                if job["scheduled"] == r["snooze_at"]:
                    text += "（延后提醒）"
                elif job["scheduled"] != r["remind_at"]:
                    text += f"（提前提醒，主提醒 {todo.local(r['remind_at']):%m月%d日 %H:%M}）"
            d.execute(
                "update reminders set state='sending',tries=tries+1,updated=? where key=?",
                (ts, key),
            )
        result = {}
        try:
            result = outbound.send(s, text, key, expected=b)
        finally:
            with s.tx() as d:
                state = result.get("status", "uncertain")
                if (
                    state in ("binding_changed", "binding_expired", "not_bound")
                    and not d.execute(
                        "select 1 from outbound where req=?", (key,)
                    ).fetchone()
                ):
                    state = "pending"
                d.execute(
                    "update reminders set state=?,next=?,detail=?,cid=?,updated=? where key=?",
                    (
                        state,
                        now() + 30,
                        result.get("status"),
                        result.get("send_id"),
                        now(),
                        key,
                    ),
                )


def monitor(s, stop):
    while not stop.wait(2):
        try:
            tick(s)
        except Exception as e:
            logging.warning("todo scheduler %s", type(e).__name__)
            stop.wait(10)


def issues(d, p, ts):
    flags = {}
    for row in d.execute(
        """select distinct state from reminders where person=? and updated>=?
            and state not in ('pending','sending','accepted_by_ilink','cancelled')""",
        (p, ts - 86400),
    ):
        if row[0] == "expired":
            flags["近24小时有提醒过期"] = "警告"
        elif row[0] == "uncertain":
            flags["近24小时有提醒发送结果未知"] = "严重"
        else:
            flags["近24小时有提醒发送失败"] = "严重"
    if d.execute(
        """select 1 from reminders where person=? and
      ((state='pending' and scheduled<=?) or (state='sending' and updated<=?)) limit 1""",
        (p, ts - 120, ts - 120),
    ).fetchone():
        flags["提醒积压超过两分钟"] = "严重"
    return flags
