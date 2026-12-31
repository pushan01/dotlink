from . import reminders, diagnostics
from . import dependencies, commands, backup
import threading
import time
import logging
from . import events, turns, inbox, indicator
from .store import now


def recover(s):
    with s.tx() as d:
        d.execute("update progress set state='uncertain' where state='sending'")
        d.execute("update outbound set state='uncertain' where state='sending'")
        reminders.reconcile(d)
        d.execute("update replies set state='uncertain' where state='replying'")
        d.execute(
            """update turns set state=case when exists(select 1 from replies r where r.turn=turns.id and r.state='accepted_by_ilink') then 'completed' else 'uncertain' end where state in ('replying','local_sending')"""
        )
        d.execute(
            "update queue set state='closed' where turn in (select id from turns where state in ('completed','uncertain'))"
        )


def maintenance(s):
    with s.tx() as d:
        dependencies.expire(d)
        d.execute("delete from timeline where at<?", (now() - 30 * 86400,))
        d.execute("delete from outtext where at<?", (now() - 30 * 86400,))
        d.execute("delete from audit where at<?", (now() - 90 * 86400,))
        d.execute("delete from past_events where at<?", (now() - 7 * 86400,))
        d.execute("delete from waits where turn not in (select id from turns)")
        for table in ("progress", "claims"):
            d.execute(f"delete from {table} where turn not in (select id from turns)")
        d.execute("delete from attachments where at<?", (now() - 604800,))
        d.execute("delete from pictures where at<?", (now() - 7 * 86400,))
        d.execute("delete from sent_times where at<?", (now() - 30 * 86400,))
        d.execute(
            "update turns set state='uncertain',reason='expired_lease' where state='processing' and lease<=?",
            (now(),),
        )
        d.execute(
            "delete from queue where state='closed' and turn not in (select id from turns where state='waiting') and at<?",
            (now() - 7 * 86400,),
        )
        # Preserve slow tasks for five minutes after webhook acceptance.
        d.execute(
            """update turns set state='held',reason=case when exists(
            select 1 from queue where turn=turns.id and state='failed')
            then 'delivery_failed' else 'claim_timeout' end
            where state='queued' and attempt is null and lease is null
            and not exists(select 1 from replies where turn=turns.id)
            and exists(select 1 from queue where turn=turns.id and
            (state='failed' or (state='accepted' and accepted<=?)))""",
            (now() - s.options["hold"],),
        )
        d.execute("""update queue set state='closed' where state!='closed'
            and turn in (select id from turns where state in ('held','uncertain'))""")
        diagnostics.resume(s, d)
        d.execute(
            "delete from inbox where turn in (select id from turns where state in ('completed','failed') and at<?)",
            (now() - 30 * 86400,),
        )
        d.execute(
            "delete from parts where reply in (select id from replies where at<? and state='accepted_by_ilink')",
            (now() - 30 * 86400,),
        )
        d.execute(
            "delete from replies where state='accepted_by_ilink' and at<?",
            (now() - 30 * 86400,),
        )
        d.execute(
            "delete from turns where at<? and state in ('completed','failed')",
            (now() - 30 * 86400,),
        )
        for row in d.execute(
            "select k from access.kv where k like 'consent:%' or k like 'code:%' or k like 'access:%' or k like 'refresh:%' or k like 'test_%'"
        ).fetchall():
            v = s.get(row[0])
            if not v or v.get("until", v.get("at", 0) + 7 * 86400) < now():
                d.execute("delete from access.kv where k=?", (row[0],))


def status(s):
    with s.tx() as d:
        b = s.get("binding")
        v = events.current(s)
        poll = s.get("poll", 0, False)
        bid = (b or {}).get("id")
        return dict(
            bound=bool(b),
            active_turns=turns.occupancy(d, bid),
            max_active_turns=s.max_active,
            connected=bool(b and s.get("expired") != bid and now() - poll < 100),
            last_poll=poll,
            subscribed=bool(v),
            expires=(v or {}).get("until"),
            turns=dict(
                d.execute(
                    "select state,count(*) from turns where bid=? group by state",
                    (bid,),
                )
            ),
            unclaimed=d.execute(
                "select count(*) from queue where state='accepted' and accepted<?",
                (now() - s.options["warn"],),
            ).fetchone()[0],
            pending=d.execute(
                "select count(*) from inbox where bid=? and turn is null", (bid,)
            ).fetchone()[0],
            worker_error=s.get("worker_error", None, False),
            poll_error=s.get("poll_error", None, False),
        )


def trace(s):
    with s.tx() as d:
        return [
            dict(r)
            for r in d.execute(
                """select q.turn,q.at,1+(select count(*) from past_events p where p.turn=q.turn) as generation,(select count(*) from progress p where p.turn=q.turn) as bubbles,q.state as delivery,q.tries,q.accepted,t.state,t.reason,t.lease,r.state as reply, round(t.at-(select min(at) from inbox where turn=t.id),1) as batch_s, q.accepted-q.at as webhook_s, c.started-q.accepted as dispatch_s, r.at-(c.started) as processing_s, round(st.at-r.at,1) as send_s, round(st.at-(select min(at) from inbox where turn=t.id),1) as total_s from queue q left join turns t on q.turn=t.id left join claims c on c.attempt=t.attempt left join replies r on q.turn=r.turn left join sent_times st on st.reply=r.id order by q.seq desc limit 30"""
            )
        ]


