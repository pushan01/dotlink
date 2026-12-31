"""Conversation scope is frozen at arrival, including messages awaiting aggregation."""

from .store import now


def setup(d):
    d.execute(
        "create table if not exists topic_info(bid text,n integer,title text default '',archived integer default 0,rev integer default 0,primary key(bid,n))"
    )
    d.execute(
        "create table if not exists topics(bid text,n integer,created integer,primary key(bid,n))"
    )
    d.execute("create table if not exists selected(bid text primary key,n integer)")
    d.execute("create table if not exists scopes(ref text primary key,n integer)")
    d.execute("""create trigger if not exists topic_arrival after insert on inbox
        begin insert into scopes select new.id,n from selected where bid=new.bid; end""")
    for table in ("inbox",):
        d.execute(f"""create trigger if not exists topic_clean_{table} after delete on {table}
            begin delete from scopes where ref=old.id; end""")


def current(d, bid):
    return d.execute(
        "select coalesce((select n from selected where bid=?),0)", (bid,)
    ).fetchone()[0]


def scope(d, ref):
    return d.execute(
        "select coalesce((select n from scopes where ref=?),0)", (ref,)
    ).fetchone()[0]


def choose(d, bid, target=None):
    if not bid:
        raise ValueError()
    if target is None:
        target = d.execute(
            "select coalesce(max(n),0)+1 from topics where bid=?", (bid,)
        ).fetchone()[0]
        d.execute("insert into topics values(?,?,?)", (bid, target, now()))
    elif (
        target != 0
        and not d.execute(
            "select 1 from topics where bid=? and n=?", (bid, target)
        ).fetchone()
    ):
        raise ValueError()
    if metadata(d, bid, target)[1]:
        raise ValueError()
    d.execute("insert or replace into selected values(?,?)", (bid, target))
    return target


def metadata(d, bid, n):
    return tuple(
        d.execute(
            "select title,archived,rev from topic_info where bid=? and n=?", (bid, n)
        ).fetchone()
        or ("", 0, 0)
    )


def page(d, bid, query="", archived=False):
    rows = d.execute(
        """with all_topics as (select 0 n,null created union all select n,created from topics where bid=?),
    history as (select coalesce(s.n,0) n,count(*) total,max(t.at) recent from turns t left join scopes s on s.ref=t.id where t.bid=? and coalesce(t.reason,'')!='local_command' group by 1)
    select a.*,h.total,h.recent,coalesce(m.title,'') title,coalesce(m.archived,0) archived from all_topics a left join history h on h.n=a.n left join topic_info m on m.n=a.n and m.bid=? where coalesce(m.archived,0)=? order by a.n desc""",
        (bid, bid, bid, int(archived)),
    ).fetchall()
    return dict(
        topics=[
            r
            for r in rows
            if query.casefold()
            in (
                str(r["n"]) + " " + r["title"] + (" 默认会话" if r["n"] == 0 else "")
            ).casefold()
        ],
        search=query,
        archived=archived,
        selected=current(d, bid),
        bound=bool(bid),
    )
