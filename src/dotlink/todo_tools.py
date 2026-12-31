from . import todo, turns, reminders, schedule
from .store import now


ACTIONS = {
    "query": ("list", "get", "summary"),
    "update": ("update", "snooze"),
    "state": ("complete", "archive", "reopen"),
}
EDIT_FIELDS = (*todo.FIELDS, "repeat", "lead_minutes")


def register(tool, tools):
    common = "turn_id attempt_id request_id"
    item = common + " id revision action"
    for op, description, required, optional in [
        (
            "query",
            "list 按 mode、query 和分页查询；get 只传 id，返回详情及提醒；summary 仅汇总今天与逾期，不发送。",
            "action",
            "mode query limit offset id",
        ),
        (
            "add",
            "新增待办，remind_at 是主提醒，可指定周期和提前分钟。",
            common + " title",
            "notes tags priority due_at remind_at repeat lead_minutes",
        ),
        (
            "update",
            "update 只改指定字段，clear 清空时间、标签或备注。snooze 只传 minutes，从现在起延后一次，保留更晚提醒和周期。",
            item,
            " ".join(EDIT_FIELDS) + " minutes",
        ),
        (
            "state",
            "complete 完成本期，周期事项进入下一期。archive 归档并取消待发提醒。reopen 重开，不恢复旧提醒。",
            item,
            "",
        ),
    ]:
        name = "todo_" + op
        tool(
            name,
            "wechat.reply" if "turn_id" in required else "wechat.read",
            description,
            required,
            optional,
        )
        props = tools[name][1]["inputSchema"]["properties"]
        if op in ACTIONS:
            props["action"]["enum"] = list(ACTIONS[op])
        for k in props:
            if k in ("id", "revision", "limit", "offset"):
                props[k].update(type="integer", minimum=0 if k == "offset" else 1)
            if k in ("due_at", "remind_at"):
                props[k].update(
                    description="含时区 ISO 8601，例如 2027-01-01T15:00:00+08:00。clear 清空。"
                )
            if k == "repeat":
                props[k].update(
                    enum=list(schedule.RULES),
                    description="none 单次、daily 每天、weekdays 周一至五、weekly 每周、monthly 每月。以主提醒为基准。",
                )
            if k == "lead_minutes":
                props[k].update(
                    description="主提醒之前的分钟数，逗号分隔，最多8个，例如 1440,60。clear 清空。"
                )
            if k == "minutes":
                props[k].update(type="integer", minimum=1, maximum=43200)
            if k == "priority":
                props[k].update(enum=["normal", "high", "low"])
            if k == "mode":
                props[k].update(enum=list(todo.FILTERS))


def call(s, name, args, g):
    if "wechat.read" not in g:
        raise PermissionError()
    group = name[5:]
    a = dict(args)
    op = group
    if group != "add":
        op = a.pop("action")
        if op not in ACTIONS[group]:
            raise ValueError("invalid todo action")
        if group == "query":
            if (
                (op == "list" and "id" in a)
                or (op == "get" and set(a) != {"id"})
                or (op == "summary" and a)
            ):
                raise ValueError("invalid query arguments")
        if group == "update":
            edits = any(field in a for field in EDIT_FIELDS)
            if ("minutes" in a) != (op == "snooze") or edits != (op == "update"):
                raise ValueError("invalid edit arguments")
    if any(type(v) is int and not 0 <= v < 2**63 for v in a.values()):
        raise ValueError()
    with s.tx() as d:
        p = todo.owner(s.get("binding"))
        if op == "list":
            return todo.search(d, p, **a)
        if op == "summary":
            return dict(summary=reminders.summary(d, p), now=todo.iso(now()))
        if op == "get":
            r = todo.view(todo.get(d, p, a["id"]))
            row = d.execute(
                "select state,scheduled from reminders where person=? and tid=? order by rowid desc limit 1",
                (p, a["id"]),
            ).fetchone()
            if row:
                r["last_reminder"] = dict(state=row[0], scheduled=todo.iso(row[1]))
            r["pending_reminders"] = [
                todo.iso(x[0])
                for x in d.execute(
                    "select scheduled from reminders where person=? and tid=? and state='pending' order by scheduled",
                    (p, a["id"]),
                )
            ]
            return r
        if "wechat.reply" not in g or a["turn_id"].startswith("test_"):
            raise PermissionError()
        _, r = turns.context(s, d, a, g)
        if (
            r["state"] != "processing"
            or r["attempt"] != a.pop("attempt_id")
            or r["lease"] <= now()
        ):
            raise PermissionError()
        if "wechat.send" not in g and (
            op == "snooze"
            or a.get("remind_at") not in (None, "clear")
            or a.get("repeat", "none") != "none"
            or a.get("lead_minutes", "clear") != "clear"
            or op == "complete"
            and todo.get(d, p, a["id"])["repeat"] != "none"
        ):
            return dict(error="需要 wechat.send 才能设置提醒，未写入")
        req = a.pop("request_id")
        if not req.strip() or len(req) > 128:
            raise ValueError()
        for k in ("notes", "tags"):
            if a.get(k) == "clear":
                a[k] = ""
        key = "rpc:" + a.pop("turn_id") + ":" + req
        try:
            return todo.mutate(d, p, op, a, key)
        except ValueError as e:
            return dict(error=str(e))


def command(s, d, mid, text):
    p = todo.owner(s.get("binding"))
    parts = text.split(maxsplit=2)
    op = parts[1] if len(parts) > 1 else "open"
    if op in todo.FILTERS and len(parts) <= 2:
        data = todo.search(d, p, op, limit=12)
        lines = [f"待办 · {data['total']} 项（最多显示 12 项）"]
        for x in data["items"]:
            when = x["remind_at"] or x["due_at"]
            lines.append(
                f"#{x['id']} {x['title'][:46]} "
                + (when[5:16].replace("T", " ") if when else "")
            )
        return "\n".join(lines)
    if len(parts) == 3:
        if op == "snooze":
            values = parts[2].split()
            if len(values) == 2 and all(
                v.isascii() and v.isdigit() and len(v) <= 12 for v in values
            ):
                i, m = map(int, values)
                r = todo.get(d, p, i)
                result = todo.mutate(
                    d,
                    p,
                    "snooze",
                    dict(id=i, revision=r["rev"], minutes=m),
                    "local:" + mid,
                )
                return (
                    f"#{i} 将于 {result['snooze_at'][:16].replace('T', ' ')} 再提醒。"
                )
        if op == "add":
            a = dict(title=parts[2])
            result = todo.mutate(d, p, "add", a, "local:" + mid)
            return f"已添加待办 #{result['id']}，未设置提醒。"
        if (
            op == "done"
            and parts[2].isascii()
            and parts[2].isdigit()
            and len(parts[2]) <= 12
        ):
            r = todo.get(d, p, int(parts[2]))
            if r["state"] != "open":
                return "该事项不是待办状态。"
            result = todo.mutate(
                d, p, "complete", dict(id=r["id"], revision=r["rev"]), "local:" + mid
            )
            if result["state"] == "open":
                return f"已完成 #{r['id']} 本期，下期 {result['remind_at'][:16].replace('T', ' ')}。"
            return f"已完成 #{r['id']}。"
    return "/todo 查看待办\n/todo today 今日待办\n/todo add 内容\n/todo done 编号\n/todo snooze 编号 分钟"
