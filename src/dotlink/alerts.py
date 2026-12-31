"""Local desktop notifications. No webhook, secret or user content."""

import subprocess
import sys
from .store import now


def setup(d):
    d.execute(
        "create trigger if not exists clean_notices after delete on issues begin delete from notices where issue=old.id; end"
    )
    d.execute(
        "create table if not exists notices(issue integer,phase text,at integer,result text,primary key(issue,phase))"
    )


def notify(phase):
    if sys.platform != "darwin":
        return "unsupported"
    msg = (
        "持续故障，请查看异常中心"
        if phase == "open"
        else "一项故障已恢复，详情见异常中心"
    )
    try:
        subprocess.run(
            [
                "/usr/bin/osascript",
                "-e",
                f'display notification "{msg}" with title "DotLink"',
            ],
            check=True,
            timeout=3,
            capture_output=True,
        )
        return "submitted"
    except (OSError, subprocess.SubprocessError):
        return "failed"


def poll(s):
    bid = (s.get("binding") or {}).get("id", "")
    with s.tx() as d:
        ts = now()
        d.execute(
            "delete from notices where at<? and issue not in (select id from issues)",
            (ts - 30 * 86400,),
        )
        rows = d.execute(
            """select i.id,case when closed is null then 'open' else 'closed' end phase
        from issues i where bid=? and level='严重' and
        ((closed is null and seen is null and last-opened>=60) or
        (closed>? and exists(select 1 from notices n where n.issue=i.id and n.phase='open' and result='submitted')))""",
            (bid, ts - 600),
        )
        groups = {}
        for i, phase in rows.fetchall():
            if d.execute(
                "insert or ignore into notices values(?,?,?,?)",
                (i, phase, ts, "pending"),
            ).rowcount:
                groups.setdefault(phase, []).append(i)
    for phase, ids in groups.items():
        result = notify(phase)
        with s.tx() as d:
            d.executemany(
                "update notices set result=? where issue=? and phase=?",
                [(result, i, phase) for i in ids],
            )
