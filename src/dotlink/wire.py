import base64
import hmac
import http.client
import ipaddress
import json
import socket
import ssl
import time
from datetime import datetime, timezone
from urllib.parse import urlsplit


def stamp(t):
    return datetime.fromtimestamp(t, timezone.utc).isoformat().replace("+00:00", "Z")


class CallbackError(Exception):
    pass


def target(url):
    if (
        not isinstance(url, str)
        or len(url) > 2048
        or not url.isascii()
        or any(ord(ch) <= 32 for ch in url)
    ):
        raise ValueError()
    u = urlsplit(url)
    host = u.hostname or ""
    if (
        u.scheme != "https"
        or u.port not in (None, 443)
        or u.username is not None
        or u.fragment
        or not host.endswith((".openai.com", ".chatgpt.com"))
        or not u.path.startswith("/")
    ):
        raise ValueError()
    return u


def send(sub, body, mid):
    u = target(sub["url"])
    raw = json.dumps(body, separators=(",", ":")).encode()
    now = str(int(time.time()))
    key = base64.b64decode(sub["secret"][6:], validate=True)
    sig = hmac.digest(key, (mid + "." + now + ".").encode() + raw, "sha256")
    headers = {
        "Content-Type": "application/json",
        "webhook-id": mid,
        "webhook-timestamp": now,
        "webhook-signature": "v1," + base64.b64encode(sig).decode(),
        "X-MCP-Subscription-Id": sub["id"],
    }
    if sub.get("rotate", 0) > time.time():
        prev = base64.b64decode(sub["previous"][6:], validate=True)
        headers["webhook-signature"] += (
            " v1,"
            + base64.b64encode(
                hmac.digest(prev, (mid + "." + now + ".").encode() + raw, "sha256")
            ).decode()
        )
    conn = http.client.HTTPSConnection(
        u.hostname, timeout=6, context=ssl.create_default_context()
    )

    def pinned(address, timeout, *args):
        ips = [
            ipaddress.ip_address(r[4][0])
            for r in socket.getaddrinfo(
                u.hostname, 443, socket.AF_INET, socket.SOCK_STREAM
            )
        ]
        if not ips or any(not a.is_global or a.is_multicast for a in ips):
            raise CallbackError()
        return socket.create_connection((str(ips[0]), 443), timeout)

    conn._create_connection = pinned
    try:
        conn.request("POST", u.path + ("?" + u.query if u.query else ""), raw, headers)
        r = conn.getresponse()
        if "challenge" not in body:
            import logging

            logging.getLogger("uvicorn.error").info(
                "DotLink webhook sent_at=%s http=%d content_length=%s",
                now,
                r.status,
                getattr(r, "length", None),
            )
        if not 200 <= r.status < 300:
            err = CallbackError()
            err.status = r.status
            raise err
        return r.read(4096) if "challenge" in body else r.status
    except (OSError, http.client.HTTPException) as e:
        raise CallbackError() from e
    finally:
        conn.close()
