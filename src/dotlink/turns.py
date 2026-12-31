from . import attachment_index, attachments, quotes
from . import dependencies
from . import snapshot, sessions
from . import progress
import time
from . import events, inbox, sender, outbound
from .store import uid, now


def setup(s):
    inbox.setup(s)
    sender.setup(s)
    outbound.setup(s)
    events.setup(s)
    with s.tx() as d:
        d.execute(
            "create table if not exists turns(id text unique,bid text,state text,attempt text,lease integer,at integer,reason text)"
        )
        d.execute(
            """create trigger if not exists topic_clean_turns after delete on turns begin delete from scopes where ref=old.id; end"""
        )
        from .commands import setup as command_setup

        command_setup(d)
        from . import todo

        todo.setup(d)
        from . import session_tools

        session_tools.setup(d)
        progress.setup(d)
        dependencies.setup(d)
        events.ledger.setup(d)
        from . import health

        health.setup(d)
        d.execute("create index if not exists inbox_turn on inbox(bid,turn)")


def batch(s):
    s.batch_due = None
    with s.tx() as d:
        b = s.get("binding")
        sub = events.current(s)
        if not b or not sub or s.get("expired") == b["id"]:
            return
        isolate_previous(d, b["id"], sub)
        if occupancy(d, b["id"]) >= s.max_active:
            return
        resumed = dependencies.wake(d, b["id"], sub["id"])
        if resumed:
            return resumed
        delay = s.options["delay"] / 1000
        window = s.options["window"] / 1000
        maximum = s.options["batch"]
        rows = d.execute(
            "select id,at,coalesce((select n from scopes where ref=inbox.id),0) topic from inbox where bid=? and turn is null order by rowid limit ?",
            (b["id"], maximum),
        ).fetchall()
        if not rows:
            return
        group = []
        for r in rows:
            if group and (
                r["topic"] != group[0]["topic"]
                or r["at"] - group[-1]["at"] >= delay
                or r["at"] - group[0]["at"] >= window
            ):
                break
            group.append(r)
        if len(group) == len(rows) < maximum and time.time() < min(
            group[-1]["at"] + delay, group[0]["at"] + window
        ):
            s.batch_due = min(group[-1]["at"] + delay, group[0]["at"] + window)
            return
        t = uid()
        d.execute(
            "insert into turns values(?,?,'queued',null,null,?,null)",
            (t, b["id"], now()),
        )
        d.executemany(
            "update inbox set turn=? where id=?", [(t, r["id"]) for r in group]
        )
        d.execute("insert into scopes values(?,?)", (t, group[0]["topic"]))
        events.enqueue(d, t, len(group), sub["id"])
        return t


def context(s, d, a, g):
    b = s.get("binding")
    sub = events.current(s)
    if not b or not sub:
        raise PermissionError("inactive")
    if not events.can_process(s, g, sub):
        raise PermissionError("owner")
    r = d.execute(
        "select t.*,q.id as event,q.sid,t.rowid as seq from turns t join queue q on q.turn=t.id where t.id=? and t.bid=? and q.sid=?",
        (a["turn_id"], b["id"], sub["id"]),
    ).fetchone()
    if not r:
        raise PermissionError("turn")
    return b, r


def history(s, d, r, limit=20, before=None):
    if not 1 <= limit <= 50:
        raise ValueError()
    rows = d.execute(
        """select t.id as source,t.rowid as seq,i.rowid as pos,i.id,'user' as role,i.body,i.at from turns t join inbox i on t.id=i.turn where t.state='completed' and t.bid=? and t.rowid<? and coalesce((select n from scopes where ref=t.id),0)=? and exists(select 1 from queue q where q.turn=t.id and q.sid=?)
 union all select t.id,t.rowid,9223372036854775807,p.id,'assistant',p.body,p.at from turns t join replies p on t.id=p.turn where t.state='completed' and t.bid=? and t.rowid<? and coalesce((select n from scopes where ref=t.id),0)=? and exists(select 1 from queue q where q.turn=t.id and q.sid=?) order by seq desc,pos desc""",
        (r["bid"], r["seq"], sessions.scope(d, r["id"]), r["sid"]) * 2,
    )
    result = []
    for m in rows:
        if before:
            if m["id"] == before:
                before = None
            continue
        result.append(
            dict(
                turn_id=m["source"],
                message_id=m["id"],
                role=m["role"],
                text=m["body"][:4000],
                at=m["at"],
            )
        )
        if len(result) == limit:
            break
    if before:
        raise ValueError()
    return attachment_index.enrich(s, d, quotes.attach(d, result[::-1]))


