from .chunks import split_text
from . import ilink
from .store import uid, now


def setup(s):
    with s.tx() as d:
        d.execute(
            "create table if not exists sent_times(reply text primary key,at real)"
        )
        d.execute(
            "create table if not exists replies(id text unique,turn text primary key,req text unique,body text,state text,at integer)"
        )
        d.execute(
            "create table if not exists parts(id text primary key,reply text,state text)"
        )


def send(s, turn, req, text, b, msg):
    if not text.strip() or len(text) > 12000:
        raise ValueError("text")
    rid = uid()
    chunks = split_text(text)
    ids = [uid() for _ in chunks]
    with s.tx() as d:
        if s.get("binding") != b or msg["bid"] != b["id"]:
            raise ValueError()
        old = d.execute(
            "select * from replies where turn=? or req=?", (turn, req)
        ).fetchone()
        if old:
            if (old["turn"], old["req"], old["body"]) != (turn, req, text):
                raise ValueError("conflict")
            return dict(reply_id=old["id"], status=old["state"], duplicate=True)
        d.execute(
            "insert into replies values(?,?,?,?,'replying',?)",
            (rid, turn, req, text, now()),
        )
        d.executemany(
            "insert into parts values(?,?,'pending')", [(i, rid) for i in ids]
        )
    state = "accepted_by_ilink"
    for cid, part in zip(ids, chunks, strict=True):
        try:
            if b != s.get("binding"):
                raise ValueError()
            ilink.request(
                "sendmessage",
                b,
                msg=dict(
                    from_user_id="",
                    to_user_id=b["owner"],
                    client_id=cid,
                    message_type=2,
                    message_state=2,
                    context_token=s.box.decrypt(msg["ctx"]).decode(),
                    item_list=[dict(type=1, text_item=dict(text=part))],
                ),
            )
        except Exception:
            state = "uncertain"
        with s.tx() as d:
            d.execute("update parts set state=? where id=?", (state, cid))
        if state == "uncertain":
            break
    with s.tx() as d:
        d.execute("update replies set state=? where id=?", (state, rid))
        if state == "accepted_by_ilink":
            import time

            d.execute("insert into sent_times values(?,?)", (rid, time.time()))
    return dict(reply_id=rid, status=state, duplicate=False)
