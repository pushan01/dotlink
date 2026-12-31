"""A session view of existing encrypted references. No copies of media bytes."""

from datetime import datetime, timezone
import json
from . import sessions
from .store import now

TTL = 7 * 86400
REFS = """(select id,mid,ref,at,rowid pos,'file' kind from attachments
          union all select id,mid,ref,at,rowid pos,'image' kind from pictures)"""


def stamp(ts):
    return datetime.fromtimestamp(ts, timezone.utc).isoformat()


def describe(s, row):
    from .attachments import TYPES
    from .media import MAX

    item = json.loads(s.box.decrypt(row["ref"]))
    image = row["kind"] == "image"
    name = None if image else item["file_name"]
    size = None if image else item["len"]
    return dict(
        image_info={
            k: item[k]
            for k in ("mid_size", "hd_size", "thumb_width", "thumb_height")
            if type(item.get(k)) is int
        }
        if image
        else None,
        attachment_id=row["id"],
        message_id=row["mid"],
        type=row["kind"],
        filename=name,
        size=size,
        too_large=(size or 0) > MAX,
        mime_type=None
        if image
        else TYPES.get(name.rsplit(".", 1)[-1].lower(), "application/octet-stream"),
        created_at=stamp(row["at"]),
        expires_at=stamp(row["at"] + TTL),
    )


def enrich(s, d, rows):
    for message in rows:
        if message.get("role", "user") != "user":
            continue
        refs = d.execute(
            f"select * from {REFS} where mid=? and at>? order by at,kind,pos",
            (message["message_id"], now() - TTL),
        )
        items = [describe(s, row) for row in refs]
        if items:
            message["attachments"] = items
    return rows


def scope(s, d, g, t):
    from . import events, turns

    if "wechat.read" not in g:
        raise PermissionError()
    if t is not None:
        b, r = turns.context(s, d, dict(turn_id=t), g)
        if r["state"] != "processing" or not r["lease"] or r["lease"] <= now():
            raise PermissionError()
        return (b["id"], sessions.scope(d, t), r["sid"], r["seq"], r["attempt"])
    b = s.get("binding")
    sub = events.current(s)
    if (
        not b
        or not sub
        or not any(k.startswith("gid:") for k in g)
        or not events.can_process(s, g, sub)
    ):
        raise PermissionError()
    return (b["id"], sessions.current(d, b["id"]), sub["id"], 2**63 - 1, None)


def rows(d, context, aid=None, limit=1, offset=0):
    bid, n, sid, seq, _ = context
    condition = "and a.id=?" if aid is not None else ""
    return d.execute(
        f"""select a.* from {REFS} a join inbox i on i.id=a.mid
        join turns t on t.id=i.turn join queue q on q.turn=t.id
        where i.bid=? and t.bid=i.bid and coalesce((select n from scopes where ref=t.id),0)=?
        and q.sid=? and t.rowid<=? and t.state in ('processing','completed')
        and a.at>? {condition} order by a.at desc,i.rowid desc,a.kind,a.pos limit ? offset ?""",
        (
            bid,
            n,
            sid,
            seq,
            now() - TTL,
            *([aid] if aid is not None else []),
            limit,
            offset,
        ),
    ).fetchall()


def lookup(s, g, t, aid, kind=None):
    with s.tx() as d:
        context = scope(s, d, g, t)
        matches = rows(d, context, aid, 2)
        if len(matches) != 1 or kind and matches[0]["kind"] != kind:
            raise PermissionError("attachment unavailable")
        return context, matches[0]["ref"]


def metadata(s, g, a):
    with s.tx() as d:
        ctx = scope(s, d, g, a.get("turn_id"))
        if "attachment_id" in a:
            matches = rows(d, ctx, a["attachment_id"], 2)
            if len(matches) != 1:
                return dict(
                    status="unavailable",
                    message="本会话无可用引用，可能已超过 7 天，请重新发送。",
                )
            return dict(status="reference_only", **describe(s, matches[0]))
        limit = a.get("limit", 20)
        offset = a.get("offset", 0)
        if not 1 <= limit <= 50 or not 0 <= offset <= 100000:
            raise ValueError()
        matches = rows(d, ctx, None, limit + 1, offset)
        return dict(
            items=[describe(s, r) for r in matches[:limit]],
            has_more=len(matches) > limit,
        )


