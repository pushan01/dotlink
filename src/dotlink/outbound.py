"""Owner-only delivery, optionally bound to a claimed conversation turn."""

from .chunks import split_text
import hashlib
import re
from . import ilink
from .store import now, uid


def setup(s):
    with s.tx() as d:
        d.execute(
            "create table if not exists outtext(cid text primary key,content blob,topic integer,sid text,at integer)"
        )
        d.execute(
            "create table if not exists attachment_replies(cid text primary key,turn text not null,kind text not null)"
        )
        d.execute(
            "create index if not exists attachment_turn on attachment_replies(turn)"
        )
        d.execute("""create table if not exists outbound(
          req text primary key, bid text not null, fingerprint text not null,
          cid text unique not null, state text not null, at integer not null,
          used_context integer not null)""")


def reply_context(s, d, reply):
    from .turns import context

    turn, attempt, grants = reply
    if (
        "wechat.reply" not in grants
        or turn.startswith("test_")
        or not any(k.startswith("gid:") for k in grants)
    ):
        raise PermissionError("scope")
    binding, row = context(s, d, {"turn_id": turn}, grants)
    if (
        not attempt
        or row["attempt"] != attempt
        or row["state"] != "processing"
        or not row["lease"]
        or row["lease"] <= now()
        or s.get("expired") == binding["id"]
    ):
        raise PermissionError("inactive")
    message = d.execute(
        "select ctx from inbox where turn=? and bid=? order by rowid desc limit 1",
        (turn, binding["id"]),
    ).fetchone()
    if not message or not message["ctx"]:
        raise PermissionError("context")
    return message


def send(s, text, request_id, *, image=None, filename=None, expected=None, reply=None):
    with s.send_lock:
        return _send(
            s,
            text,
            request_id,
            image=image,
            filename=filename,
            expected=expected,
            reply=reply,
        )


def _send(s, text, request_id, *, image=None, filename=None, expected=None, reply=None):
    if not text.strip() or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", request_id):
        raise ValueError("invalid send")
    chunks = split_text(text)
    fingerprint = hashlib.sha256(text.encode()).hexdigest()
    if image is not None:
        fingerprint = "image:" + hashlib.sha256(image).hexdigest()
    if filename:
        fingerprint = (
            "file:" + hashlib.sha256(filename.encode() + b"\0" + image).hexdigest()
        )
    with s.tx() as d:
        b = s.get("binding")
        if (image is not None and not expected) or (
            expected is not None and b != expected
        ):
            return dict(status="binding_changed")
        if not b or not b.get("owner"):
            return dict(status="not_bound")
        if reply:
            row = reply_context(s, d, reply)
            fingerprint += ":" + hashlib.sha256(repr(reply[:2]).encode()).hexdigest()
        old = d.execute("select * from outbound where req=?", (request_id,)).fetchone()
        if old:
            if old["bid"] != b["id"] or old["fingerprint"] != fingerprint:
                return dict(status="request_conflict", duplicate=True)
            return dict(
                status=old["state"],
                duplicate=True,
                send_id=old["cid"],
                used_context=bool(old["used_context"]),
            )
        if s.get("expired") == b["id"]:
            return dict(status="binding_expired")
        if not reply:
            row = d.execute(
                "select ctx from inbox where bid=? and ctx is not null order by at desc,rowid desc limit 1",
                (b["id"],),
            ).fetchone()
        cid = uid()
        msg = dict(
            from_user_id="",
            to_user_id=b["owner"],
            client_id=cid,
            message_type=2,
            message_state=2,
            item_list=[dict(type=1, text_item=dict(text=text))],
        )
        if row:
            msg["context_token"] = s.box.decrypt(row["ctx"]).decode()
        d.execute(
            "insert into outbound values(?,?,?,?,'sending',?,?)",
            (request_id, b["id"], fingerprint, cid, now(), int(bool(row))),
        )
        if reply:
            d.execute(
                "insert into attachment_replies values(?,?,?)",
                (cid, reply[0], "文件" if filename else "图片"),
            )
        if image is None:
            from . import events, sessions

            n = sessions.current(d, b["id"])
            d.execute(
                "insert into outtext values(?,?,?,?,?)",
                (
                    cid,
                    s.box.encrypt(text.encode()),
                    n,
                    (events.current(s) or {}).get("id"),
                    now(),
                ),
            )
            d.execute("insert into scopes values(?,?)", (cid, n))
    state = "uncertain"
    index = 0
    try:
        if s.get("binding") != b or s.get("expired") == b["id"]:
            state = "binding_changed"
        else:
            if image is not None:
                from .media import upload

                item = upload(b, image, filename) if filename else upload(b, image)
            for index, part in enumerate(chunks):
                if reply:
                    with s.lock:
                        try:
                            reply_context(s, s.db, reply)
                        except PermissionError:
                            state = "reply_expired"
                            break
                if s.get("binding") != b or s.get("expired") == b["id"]:
                    break
                msg = dict(
                    msg,
                    client_id=cid if not index else uid(),
                    item_list=[
                        item
                        if image is not None
                        else dict(type=1, text_item=dict(text=part))
                    ],
                )
                result = ilink.request("sendmessage", b, msg=msg)
                if result.get("errmsg"):
                    break
            else:
                state = "accepted_by_ilink"
    except ilink.Expired:
        state = "binding_expired"
    except ilink.ProtocolError as exc:
        if exc.args and exc.args[0] == "iLink rejected":
            state = "rejected"
    except Exception:
        # Network failure can happen after the upstream accepted the message.
        state = "uncertain"
    with s.tx() as d:
        if index and state != "accepted_by_ilink":
            state = "uncertain"
        d.execute("update outbound set state=? where cid=?", (state, cid))
    return dict(status=state, duplicate=False, send_id=cid, used_context=bool(row))


def content(s, cid):
    from cryptography.fernet import InvalidToken

    row = s.db.execute(
        "select content from outtext where cid=? and at>?", (cid, now() - 30 * 86400)
    ).fetchone()
    if row:
        try:
            return s.box.decrypt(row[0]).decode()
        except (InvalidToken, UnicodeError):
            return None


def recent(s, r):
    from .sessions import scope

    rows = s.db.execute(
        """select o.cid,o.at from outbound o join outtext x on x.cid=o.cid
    where o.bid=? and x.topic=? and x.sid=? and o.state='accepted_by_ilink'
    and o.at<? order by o.at desc,o.rowid desc limit 3""",
        (r["bid"], scope(s.db, r["id"]), r["sid"], r["at"]),
    ).fetchall()
    return [
        dict(role="assistant", text=text[:2000], at=at)
        for cid, at in reversed(rows)
        if (text := content(s, cid))
    ]
