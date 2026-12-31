"""Owner-only, exact-match commands. No OAuth or model calls."""

import logging
import re
import time
from . import sender, sessions, events
from .store import now, uid

HELP = """DotLink 本地指令
/ping  检查收信
/status  连接和队列
/tasks  当前会话任务
/context  当前上下文
/new  新建空白会话
/sessions 或 /history  最近会话
/switch 0  切换到指定编号
/retry  查看恢复方式
/todo  个人待办（/todo help 查看用法）
/help  本帮助"""
STATES = dict(
    queued="等待领取", processing="执行中", waiting="等待依赖", replying="发送中"
)


def setup(d):
    d.execute(
        "create table if not exists local_commands(turn text primary key,answer text)"
    )
    d.execute(
        "create trigger if not exists clean_commands after delete on turns begin delete from local_commands where turn=old.id; end"
    )


def answer(s, d, bid, text):
    current = sessions.current(d, bid)
    if text == "/help":
        return HELP
    if text == "/ping":
        return "Pong · 微信消息已到达 DotLink"
    if text == "/retry":
        return "请登录 DotLink 后台，在异常中心核对原消息后确认重新投递。"
    if text == "/new":
        return f"已开启会话 #{sessions.choose(d, bid)}。旧任务继续执行。"
    if text == "/switch":
        return "请指定会话编号，例如 /switch 0"
    match = re.fullmatch(r"/switch +([0-9]{1,9})", text)
    if match:
        try:
            return f"已切换至会话 #{sessions.choose(d, bid, int(match[1]))}。"
        except ValueError:
            return "找不到该会话，请用 /sessions 查看编号。"
    if text in ("/history", "/sessions"):
        rows = sessions.page(d, bid)["topics"][:10]
        return (
            f"当前 #{current} · 最近会话（最多 10 个）\n"
            + "\n".join(f"#{r['n']} {r['title']} · {r['total'] or 0} 轮" for r in rows)
            + "\n/switch 编号 可切换，#0 为默认会话。"
        )
    if text == "/context":
        return f"会话 #{current} · 默认携带本会话当前订阅下最近 20 条已完成消息及最多 10 个前序活跃任务。/new 可开启新话题，不清除 Dot 记忆。"
    if text == "/status":
        from .turns import occupancy

        n = d.execute(
            "select count(*) from inbox where bid=? and turn is null", (bid,)
        ).fetchone()[0]
        return f"微信收信正常 · 订阅{'有效' if events.current(s) else '未连接'}\n活跃 {occupancy(d, bid)}/{s.max_active} · 待聚合 {n} · 会话 #{current}"
    if text == "/tasks":
        rows = d.execute(
            """select t.id,t.state,t.at from turns t left join scopes s on s.ref=t.id
        where t.bid=? and coalesce(s.n,0)=? and t.state in ('queued','processing','waiting','replying') order by t.rowid desc limit 10""",
            (bid, current),
        ).fetchall()
        return f"会话 #{current} · " + (
            "最近任务\n"
            + "\n".join(
                f"{time.strftime('%H:%M:%S', time.localtime(r['at']))} {STATES[r['state']]} · {max(0, now() - r['at'])} 秒"
                for r in rows
            )
            if rows
            else "暂无活跃任务"
        )
    return None


def capture(s, d, bid, mid, text):
    if not text.startswith("/"):
        return
    # Mark this message before calculating queue totals. Unknown commands stay ordinary.
    is_todo = text == "/todo" or text.startswith("/todo ")
    if (
        not is_todo
        and text
        not in (
            "/help",
            "/ping",
            "/retry",
            "/new",
            "/switch",
            "/history",
            "/sessions",
            "/context",
            "/status",
            "/tasks",
        )
        and not re.fullmatch(r"/switch +[0-9]{1,9}", text)
    ):
        return
    t = uid()
    d.execute("update inbox set turn=? where id=?", (t, mid))
    if is_todo:
        from .todo_tools import command

        try:
            body = command(s, d, mid, text)
        except ValueError as e:
            body = str(e)
    else:
        body = answer(s, d, bid, text)
    d.execute(
        "insert into turns values(?,?,'local_pending',null,null,?,'local_command')",
        (t, bid, now()),
    )
    d.execute("insert into scopes values(?,?)", (t, sessions.current(d, bid)))
    d.execute("insert into local_commands values(?,?)", (t, body))


def deliver(s):
    with s.send_lock:
        with s.tx() as d:
            b = s.get("binding")
            if not b or s.get("expired") == b["id"]:
                return False
            row = d.execute(
                """select i.*,c.answer from local_commands c join turns t on t.id=c.turn join inbox i on i.turn=t.id
            where t.state='local_pending' and t.bid=? order by t.rowid limit 1""",
                (b["id"],),
            ).fetchone()
            if not row:
                return False
            t = row["turn"]
            if time.time() - row["at"] > 300:
                d.execute(
                    "update turns set state='failed',reason='command_expired' where id=?",
                    (t,),
                )
                return True
            d.execute("update turns set state='local_sending' where id=?", (t,))
        result = "uncertain"
        try:
            sent = sender.send(s, t, "local_" + t, row["answer"], b, row)
            if sent["status"] == "accepted_by_ilink":
                result = "completed"
        finally:
            with s.tx() as d:
                d.execute("update turns set state=? where id=?", (result, t))
                d.execute("delete from local_commands where turn=?", (t,))
        return True


def listen(s, stop):
    while not stop.is_set():
        try:
            s.command_ready.wait(1)
            s.command_ready.clear()
            while not stop.is_set() and deliver(s):
                pass
        except Exception as err:
            logging.warning("local command %s", type(err).__name__)
            stop.wait(1)
