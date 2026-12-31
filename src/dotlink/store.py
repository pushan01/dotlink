import json
import os
import secrets
import sqlite3
import threading
import time
from contextlib import contextmanager

from . import persistence


def uid():
    return secrets.token_urlsafe(24)


def now():
    return int(time.time())


class Store:
    def __init__(self, path=None):
        self.lock = threading.RLock()
        self.wakeup = threading.Event()
        self.command_ready = threading.Event()
        self.send_lock = threading.RLock()
        self.max_active = int(os.getenv("DOTLINK_MAX_ACTIVE_TURNS", "3"))
        if not 1 <= self.max_active <= 5:
            raise ValueError("DOTLINK_MAX_ACTIVE_TURNS must be 1..5")
        self.root, self.box, self.external_key, self.mount = persistence.prepare(path)
        self.db = sqlite3.connect(
            self.root / "messages.sqlite", check_same_thread=False, isolation_level=None
        )
        self.db.row_factory = sqlite3.Row
        self.db.execute("attach ? as access", (str(self.root / "access.sqlite"),))
        for schema in ("main", "access"):
            self.db.execute(f"pragma {schema}.journal_mode=WAL")
            with self.tx() as d:
                if d.execute(f"pragma {schema}.user_version").fetchone()[0] > 1:
                    raise RuntimeError("newer schema")
                d.execute(
                    f"create table if not exists {schema}.kv(k text primary key,v blob)"
                )
                d.execute(f"pragma {schema}.user_version=1")
        # One-time migration of locally approved grants in the single-owner store.
        with self.tx() as d:
            if self.get("owner_id") is None:
                owner = uid()
                keys = d.execute(
                    "select k from access.kv where k glob 'grant:*'"
                ).fetchall()
                for (key,) in keys:
                    link = "grant_owner:" + key[6:]
                    if self.get(key, 0) > now() and self.get(link) is None:
                        self.put(link, owner)
                self.put("owner_id", owner)
        from .preferences import parse

        self.start_limit = self.max_active
        self.options = self.get("preferences", parse(self), False)
        self.max_active = self.options["max_active"]

    @contextmanager
    def tx(self):
        with self.lock:
            self.db.execute("begin immediate")
            try:
                yield self.db
                self.db.execute("commit")
            except BaseException:
                self.db.rollback()
                raise

    def get(self, k, default=None, private=True):
        with self.lock:
            row = self.db.execute(
                "select v from " + ("access" if private else "main") + ".kv where k=?",
                (k,),
            ).fetchone()
            return (
                json.loads(self.box.decrypt(row[0]) if private else row[0])
                if row
                else default
            )

    def put(self, k, v, private=True):
        data = json.dumps(v).encode()
        with self.lock:
            self.db.execute(
                "insert or replace into "
                + ("access" if private else "main")
                + ".kv values(?,?)",
                (k, self.box.encrypt(data) if private else data),
            )
