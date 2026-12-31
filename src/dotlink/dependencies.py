import json
from . import snapshot, events, progress
from .store import now


def setup(d):
    d.execute("""create table if not exists waits(
        turn text,req text,attempt text,targets text,at integer,outcome text,
        primary key(turn,req))""")
    d.execute("create index if not exists wait_attempt on waits(turn,attempt)")


def results(d, t):
    row = d.execute(
        "select targets from waits where turn=? and outcome='waiting' order by rowid desc limit 1",
        (t,),
    ).fetchone()
    return [] if not row else [snapshot.detail(d, x) for x in json.loads(row[0])]


def defer(s, a, g):
    from .turns import context

    t, req, targets = a["turn_id"], a["request_id"], a["depends_on"]
    if (
        not isinstance(targets, list)
        or not 1 <= len(targets) <= 10
        or not all(isinstance(x, str) and 0 < len(x) <= 128 for x in targets)
        or len(set(targets)) != len(targets)
        or not req.strip()
    ):
        raise ValueError()
    encoded = json.dumps(sorted(targets))
    with s.send_lock, s.tx() as d:
        _, r = context(s, d, a, g)
        old = d.execute(
            "select * from waits where turn=? and req=?", (t, req)
        ).fetchone()
        if old:
            if old["targets"] != encoded or old["attempt"] != a["attempt_id"]:
                raise PermissionError()
            return dict(status=old["outcome"], duplicate=True)
        for target in targets:
            snapshot.authorize(d, r, a, target)
        items = [snapshot.detail(d, x) for x in targets]
        waiting = any(
            x["status"] in ("processing", "queued", "replying", "waiting")
            for x in items
        )
        state = "waiting" if waiting else "ready"
        d.execute(
            "insert into waits values(?,?,?,?,?,?)",
            (t, req, r["attempt"], encoded, now(), state),
        )
        if waiting:
            d.execute(
                "update turns set state='waiting',attempt=null,lease=null where id=?",
                (t,),
            )
            d.execute("update queue set state='closed' where turn=?", (t,))
        return dict(status=state, duplicate=False, dependencies=items)


def expire(d):
    d.execute(
        """update turns set state='held', reason='dependency_timeout'
        where state in ('waiting','queued') and id in
        (select turn from waits where outcome='waiting') and
        (id in (select turn from claims where started<=?) or
         id in (select turn from waits where at<=?))""",
        (now() - 3600, now() - 3600),
    )
    d.execute(
        "update queue set state='closed' where turn in (select id from turns where reason='dependency_timeout')"
    )


def wake(d, bid, sid):
    expire(d)
    d.execute(
        """update turns set state='held',reason='subscription_changed'
        where state='waiting' and (bid<>? or id not in (select turn from queue where sid=?))""",
        (bid, sid),
    )
    rows = d.execute(
        """select q.* from turns t join queue q on q.turn=t.id where
        t.state='waiting' and t.bid=? and q.sid=? order by t.rowid""",
        (bid, sid),
    ).fetchall()
    for row in rows:
        t = row["turn"]
        targets = d.execute(
            "select targets from waits where turn=? and outcome='waiting' order by rowid desc limit 1",
            (t,),
        ).fetchone()
        if not targets:
            continue
        ids = json.loads(targets[0])
        if not all(
            d.execute(
                "select 1 from turns where id=? and state in ('completed','failed','held','uncertain')",
                (x,),
            ).fetchone()
            for x in ids
        ):
            continue
        if progress.deadline(d, t) <= now():
            continue
        d.execute(
            "insert into past_events select * from queue where seq=?", (row["seq"],)
        )
        d.execute("delete from queue where seq=?", (row["seq"],))
        events.enqueue(d, t, row["n"], sid)
        d.execute("update turns set state='queued' where id=?", (t,))
        return t
