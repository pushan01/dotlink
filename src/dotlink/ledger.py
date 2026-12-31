"""Bounded event metadata, independent of message bodies."""

import time


def setup(d):
    d.execute("""create table if not exists timeline(
    id integer primary key,ref text,at real,kind text,state text,seq integer,http integer,ms integer)""")
    d.execute("create index if not exists timeline_ref on timeline(ref,at)")
    d.execute("create index if not exists timeline_time on timeline(at)")
    d.execute("create table if not exists audit(at integer,action text,target text)")
    for table, ref in dict(
        turns="new.id",
        queue="new.turn",
        replies="new.turn",
        progress="new.turn",
        outbound="new.cid",
        parts="(select turn from replies where id=new.reply)",
    ).items():
        if not d.execute(
            "select 1 from sqlite_master where type='table' and name=?", (table,)
        ).fetchone():
            continue
        for op in ("insert", "update"):
            extra = "when old.state is not new.state" if op == "update" else ""
            seq = "new.seq" if table == "queue" else "null"
            d.execute(f"""create trigger if not exists trace_{table}_{op} after {op} on {table} {extra}
            begin insert into timeline(ref,at,kind,state,seq) values({ref},(julianday('now')-2440587.5)*86400,'{table}',new.state,{seq}); end""")
    d.execute("create index if not exists inbox_by_time on inbox(bid,at)") if d.execute(
        "select 1 from sqlite_master where name='inbox'"
    ).fetchone() else None


def webhook(d, row, started, code, ok):
    d.execute(
        "insert into timeline(ref,at,kind,state,seq,http,ms) values(?,?,'webhook',?,?,?,?)",
        (
            row["turn"],
            time.time(),
            "accepted" if ok else "failed",
            row["seq"],
            code,
            round(1000 * (time.monotonic() - started)),
        ),
    )
