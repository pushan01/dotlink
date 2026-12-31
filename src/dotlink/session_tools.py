"""Owner-scoped session metadata. Mutations require an active real turn."""

import json
import hashlib
from . import sessions, turns
from .store import now

PREFIX = "wechat_session_"


def setup(d):
    d.execute("""create table if not exists session_ops(
    turn text, req text, fingerprint text, result text, primary key(turn,req))""")
    d.execute("""create trigger if not exists cleanup_session_ops after delete on turns
    begin delete from session_ops where turn=old.id;end""")


ACTIONS = {"switch": ("create", "switch"), "update": ("rename", "archive", "restore")}


def register(tool, tools):
    common = "turn_id attempt_id request_id action"
    for op, desc, required, optional in [
        (
            "list",
            "始终返回 current。query 搜索名称或编号，archived=true 查归档。limit 1 至 50，offset 从 0 开始。",
            "",
            "query archived offset limit",
        ),
        (
            "switch",
            "切换后续消息。expected_session_id 填本轮所属编号。create 新建并切换，可带 title；switch 仅带目标 session_id。",
            common + " expected_session_id",
            "session_id title",
        ),
        (
            "update",
            "rename 需 title，archive 归档，restore 恢复。revision 从列表获取。当前或默认会话不可归档。",
            common + " session_id revision",
            "title",
        ),
    ]:
        name = PREFIX + op
        tool(
            name,
            "wechat.reply" if required else "wechat.read",
            desc,
            required,
            optional,
        )
        schema = tools[name][1]["inputSchema"]
        if op in ACTIONS:
            schema["properties"]["action"]["enum"] = list(ACTIONS[op])
        for key, prop in schema["properties"].items():
            if key in (
                "session_id",
                "expected_session_id",
                "revision",
                "offset",
                "limit",
            ):
                prop.update(
                    type="integer",
                    minimum=1 if key == "limit" else 0,
                    maximum=50 if key == "limit" else 999999999,
                )
            if key == "archived":
                prop.update(type="boolean")
            if key in ("title", "query", "request_id"):
                prop.update(
                    maxLength={"title": 48, "query": 64, "request_id": 128}[key]
                )


def info(d, bid, n):
    if (
        n
        and not d.execute(
            "select 1 from topics where bid=? and n=?", (bid, n)
        ).fetchone()
    ):
        raise ValueError()
    title, archived, revision = sessions.metadata(d, bid, n)
    return dict(
        session_id=n,
        title=title,
        archived=bool(archived),
        revision=revision,
        selected=n == sessions.current(d, bid),
    )


def handle(s, name, a, g):
    group = name.removeprefix(PREFIX)
    a = dict(a)
    op = group
    if group != "list":
        op = a.pop("action")
        if op not in ACTIONS[group]:
            raise ValueError("invalid session action")
        if ("session_id" in a) != (op != "create"):
            raise ValueError("invalid session target")
        if op != "create" and ("title" in a) != (op == "rename"):
            raise ValueError("invalid session title")
        # Normalize to the existing operation before checking idempotency.
        if op in ("archive", "restore"):
            a["archived"] = op == "archive"
            op = "archive"
    if "wechat.read" not in g:
        raise PermissionError("scope")
    for k, v in a.items():
        if type(v) is int and not 0 <= v <= 999999999:
            raise ValueError()
        if type(v) is str and (
            not v.strip()
            or len(v) > dict(title=48, query=64).get(k, 128)
            or not v.isprintable()
        ):
            raise ValueError()
    with s.tx() as d:
        bid = (s.get("binding") or {}).get("id")
        if not bid:
            raise PermissionError("inactive")
        selected = sessions.current(d, bid)
        if op == "list":
            offset = a.get("offset", 0)
            limit = a.get("limit", 20)
            if not 1 <= limit <= 50:
                raise ValueError()
            rows = sessions.page(
                d, bid, a.get("query", "").strip(), a.get("archived", False)
            )["topics"]
            return dict(
                current=info(d, bid, selected),
                total=len(rows),
                sessions=[
                    dict(
                        info(d, bid, x["n"]), turns=x["total"] or 0, last_at=x["recent"]
                    )
                    for x in rows[offset : offset + limit]
                ],
            )
        if "wechat.reply" not in g or a["turn_id"].startswith("test_"):
            raise PermissionError("scope")
        _, r = turns.context(s, d, a, g)
        if (
            r["state"] != "processing"
            or r["attempt"] != a["attempt_id"]
            or r["lease"] <= now()
        ):
            raise PermissionError()
        t, req = r["id"], a["request_id"]
        fp = hashlib.sha256(json.dumps([op, a], sort_keys=True).encode()).hexdigest()
        old = d.execute(
            "select fingerprint,result from session_ops where turn=? and req=?",
            (t, req),
        ).fetchone()
        if old:
            if old[0] != fp:
                return dict(status="request_conflict")
            return dict(json.loads(old[1]), duplicate=True)
        n = a.get("session_id")
        title = a.get("title", "").strip()
        if op in ("create", "switch"):
            if selected != a["expected_session_id"] or selected != sessions.scope(d, t):
                return dict(status="session_changed", current_session_id=selected)
            n = sessions.choose(d, bid, n)
        elif op in ("rename", "archive"):
            x = info(d, bid, n)
            if x["revision"] != a["revision"]:
                return dict(status="revision_changed")
            if op == "archive" and a["archived"] and n in (0, selected):
                return dict(status="protected")
            if op == "rename" and x["archived"]:
                return dict(status="archived")
        else:
            raise ValueError()
        if title or op == "archive":
            d.execute("insert or ignore into topic_info(bid,n) values(?,?)", (bid, n))
            if op == "archive":
                d.execute(
                    "update topic_info set archived=?,rev=rev+1 where bid=? and n=?",
                    (int(a["archived"]), bid, n),
                )
            else:
                d.execute(
                    "update topic_info set title=?,rev=rev+1 where bid=? and n=?",
                    (title, bid, n),
                )
        result = dict(status="ok", session=info(d, bid, n))
        d.execute(
            "insert into session_ops values(?,?,?,?)", (t, req, fp, json.dumps(result))
        )
        d.execute(
            "insert into audit values(?,?,?)",
            (
                now(),
                PREFIX + ("restore" if op == "archive" and not a["archived"] else op),
                str(n),
            ),
        )
        return result
