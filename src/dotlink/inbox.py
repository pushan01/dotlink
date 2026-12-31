from . import attachments, media, sessions
import time
from . import ilink
from .store import uid, now


def setup(s):
    with s.tx() as d:
        d.execute(
            "create table if not exists pictures(id text primary key,mid text,ref blob,at integer)"
        )
        d.execute("create index if not exists picture_mid on pictures(mid)")
        d.execute(
            "create table if not exists inbox(id text unique,bid text,remote text,body text,ctx blob,at real,turn text,unique(bid,remote))"
        )

        d.execute(
            "create table if not exists attachments(id text primary key,mid text,ref blob,at integer)"
        )
        d.execute("create index if not exists attachment_mid on attachments(mid)")
        sessions.setup(d)
        from . import quotes

        quotes.setup(d)


def receive(s, b, batch):
    with s.tx() as d:
        if b != s.get("binding"):
            return
        for m in batch.get("msgs", []):
            if (
                m.get("message_type") != 1
                or m.get("from_user_id") != b["owner"]
                or m.get("to_user_id") != b["bot"]
            ):
                continue
            if any(
                m.get(k) for k in ("group_id", "room_id", "chatroom_id", "group_name")
            ):
                continue
            mid = m.get("message_id")
            ctx = m.get("context_token")
            text = "\n".join(
                i["text_item"]["text"]
                for i in m.get("item_list", [])
                if i.get("type") == 1 and i.get("text_item", {}).get("text")
            )
            pics = [
                i["image_item"]
                for i in m.get("item_list", [])
                if i.get("type") == 2 and isinstance(i.get("image_item"), dict)
            ][:9]
            files = [
                i["file_item"]
                for i in m.get("item_list", [])
                if i.get("type") == 4 and isinstance(i.get("file_item"), dict)
            ][:9]
            if files and not text:
                text = "[文件]"
            if pics and not text:
                text = "[图片]"
            if mid and text and ctx:
                local_id = uid()
                d.execute(
                    "insert or ignore into inbox values(?,?,?,?,?,?,NULL)",
                    (
                        local_id,
                        b["id"],
                        str(mid),
                        text,
                        s.box.encrypt(ctx.encode()),
                        time.time(),
                    ),
                )
                if d.execute("select changes()").fetchone()[0]:
                    from . import quotes

                    quotes.save(d, local_id, b["id"], m["item_list"])
                    if files:
                        attachments.save(s, d, local_id, files)
                    if pics:
                        media.save(s, d, local_id, pics)
                    elif (
                        len(m.get("item_list", [])) == 1
                        and text.strip().startswith("/")
                        and not any(
                            m["item_list"][0].get(k)
                            for k in ("ref_msg", "quote", "refer_msg")
                        )
                    ):
                        from .commands import capture

                        capture(s, d, b["id"], local_id, text.strip())
        if "get_updates_buf" in batch:
            s.put("cursor:" + b["id"], batch["get_updates_buf"], False)
        s.put("poll_error", None, False)
        s.put("poll", now(), False)

    s.wakeup.set()
    s.command_ready.set()


def listen(s, stop):
    wait = 1
    while not stop.is_set():
        b = s.get("binding")
        if not b or s.get("expired") == b["id"]:
            stop.wait(2)
            continue
        try:
            batch = ilink.request(
                "getupdates", b, get_updates_buf=s.get("cursor:" + b["id"], "", False)
            )
            receive(s, b, batch)
            wait = 1
            stop.wait(0.2)
        except ilink.Expired:
            s.put("expired", b["id"])
        except Exception as error:
            reason = type(error).__name__
            if type(error) is ilink.ProtocolError:
                reason += (
                    ":"
                    + error.args[0]
                    + str([v for v in error.args[1:] if type(v) is int])
                )
            s.put("poll_error", [now(), reason], False)
            stop.wait(wait)
            wait = min(wait * 2, 60)
