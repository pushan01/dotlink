from .store import now
from . import sessions


def detail(d, t):
    row = d.execute(
        """select t.id,t.state,t.at,t.reason,
        (select body from progress where turn=t.id and state='accepted_by_ilink' order by rowid desc limit 1) as latest,
        (select body from replies where turn=t.id and t.state='completed' and state='accepted_by_ilink') as answer
        from turns t where t.id=?""",
        (t,),
    ).fetchone()
    data = dict(
        turn_id=t,
        status=row["state"],
        created_at=row["at"],
        reason=row["reason"],
        latest_progress=row["latest"],
    )
    body = "\n".join(
        r[0] or ""
        for r in d.execute("select body from inbox where turn=? order by rowid", (t,))
    )
    data.update(text=body[:500], truncated=len(body) > 500)
    if row["answer"]:
        data.update(
            result=row["answer"][:4000], result_truncated=len(row["answer"]) > 4000
        )
    return data


def active(d, r):
    rows = d.execute(
        """select t.id from turns t join queue q on q.turn=t.id
        where t.bid=? and t.rowid<? and coalesce((select n from scopes where ref=t.id),0)=? and q.sid=? and t.state in ('queued','processing','replying','waiting')
        order by t.rowid desc limit 11""",
        (r["bid"], r["seq"], sessions.scope(d, r["id"]), r["sid"]),
    ).fetchall()
    return dict(
        active_turns=[detail(d, row[0]) for row in reversed(rows[:10])],
        active_truncated=len(rows) > 10,
    )


def authorize(d, r, a, target):
    if (
        r["state"] != "processing"
        or r["attempt"] != a["attempt_id"]
        or r["lease"] <= now()
    ):
        raise PermissionError()
    if sessions.scope(d, r["id"]) != sessions.scope(d, target):
        raise PermissionError()
    if not d.execute(
        """select 1 from turns t join queue q on q.turn=t.id
        where t.id=? and t.bid=? and q.sid=? and t.rowid<?""",
        (target, r["bid"], r["sid"], r["seq"]),
    ).fetchone():
        raise PermissionError()
