"""Best-effort, owner-only indication outside the event and receive loops."""

import logging
import time
from . import ilink
from .store import now


def active(s, b):
    if not b or s.get("expired") == b["id"]:
        return None
    with s.lock:
        return s.db.execute(
            """select t.id,i.ctx from turns t join inbox i on i.turn=t.id and i.bid=t.bid
            where t.bid=? and t.state='processing' and t.lease>?
            order by i.rowid desc limit 1""",
            (b["id"], now()),
        ).fetchone()


class Indicator:
    def __init__(self):
        self.key = None
        self.ticket = None
        self.due = 0

    def tick(self, s):
        b = s.get("binding")
        row = active(s, b)
        key = (b["id"],) if row else None
        if key != self.key:
            old, ticket = self.key, self.ticket
            self.key, self.ticket, self.due = key, None, 0
            if (
                ticket
                and old
                and b
                and old[0] == b["id"]
                and s.get("binding") == b
                and s.get("expired") != b["id"]
            ):
                ilink.request(
                    "sendtyping",
                    b,
                    ilink_user_id=b["owner"],
                    typing_ticket=ticket,
                    status=2,
                )
        if not row or time.monotonic() < self.due:
            return
        self.due = time.monotonic() + 15
        if not self.ticket:
            cfg = ilink.request(
                "getconfig",
                b,
                ilink_user_id=b["owner"],
                context_token=s.box.decrypt(row["ctx"]).decode(),
            )
            ticket = cfg.get("typing_ticket")
            if not isinstance(ticket, str) or not ticket:
                return
            self.ticket = ticket
        latest = active(s, b)
        if latest and latest["id"] == row["id"] and s.get("binding") == b:
            ilink.request(
                "sendtyping",
                b,
                ilink_user_id=b["owner"],
                typing_ticket=self.ticket,
                status=1,
            )
            self.due = time.monotonic() + 5


def listen(s, stop):
    indicator = Indicator()
    while not stop.wait(1):
        try:
            indicator.tick(s)
        except Exception as err:
            indicator.ticket = None
            logging.warning("typing %s", type(err).__name__)
