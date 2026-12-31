import time
from . import ledger
import base64
import hmac
import json
from . import wire, auth
from .store import now, uid

NAME = "dotlink.turn.ready"


def owner(g):
    return next(k[4:] for k in g if k.startswith("gid:"))


def can_process(s, g, sub):
    gid = owner(g)
    local = s.get("owner_id")
    return bool(
        local
        and auth.active(s, gid)
        and s.get("grant_owner:" + gid) == local
        and s.get("grant_owner:" + sub["gid"]) == local
    )


def current(s):
    v = s.get("sub")
    return v if v and v["until"] > now() and auth.active(s, v["gid"]) else None


def subscribe(s, m, p, g):
    if not {"wechat.read", "wechat.reply", "events.subscribe", "service.status"} <= set(
        g
    ):
        raise PermissionError()
    if m == "events/list":
        schema = dict(type="object", properties={}, additionalProperties=False)
        props = {"turn_id": {"type": "string"}, "message_count": {"type": "integer"}}
        return dict(
            events=[
                dict(
                    name=NAME,
                    description="本人微信新对话，使用 turn_id 和 eventId 领取",
                    delivery=["webhook"],
                    inputSchema=schema,
                    payloadSchema=dict(schema, properties=props, required=list(props)),
                )
            ]
        )
    d = p["delivery"]
    url = d["url"]
    if p["name"] != NAME or p.get("arguments", {}) != {} or d["mode"] != "webhook":
        raise ValueError()
    wire.target(url)
    gid = owner(g)
    sid = auth.digest(gid + url + NAME)
    old = current(s)
    if m == "events/unsubscribe":
        with s.tx():
            if (current(s) or {}).get("id") == sid:
                s.put("sub", None)
        return {}
    if old and old["id"] != sid:
        raise ValueError()
    secret = d["secret"]
    if (
        not secret.startswith("whsec_")
        or not 24 <= len(base64.b64decode(secret[6:], validate=True)) <= 64
    ):
        raise ValueError()
    ttl = p.get("ttlMs")
    if ttl is not None and (type(ttl) is not int or ttl <= 0):
        raise ValueError()
    expiry = min(
        s.get("grant:" + gid), now() + min(2592000, max(1, (ttl or 2592000000) // 1000))
    )
    v = dict(id=sid, gid=gid, url=url, secret=secret, until=expiry, verified=now())
    if not old or old["secret"] != secret or old["verified"] < now() - 3600:
        challenge = uid()
        result = json.loads(
            wire.send(v, dict(type="verification", challenge=challenge), uid())
        )
        if not hmac.compare_digest(result.get("challenge", ""), challenge):
            raise wire.CallbackError()
        if old and old["secret"] != secret:
            v.update(previous=old["secret"], rotate=now() + 300)
    else:
        v = dict(old, until=expiry)
    with s.tx():
        if current(s) != old or not auth.active(s, gid):
            raise ValueError()
        s.put("sub", v)
        cursor, truncated = resume(s, sid, p.get("cursor"))
        return dict(
            id=sid, refreshBefore=wire.stamp(expiry), cursor=cursor, truncated=truncated
        )


def setup(s):
    with s.tx() as d:
        d.execute(
            "create table if not exists past_events(seq integer primary key,id text unique,turn text,sid text,n integer,state text,tries integer,due integer,at integer,accepted integer)"
        )
        d.execute(
            "create table if not exists queue(seq integer primary key autoincrement,id text unique,turn text unique,sid text,n integer,state text,tries integer,due integer,at integer,accepted integer)"
        )

        d.execute(
            "create table if not exists recovery(event text primary key,due integer,expires integer,resumed integer)"
        )
        ledger.setup(d)


def enqueue(d, turn, count, sid):
    d.execute(
        "insert into queue(id,turn,sid,n,state,tries,due,at) values(?,?,?,?,'queued',0,0,?)",
        (uid(), turn, sid, count, now()),
    )


def resume(s, sid, cursor):
    setup_if_missing = s.db.execute(
        "select 1 from sqlite_master where name='queue'"
    ).fetchone()
    if not setup_if_missing:
        return None, False
    floor, high = s.db.execute(
        "select min(seq),max(seq) from (select seq,sid from queue union all select seq,sid from past_events) where sid=?",
        (sid,),
    ).fetchone()
    if cursor is not None and (
        not isinstance(cursor, str) or not cursor.isdecimal() or len(cursor) > 18
    ):
        raise ValueError()
    start = int(cursor) if cursor else (floor or 1) - 1
    gap = s.db.execute(
        "select min(seq) from queue where sid=? and state not in ('accepted','claimed','closed')",
        (sid,),
    ).fetchone()[0]
    safe = gap - 1 if gap else high or 0
    return str(min(max(start, (floor or 1) - 1), safe)), start < (
        floor or 1
    ) - 1 or start > (high or 0)


def deliver(s):
    with s.tx() as d:
        sub = current(s)
        if not sub:
            return
        row = d.execute(
            "select * from queue where sid=? and state='queued' and due<=? order by case when due=0 then at else due end,seq limit 1",
            (
                sub["id"],
                now(),
            ),
        ).fetchone()
        if not row or row["due"] > now():
            return
        body = dict(
            eventId=row["id"],
            name=NAME,
            timestamp=wire.stamp(row["at"]),
            data=dict(turn_id=row["turn"], message_count=row["n"]),
            cursor=str(row["seq"]),
        )
    try:
        started = time.monotonic()
        result = wire.send(sub, body, row["id"])
        actual = result if type(result) is int else None
        status = 200
    except wire.CallbackError as e:
        actual = getattr(e, "status", None)
        status = getattr(e, "status", 503)
    with s.tx() as d:
        ledger.webhook(d, row, started, actual, status == 200)
        n = row["tries"]
        state = "accepted" if status == 200 else "failed"
        due = 0
        if status == 410 and current(s) == sub:
            s.put("sub", None)
        if n < 4 and (status in (408, 429) or status >= 500):
            state = "queued"
            due = now() + [5, 15, 60, 180][n]
        if (
            n == 4
            and state == "failed"
            and (status in (408, 429) or status >= 500)
            and not row["turn"].startswith("test_")
            and current(s) == sub
        ):
            d.execute(
                """insert or ignore into recovery(event,due,expires)
                select id,?,? from queue where seq=? and state='queued' and accepted is null""",
                (now() + 300, now() + 1800, row["seq"]),
            )
        d.execute(
            "update queue set state=?,tries=tries+1,due=?,accepted=? where seq=? and state='queued'",
            (state, due, now() if status == 200 else None, row["seq"]),
        )