def resolve(s, t, decision):
    with s.tx() as d:
        r = d.execute("select * from turns where id=?", (t,)).fetchone()
        if not r or r["state"] not in ("uncertain", "queued", "held"):
            raise ValueError("only stalled turns")
        if (
            decision == "confirmed"
            and not d.execute("select 1 from replies where turn=?", (t,)).fetchone()
        ):
            raise ValueError()
        d.execute(
            "update turns set state=?,reason=? where id=?",
            ("completed" if decision == "confirmed" else "failed", "manual", t),
        )
        d.execute("update queue set state='closed' where turn=?", (t,))
        d.execute(
            "update replies set state=? where turn=?",
            ("accepted_by_ilink" if decision == "confirmed" else "abandoned", t),
        )


def work(s, stop):
    deadline = 0
    pause = 0
    while not stop.is_set():
        s.wakeup.wait(pause)
        if stop.is_set():
            return
        s.wakeup.clear()
        pause = 0.4
        try:
            if time.monotonic() >= deadline:
                maintenance(s)
                from . import health

                try:
                    health.check(s, now() - s.get("dbcheck", [0], False)[0] > 3600)
                    from . import alerts

                    alerts.poll(s)
                except Exception as err:
                    logging.warning("monitor %s", type(err).__name__)
                sample(s)
                deadline = time.monotonic() + 30
            created = turns.batch(s)
            events.deliver(s)
            if created:
                pause = 0
            elif s.batch_due is not None:
                pause = max(0, min(pause, s.batch_due - time.time()))
        except Exception as e:
            logging.warning("worker %s", type(e).__name__)
            s.put("worker_error", [now(), type(e).__name__], False)
            stop.wait(3)


def start(s):
    import fcntl

    s.guard = open(s.root / "service.lock", "a")
    fcntl.flock(s.guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
    from .bootstrap import configure_admin

    configure_admin(s)
    recover(s)
    stop = threading.Event()
    for fn in (
        work,
        inbox.listen,
        indicator.listen,
        commands.listen,
        backup.monitor,
        reminders.monitor,
        diagnostics.monitor,
    ):
        threading.Thread(target=fn, args=(s, stop), daemon=True).start()
    return stop


def sample(s):
    # Each minute stores only counters; gaps remain visible after sleep.
    v = status(s)
    with s.tx() as d:
        d.execute(
            "create table if not exists samples(minute integer primary key,connected integer,subscribed integer,pending integer,blocked integer)"
        )
        d.execute(
            "insert or replace into samples values(?,?,?,?,?)",
            (
                now() // 60,
                int(v["connected"]),
                int(v["subscribed"]),
                v["pending"],
                v["unclaimed"] + v["turns"].get("uncertain", 0),
            ),
        )
        d.execute("delete from samples where minute<?", (now() // 60 - 14 * 1440,))


def report(s):
    from statistics import median
    from math import ceil

    end = now() // 60
    with s.tx() as d:
        rows = {}
        if d.execute(
            "select 1 from sqlite_master where type='table' and name='samples'"
        ).fetchone():
            rows = {
                r["minute"]: r
                for r in d.execute(
                    "select * from samples where minute>=? and minute<?",
                    (end - 1440, end),
                )
            }
        bid = (s.get("binding") or {}).get("id")
        durations = sorted(
            row[0]
            for row in d.execute(
                """select r.at-min(i.at) as seconds
               from turns t join replies r on r.turn=t.id
               join inbox i on i.turn=t.id and i.bid=t.bid
               where t.bid=? and t.state='completed' and t.reason is null
               and r.state='accepted_by_ilink' and t.id not glob 'test_*'
               and r.at>=? and r.at<?
               group by t.id having seconds>=0
               order by r.at desc,t.id limit 20""",
                (bid, (end - 1440) * 60, end * 60),
            )
        )
    ready = {k for k, v in rows.items() if v["connected"] and v["subscribed"]}
    streak = 0
    while end - 1 - streak in ready:
        streak += 1
    return dict(
        observed_minutes=len(rows),
        missing_minutes=1440 - len(rows),
        ready_minutes=len(ready),
        trailing_ready_minutes=streak,
        max_pending=max((r["pending"] for r in rows.values()), default=None),
        max_blocked=max((r["blocked"] for r in rows.values()), default=None),
        receive_to_submit_seconds=dict(
            count=len(durations),
            median=round(median(durations), 1) if durations else None,
            p95=round(durations[ceil(0.95 * len(durations)) - 1], 1)
            if durations
            else None,
        ),
    )