def read(s, name, a, g):
    with s.tx() as d:
        b, r = context(s, d, a, g)
        if name == "wechat_turn_status":
            snapshot.authorize(d, r, a, a["target_turn_id"])
            return snapshot.detail(d, a["target_turn_id"])
        if name == "wechat_get_history":
            return dict(
                history=history(s, d, r, a.get("limit", 20), a.get("before_message_id"))
            )
        if r["event"] != a["request_id"]:
            raise PermissionError("event")
        t = r["id"]
        if r["state"] not in ("queued", "processing"):
            return dict(status=r["state"], reply_allowed=False)
        if r["lease"] and r["lease"] <= now():
            raise PermissionError()
        if r["attempt"]:
            return dict(status="duplicate", duplicate=True, reply_allowed=False)
        attempt = r["attempt"] or uid()
        d.execute("insert into claims values(?,?,?)", (attempt, t, now()))
        end = progress.deadline(d, t)
        if end <= now():
            raise PermissionError()
        d.execute(
            "update turns set state='processing',attempt=?,lease=coalesce(lease,?) where id=?",
            (attempt, min(end, now() + s.options["lease"]), t),
        )
        d.execute("update queue set state='claimed' where turn=?", (t,))
        msgs = [
            dict(message_id=m["id"], text=m["body"], at=m["at"], type="text")
            for m in d.execute("select * from inbox where turn=? order by rowid", (t,))
        ]
        from .session_tools import info

        return dict(
            session=info(d, b["id"], sessions.scope(d, t)),
            current_session_id=sessions.current(d, b["id"]),
            files=attachments.listing(s, d, t),
            images=[
                dict(image_id=p[0], attachment_id=p[0], message_id=p[1])
                for p in d.execute(
                    "select p.id,p.mid from pictures p join inbox i on i.id=p.mid where i.turn=? order by p.rowid",
                    (t,),
                )
            ],
            turn_id=t,
            attempt_id=attempt,
            status="processing",
            messages=attachment_index.enrich(s, d, quotes.attach(d, msgs)),
            recent_outbound=outbound.recent(s, r),
            history=history(s, d, r),
            reply_allowed=True,
            dependencies=dependencies.results(d, t),
            **snapshot.active(d, r),
        )


def finish(s, name, a, g):
    with s.send_lock:
        return _finish(s, name, a, g)


def _finish(s, name, a, g):
    t = a["turn_id"]
    with s.tx() as d:
        b, r = context(s, d, a, g)
        if r["attempt"] != a["attempt_id"]:
            raise PermissionError()
        if name == "wechat_reply":
            old = d.execute("select * from replies where turn=?", (t,)).fetchone()
            if old:
                if (old["req"], old["body"]) != (a["request_id"], a["text"]):
                    raise ValueError()
                return dict(reply_id=old["id"], duplicate=True, status=old["state"])
        if r["state"] != "processing" or r["lease"] <= now():
            raise PermissionError()
        if name == "wechat_turn_fail":
            if a["reason"] not in (
                "tool_unavailable",
                "permission_denied",
                "timeout",
                "invalid_input",
                "other",
            ):
                raise ValueError()
            d.execute(
                "update turns set state='failed',reason=? where id=?",
                (a["reason"] + (":retryable" if a["retryable"] else ""), t),
            )
            d.execute("update queue set state='closed' where turn=?", (t,))
            return dict(status="failed")
        if (
            not a["text"].strip()
            or d.execute(
                "select 1 from replies where req=?", (a["request_id"],)
            ).fetchone()
        ):
            raise ValueError()
        msg = d.execute(
            "select * from inbox where turn=? order by rowid desc limit 1", (t,)
        ).fetchone()
        sender.split_text(a["text"])  # Validate before leaving the processing state.
        d.execute("update turns set state='replying' where id=?", (t,))
    result = sender.send(s, t, a["request_id"], a["text"], b, msg)
    with s.tx() as d:
        state = "completed" if result["status"] == "accepted_by_ilink" else "uncertain"
        d.execute("update turns set state=? where id=?", (state, t))
        d.execute("update queue set state='closed' where turn=?", (t,))
    return result


def isolate_previous(d, bid, sub):
    """Only detach unclaimed turns with proof of a different subscription."""
    old = d.execute(
        """select t.id from turns t join queue q on q.turn=t.id
        where t.bid=? and t.state='queued' and t.at<? and q.sid<>?
        and t.attempt is null and t.lease is null
        and q.state in ('queued','accepted','failed')
        and not exists(select 1 from replies where turn=t.id)""",
        (bid, sub["verified"], sub["id"]),
    ).fetchall()
    if not old:
        return
    for row in old:
        d.execute(
            "update turns set state='held',reason='old_subscription' where id=?",
            (row[0],),
        )
        d.execute("update queue set state='closed' where turn=?", (row[0],))
    cutoff = sub["verified"]
    if d.execute(
        "select 1 from inbox where bid=? and turn is null and at<?", (bid, cutoff)
    ).fetchone():
        t = uid()
        d.execute(
            "insert into turns values(?,?,'held',null,null,?,'before_subscription')",
            (t, bid, now()),
        )
        d.execute(
            "update inbox set turn=? where bid=? and turn is null and at<?",
            (t, bid, cutoff),
        )


def occupancy(d, bid):
    return d.execute(
        "select count(*) from turns where bid=? and state in ('queued','processing','replying')",
        (bid,),
    ).fetchone()[0]
