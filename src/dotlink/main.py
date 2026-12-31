from fastapi import FastAPI


def app():
    api = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    from .home import routes

    api.include_router(routes())

    @api.get("/health")
    def health():
        return {"ok": True}

    return api


def service(s, public, *, local_port=None):
    from . import auth, rpc, pairing
    from urllib.parse import urlsplit
    from fastapi.responses import Response

    u = urlsplit(public)
    local_host = f"127.0.0.1:{local_port}" if local_port else None
    local = bool(local_host and public == f"http://{local_host}")
    if not local and (
        u.scheme != "https"
        or not u.hostname
        or u.netloc != u.hostname
        or public != "https://" + u.hostname
    ):
        raise ValueError("HTTPS origin required")
    api = app()
    from . import turns

    turns.setup(s)
    s.public = public
    api.state.public = public
    api.state.store = s
    api.state.authorize = auth.access
    api.include_router(auth.router)
    api.include_router(pairing.router)
    api.include_router(rpc.router)

    import time
    from collections import deque

    attempts = deque()

    @api.middleware("http")
    async def secure(r, call_next):
        host = r.headers.get("host")
        # A loopback MCP caller may use the local transport with an HTTPS issuer.
        transport = (
            local_host
            and host == local_host
            and (r.url.path == "/mcp" or r.url.path.startswith("/.well-known/"))
        )
        if (host != u.netloc and not transport) or r.headers.get(
            "origin", public
        ) != public:
            return Response(status_code=403)
        if r.method == "POST" and r.url.path.startswith("/oauth/"):
            current = time.monotonic()
            while attempts and attempts[0] < current - 60:
                attempts.popleft()
            if len(attempts) >= 90:
                return Response(status_code=429)
            attempts.append(current)
        if (
            r.url.path == "/mcp"
            and r.method == "GET"
            and "text/html" in r.headers.get("accept", "")
            and "text/event-stream" not in r.headers.get("accept", "")
        ):
            return Response(
                "DotLink · MCP Streamable HTTP · POST /mcp",
                media_type="text/plain",
                headers={"X-DotLink": "0.1.0"},
            )
        limit = 131072
        if (
            r.url.path == "/mcp"
            and r.method == "POST"
            and r.headers.get("authorization", "").startswith("Bearer ")
        ):
            try:
                if {"wechat.send", "wechat.reply"}.intersection(api.state.authorize(r)):
                    limit = 2900000
            except Exception:
                pass
        if (
            not r.headers.get("content-length", "0").isdigit()
            or int(r.headers.get("content-length", "0")) > limit
        ):
            return Response(status_code=413)
        if r.method == "POST":
            if not r.headers.get("content-length"):
                return Response(status_code=411)
            if len(await r.body()) > limit:
                return Response(status_code=413)
        try:
            out = await call_next(r)
        except (ValueError, KeyError, TypeError, AttributeError):
            return Response(status_code=400)
        out.headers["X-DotLink"] = "0.1.0"
        out.headers["Cache-Control"] = "no-store"
        return out

    return api