def get(s, g, a):
    from . import media, attachments

    mode = a.get("mode")
    if mode not in (None, "preview", "original"):
        raise ValueError("mode")
    info = metadata(s, g, a)
    if info["status"] == "unavailable":
        return dict(isError=True, content=[dict(type="text", text=info["message"])])
    aid = a["attachment_id"]
    if info["type"] == "image":
        return dict(
            content=[
                media.read(s, a.get("turn_id"), g, aid, original=mode == "original")
            ]
        )
    if mode == "preview":
        return dict(
            isError=True,
            content=[
                dict(
                    type="text",
                    text="文件不支持图片预览，请用 original 获取原件或 info 查看元数据。",
                )
            ],
        )
    return attachments.read(s, dict(turn_id=a.get("turn_id"), file_id=aid), g)


def send(s, g, a):
    from . import attachments, media

    reply = None
    if "attempt_id" in a:
        from .outbound import reply_context

        if not a.get("turn_id") or "wechat.reply" not in g:
            raise PermissionError("reply credentials required")
        reply = (a["turn_id"], a["attempt_id"], g)
        with s.lock:
            reply_context(s, s.db, reply)
        a = dict(a)
        a.pop("attempt_id")
        if "attachment_id" not in a:
            a.pop("turn_id")
    elif "wechat.send" not in g:
        raise PermissionError("scope")
    keys = set(a) - {"request_id"}
    if "attachment_id" in keys and keys <= {"attachment_id", "turn_id"}:
        info = metadata(s, g, a)
        if info["status"] == "unavailable":
            return info
        handler = media if info["type"] == "image" else attachments
    elif keys == {"image_base64"}:
        handler = media
    elif keys in ({"filename", "file_text"}, {"filename", "file_base64"}):
        handler = attachments
    else:
        raise ValueError("one attachment source required")
    return handler.send(s, a, g, reply=reply)


def register(tool, tools):
    tool(
        "wechat_attachment_get",
        "wechat.read",
        "按同会话 attachment_id 读取。info 仅查元数据，preview 仅图片，original 取原件。省略时图片返回 JPEG 预览，文件返回原件。可传当前 turn_id 锁定会话。",
        "attachment_id",
        "turn_id mode",
    )
    tool(
        "wechat_attachment_send",
        "wechat.send",
        "本人明确要求时发送一项。当前回复必须同时传 turn_id、attempt_id，使用 wechat.reply，不关闭轮次。主动发送不传这两项，需要 wechat.send。来源四选一：同会话 attachment_id；真实 image_base64；filename 与 file_text（TXT/MD/CSV）；filename 与真实 file_base64（最多 2 MiB）。禁止传路径、网址或猜测字节。request_id 唯一，结果不明不重发。",
        "request_id",
        "attachment_id turn_id attempt_id image_base64 filename file_text file_base64",
    )
    tool(
        "wechat_attachment_list",
        "wechat.read",
        "列出同一会话最近 7 天的附件，按接收时间倒序。可传当前处理轮次 turn_id 锁定会话。",
        "",
        "turn_id limit offset",
    )
    tools["wechat_attachment_get"][1]["inputSchema"]["properties"]["mode"].update(
        enum=["info", "preview", "original"]
    )
    props = tools["wechat_attachment_send"][1]["inputSchema"]["properties"]
    props["request_id"].update(pattern="^[A-Za-z0-9_.:-]{1,128}$")
    props["file_text"].update(maxLength=12000)
    props["image_base64"].update(maxLength=2800000)
    props["file_base64"].update(maxLength=2800000)
    props = tools["wechat_attachment_list"][1]["inputSchema"]["properties"]
    props["limit"].update(type="integer", minimum=1, maximum=50)
    props["offset"].update(type="integer", minimum=0, maximum=100000)
