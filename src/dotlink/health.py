from .store import now


def setup(d):
    from . import alerts

    d.execute("""create table if not exists issues(id integer primary key,bid text,code text,level text,
    opened integer,last integer,seen integer,closed integer)""")
    d.execute(
        "create unique index if not exists active_issue on issues(bid,code) where closed is null"
    )

    alerts.setup(d)


def check(s, db_check=False):
    from . import runtime, events

    v = runtime.status(s)
    ts = now()
    with s.tx() as d:
        bid = (s.get("binding") or {}).get("id", "")
        sub = events.current(s)
        flags = {}
        if (s.get("binding") or {}).get("owner"):
            from . import reminders, todo

            flags.update(reminders.issues(d, todo.owner(s.get("binding")), ts))
        if s.get("backup_failed", False, False):
            flags["自动备份失败"] = "严重"
        edge = s.get("edge", {}, False)
        if edge.get("failures", 0) >= 3:
            flags["本机访问公网 MCP 连续失败"] = "警告"
        if edge and ts - edge["at"] > 180:
            flags["公网探测未更新"] = "警告"
        if not v["connected"]:
            flags[
                "微信授权失效" if bid and s.get("expired") == bid else "微信未连接"
            ] = "严重"
        if not sub:
            flags["未订阅或授权失效"] = "严重"
        else:
            if sub["until"] - ts < 3 * 86400:
                flags["订阅三天内到期"] = "警告"
            if s.get("grant:" + sub["gid"], 0) - ts < 3 * 86400:
                flags["OAuth 三天内到期"] = "警告"
            recent = d.execute(
                """select l.state from timeline l join queue q on l.ref=q.turn
                where l.kind='webhook' and q.sid=? and l.at>? order by l.id desc limit 3""",
                (sub["id"], ts - 900),
            ).fetchall()
            if len(recent) == 3 and all(r[0] == "failed" for r in recent):
                flags["连续三次投递失败"] = "严重"
            if d.execute(
                "select 1 from queue where sid=? and state='accepted' and accepted<?",
                (sub["id"], ts - s.options["warn"]),
            ).fetchone():
                flags["事件超时未领取"] = "警告"
        if d.execute(
            "select 1 from inbox where bid=? and turn is null and at<?", (bid, ts - 120)
        ).fetchone():
            flags["入站消息持续积压"] = "严重"
        if v["turns"].get("uncertain"):
            flags["回复结果待核对"] = "警告"
        if v["turns"].get("held"):
            flags["有隔离轮次"] = "提示"
        if d.execute(
            "select 1 from outbound where bid=? and state='uncertain' and at>?",
            (bid, ts - 86400),
        ).fetchone():
            flags["主动发送结果未知"] = "警告"
        if v["worker_error"] and ts - v["worker_error"][0] < 120:
            flags["后台任务异常"] = "严重"
        if db_check:
            ok = all(
                d.execute(f"pragma {schema}.quick_check").fetchone()[0] == "ok"
                for schema in ("main", "access")
            )
            s.put("dbcheck", [ts, ok], False)
        if not s.get("dbcheck", [0, True], False)[1]:
            flags["数据库检查异常"] = "严重"
        if d.execute("select 1 from sqlite_master where name='samples'").fetchone():
            last = d.execute("select max(minute) from samples").fetchone()[0]
            if last and ts // 60 - last > 2:
                flags["采样中断"] = "提示"
        for row in d.execute("select * from issues where closed is null").fetchall():
            if row["bid"] != bid or row["code"] not in flags:
                d.execute("update issues set closed=? where id=?", (ts, row["id"]))
        for code, level in flags.items():
            d.execute(
                "insert into issues(bid,code,level,opened,last) values(?,?,?,?,?) on conflict(bid,code) where closed is null do update set last=excluded.last",
                (bid, code, level, ts, ts),
            )
        d.execute("delete from issues where closed<?", (ts - 30 * 86400,))
