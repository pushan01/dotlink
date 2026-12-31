"""Probe only the configured public origin. No OAuth data or webhook payloads."""

import socket
import ssl
import time
import httpx
from .store import now


def probe(public):
    start = time.monotonic()
    code = None
    try:
        with httpx.stream(
            "GET",
            public + "/mcp",
            headers={"Accept": "text/html", "Cache-Control": "no-cache"},
            timeout=6,
            trust_env=False,
            follow_redirects=False,
        ) as r:
            code = r.status_code
            state = "ok" if code == 200 and r.headers.get("x-dotlink") else "route"
    except httpx.TimeoutException:
        state = "timeout"
    except httpx.HTTPError as e:
        state = "network"
        err = e
        for _ in range(8):
            if isinstance(err, socket.gaierror):
                state = "dns"
                break
            if isinstance(err, ssl.SSLError):
                state = "tls"
                break
            err = err.__cause__ or err.__context__
            if not err:
                break
    return dict(
        at=now(), state=state, http=code, ms=round(1000 * (time.monotonic() - start))
    )


def monitor(s, stop):
    if not (getattr(s, "public", None) or "").startswith("https://"):
        return
    while not stop.wait(3):
        try:
            result = probe(s.public)
            with s.tx():
                prev = s.get("edge", {}, False)
                result["failures"] = (
                    0 if result["state"] == "ok" else prev.get("failures", 0) + 1
                )
                result["last_ok"] = (
                    result["at"] if not result["failures"] else prev.get("last_ok")
                )
                s.put("edge", result, False)
        except Exception:
            import logging

            logging.warning("public probe unavailable")
        if stop.wait(57):
            break


def report(s):
    from . import events

    with s.lock:
        d = s.db
        b = s.get("binding") or {}
        sub = events.current(s) or {}
        sid = sub.get("id")
        last = d.execute(
            """select l.at,l.http,l.state,l.ms from timeline l join queue q on l.seq=q.seq and l.ref=q.turn where q.sid=? and l.kind='webhook' order by l.id desc limit 1""",
            (sid,),
        ).fetchone()
        return dict(
            edge=s.get("edge", {}, False),
            last_mcp=s.get("mcp_ok", None, False),
            last_hook=dict(last) if last else None,
            next_retry=d.execute(
                "select min(due) from queue where sid=? and state='queued' and due>0",
                (sid,),
            ).fetchone()[0],
            deferred_retries=d.execute(
                "select count(*) from recovery r join queue q on q.id=r.event where q.sid=? and r.due>0",
                (sid,),
            ).fetchone()[0],
            last_recovery=d.execute(
                "select max(r.resumed) from recovery r join queue q on q.id=r.event where q.sid=?",
                (sid,),
            ).fetchone()[0],
            expired=bool(b and s.get("expired") == b["id"]),
            subscription_expired=bool(s.get("sub") and not sub),
        )


def resume(s, d):
    """One extra attempt after backoff, only for proven transient, unclaimed events."""
    from . import events, turns, actions

    ts = now()
    d.execute(
        "delete from recovery where expires<=? or (due>0 and not exists(select 1 from queue where id=recovery.event and state in ('failed','closed')))",
        (ts,),
    )
    sub = events.current(s)
    bid = (s.get("binding") or {}).get("id")
    if (
        not sub
        or not bid
        or s.get("expired") == bid
        or s.get("poll_error", None, False)
        or ts - s.get("poll", 0, False) >= 100
        or turns.occupancy(d, bid) >= s.max_active
    ):
        return
    rows = d.execute(
        """select q.id,t.id from recovery r join queue q on q.id=r.event join turns t on t.id=q.turn
      where r.due between 1 and ? and q.sid=? and t.bid=? and t.state='held' and t.reason='delivery_failed'
      and q.state='closed' and q.accepted is null order by r.due""",
        (ts, sub["id"], bid),
    ).fetchall()
    for row in rows:
        if not actions.eligible(s, row[1]):
            continue
        d.execute("update recovery set due=0,resumed=? where event=?", (ts, row[0]))
        d.execute("update turns set state='queued',reason=null where id=?", (row[1],))
        d.execute("update queue set state='queued',due=? where id=?", (ts, row[0]))
        d.execute("insert into audit values(?,?,?)", (ts, "auto_recover", row[1]))
        break
