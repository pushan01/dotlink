from . import ilink
from .store import now, uid


def setup(d):
    d.execute(
        "create table if not exists claims(attempt text primary key,turn text,started integer)"
    )
    d.execute("create index if not exists claim_turn on claims(turn)")
    d.execute("""create table if not exists progress(turn text,req text,attempt text,body text,
        at integer,state text,primary key(turn,req))""")


def deadline(d, t):
    first = d.execute("select min(started) from claims where turn=?", (t,)).fetchone()[
        0
    ]
    if first is None:
        raise PermissionError()
    return first + 3600


def send(s, a, g):
    from .turns import context

    text = a["text"]
    t = a["turn_id"]
    req = a["request_id"]
    if (
        not text.strip()
        or len(text) > 1000
        or len(text.encode()) > 4000
        or not req.strip()
    ):
        raise ValueError()
    with s.send_lock:
        with s.tx() as d:
            b, r = context(s, d, a, g)
            if r["attempt"] != a["attempt_id"] or s.get("expired") == b["id"]:
                raise PermissionError()
            old = d.execute(
                "select * from progress where turn=? and req=?", (t, req)
            ).fetchone()
            if old:
                if old["body"] != text or old["attempt"] != r["attempt"]:
                    raise ValueError()
                return dict(status=old["state"], duplicate=True)
            clock = now()
            if r["state"] != "processing" or r["lease"] <= clock:
                raise PermissionError()
            end = deadline(d, t)
            n, last = d.execute(
                "select count(*),max(at) from progress where turn=?", (t,)
            ).fetchone()
            limit = s.options["bubbles"]
            interval = s.options["interval"]
            if n >= limit:
                return dict(status="limit", remaining=0)
            if last is not None and clock - last < interval:
                return dict(
                    status="rate_limited",
                    retry_after=last + interval - clock,
                    remaining=limit - n,
                )
            ctx = d.execute(
                "select ctx from inbox where turn=? and bid=? order by rowid desc limit 1",
                (t, b["id"]),
            ).fetchone()[0]
            token = s.box.decrypt(ctx).decode()
            d.execute(
                "insert into progress values(?,?,?,?,?,'sending')",
                (t, req, r["attempt"], text, clock),
            )
        state = "uncertain"
        try:
            if b == s.get("binding"):
                result = ilink.request(
                    "sendmessage",
                    b,
                    msg=dict(
                        from_user_id="",
                        to_user_id=b["owner"],
                        client_id=uid(),
                        message_type=2,
                        message_state=2,
                        context_token=token,
                        item_list=[dict(type=1, text_item=dict(text=text))],
                    ),
                )
                if not result.get("errmsg"):
                    state = "accepted_by_ilink"
        except Exception:
            pass
        with s.tx() as d:
            d.execute(
                "update progress set state=?,at=? where turn=? and req=?",
                (state, now(), t, req),
            )
            if state == "accepted_by_ilink":
                d.execute(
                    "update turns set lease=min(?,max(lease,?)) where id=? and state='processing' and attempt=? and lease>?",
                    (end, now() + s.options["lease"], t, r["attempt"], now()),
                )
            lease = d.execute("select lease from turns where id=?", (t,)).fetchone()[0]
        return dict(
            status=state, duplicate=False, remaining=limit - 1 - n, lease_until=lease
        )
