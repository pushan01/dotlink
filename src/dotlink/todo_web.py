import re
from datetime import datetime
from fastapi import HTTPException
from . import todo, auth, schedule, reminders
from .store import uid, now

OPS = {
    "todo_add": "新增待办",
    "todo_update": "保存修改",
    "todo_snooze": "延后一次，保留更晚的提醒和周期。",
    "todo_complete": "完成本期并取消本期未发提醒。周期待办自动进入下一期。",
    "todo_reopen": "重新打开，不恢复旧提醒",
    "todo_archive": "归档并取消未发提醒",
    "todo_delete": "删除待办并取消未发提醒。已有通信记录与备份仍按原期限保留。",
    "todo_digest": "修改每日微信摘要，留空即关闭。",
}
MODES = dict(
    open="未完成",
    today="今天",
    tomorrow="明天",
    week="本周",
    overdue="逾期",
    done="已完成",
    archived="已归档",
    all="全部",
)


def page(s, params):
    b = s.get("binding")
    if not b:
        return dict(bound=False)
    p = todo.owner(b)
    mode = params.get("mode", "open")
    query = params.get("q", "")[:100]
    try:
        offset = int(params.get("offset", 0))
        result = todo.search(s.db, p, mode, query, 20, offset)
    except ValueError:
        raise HTTPException(400)
    for item in result["items"]:
        last = s.db.execute(
            "select state from reminders where person=? and tid=? order by rowid desc limit 1",
            (p, item["id"]),
        ).fetchone()
        item["delivery"] = last[0] if last else None
        item["next_at"] = todo.iso(
            s.db.execute(
                "select min(scheduled) from reminders where person=? and tid=? and state='pending'",
                (p, item["id"]),
            ).fetchone()[0]
        )
    digest = s.db.execute(
        "select clock,rev from digests where person=?", (p,)
    ).fetchone() or ("", 0)
    return dict(
        bound=True,
        rules=schedule.RULES,
        problems=reminders.issues(s.db, p, now()),
        tasks=result["items"],
        total=result["total"],
        mode=mode,
        modes=MODES,
        query=query,
        offset=offset,
        clock=digest[0],
        digest_rev=digest[1],
        form_id=uid(),
        logs=s.db.execute(
            "select tid,scheduled,state,detail,cid,tries from reminders where person=? order by updated desc,rowid desc limit 40",
            (p,),
        ).fetchall(),
    )


def snapshot(s, op, t):
    b = s.get("binding")
    if not b:
        raise HTTPException(409)
    p = todo.owner(b)
    if op == "todo_add":
        if t:
            raise HTTPException(400)
        rev = 0
    elif op == "todo_digest":
        rev = (
            s.db.execute("select rev from digests where person=?", (p,)).fetchone()
            or (0,)
        )[0]
    else:
        if not re.fullmatch("[0-9]{1,16}", t):
            raise HTTPException(400)
        try:
            rev = todo.get(s.db, p, int(t))["rev"]
        except ValueError:
            raise HTTPException(409)
    return auth.digest(str((b["id"], op, t, rev)))


def change(s, op, t, f, expected, preview=False):
    with s.tx() as d:
        if snapshot(s, op, t) != expected:
            raise HTTPException(409)
        p = todo.owner(s.get("binding"))
        if preview:
            d.execute("savepoint preview")
        try:
            if op == "todo_digest":
                clock = f["clock"]
                if clock and not re.fullmatch(
                    r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", clock
                ):
                    raise ValueError("时间无效")
                prev = d.execute(
                    "select rev from digests where person=?", (p,)
                ).fetchone() or (0,)
                if int(f["revision"]) != prev[0]:
                    raise HTTPException(409)
                d.execute(
                    "insert or replace into digests values(?,?,?)",
                    (p, clock, prev[0] + 1),
                )
                d.execute(
                    "delete from reminders where person=? and tid is null and state='pending'",
                    (p,),
                )
                desc = clock or "关闭"
            else:
                a = {}
                if t:
                    a.update(id=int(t), revision=int(f["revision"]))
                    desc = todo.get(d, p, int(t))["title"]
                if op == "todo_snooze":
                    a["minutes"] = int(f["minutes"])
                    desc += f" · 确认后 {a['minutes']} 分钟再提醒"
                if op in ("todo_add", "todo_update"):
                    for key in ("repeat", "lead_minutes"):
                        if key in f:
                            a[key] = f[key]
                    for k in todo.FIELDS:
                        v = f.get(k, "").replace("\r\n", "\n")
                        if k in ("due_at", "remind_at") and v:
                            dt = datetime.fromisoformat(v)
                            if dt.tzinfo:
                                raise ValueError("请填写上海本地时间")
                            v = dt.replace(tzinfo=todo.TZ).isoformat()
                        a[k] = v
                    desc = a["title"] + " · " + schedule.RULES[a.get("repeat", "none")]
                    if a.get("lead_minutes"):
                        desc += " · 提前 " + a["lead_minutes"] + " 分钟"
                req = f.get("form_id") if op == "todo_add" else uid()
                if not req:
                    raise HTTPException(400)
                res = todo.mutate(d, p, op[5:], a, "web:" + req)
                t = str(res["id"])
            if preview:
                d.execute("rollback to preview")
                d.execute("release preview")
                return desc
            d.execute("insert into audit values(?,?,?)", (now(), op, t))
        except (TypeError, ValueError, OverflowError, KeyError) as e:
            raise HTTPException(
                400,
                str(e)
                if isinstance(e, ValueError)
                and str(e).startswith(
                    ("周期", "提前", "首次", "新增", "请输入", "延迟", "仅可")
                )
                else "请检查内容、时间和版本后重试",
            ) from e
