import hmac
import time
from collections import deque
from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from .auth import form, digest
from .store import uid
from . import bootstrap

COOKIE = "__Host-dotlink"
TTL = 8 * 3600
REMEMBER = 30 * 86400
STYLE = """<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>DotLink · 微点</title>
<style>body{background:#f4f7f5;color:#142e29;font:16px/1.7 system-ui;margin:13vh auto;padding:0 6%;max-width:450px}h1{font-size:2.4em;letter-spacing:-1px}a,small{color:#14664f}input,button{display:block;width:100%;box-sizing:border-box;padding:13px;border:1px solid #bacdc6;border-radius:8px;font:inherit;margin:10px 0 20px}button{background:#14664f;color:white;cursor:pointer}p[role]{color:#a32b20}.remember{display:flex;align-items:center;gap:9px;font-size:15px}.remember input{width:18px;height:18px;margin:0;accent-color:#14664f}</style>"""
HEADERS = {
    "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'",
    "Referrer-Policy": "strict-origin",
    "Cache-Control": "no-store",
}


def cookie_name(request):
    return (
        COOKIE if request.app.state.public.startswith("https://") else "dotlink-local"
    )


def update_sessions(request, *, new=None, logout=False):
    store = request.app.state.store
    sid = digest(request.cookies.get(cookie_name(request), ""))
    with store.lock:
        sessions = store.get("web_sessions", {})
        admin = store.get("admin")
        live = {
            k: v
            for k, v in sessions.items()
            if v[0] > time.time() and v[1] == admin and admin
        }
        if logout or new is not None:
            live.pop(sid, None)
            if new:
                token, ttl, verified = new
                if verified != admin:
                    return None
                while len(live) >= 16:
                    live.pop(next(iter(live)))
                live[digest(token)] = [time.time() + ttl, admin]
        if live != sessions:
            store.put("web_sessions", live)
        return sid if sid in live else None


def routes():
    router = APIRouter()
    failures = deque()

    def page(error=False):
        notice = '<p role="alert">授权码无效，请重新输入。</p>' if error else ""
        return HTMLResponse(
            STYLE
            + f"""<h1>DotLink · 微点</h1><form method="post" action="/login"><label>管理员授权码<input type="password" name="key" autocomplete="current-password" required maxlength="128" autofocus></label>{notice}<label class="remember"><input type="checkbox" name="remember" value="yes">记住这台设备 30 天</label><small>仅在私人设备上勾选，默认保持登录 8 小时。</small><button>登录</button></form></html>""",
            status_code=401 if error else 200,
            headers=HEADERS,
        )

    @router.get("/login")
    async def login(request: Request):
        if bootstrap.available(request.app.state.store):
            return HTMLResponse(STYLE + bootstrap.FORM, headers=HEADERS)
        return page()

    @router.post("/setup")
    async def setup(request: Request):
        if request.headers.get("origin") != request.app.state.public:
            return Response(status_code=403)
        fields = form(await request.body())
        now = time.monotonic()
        while failures and now - failures[0] >= 60:
            failures.popleft()
        if len(failures) >= 10:
            return Response(status_code=429, headers={"Retry-After": "60"})
        if not bootstrap.initialize(request.app.state.store, fields):
            failures.append(now)
            return HTMLResponse(
                STYLE
                + '<p role="alert">初始化不可用或输入有误，请检查初始化码、授权码及确认值。</p><a href="/login">返回登录</a></html>',
                status_code=403,
                headers=HEADERS,
            )
        return RedirectResponse("/login", 303)

    @router.post("/login")
    async def verify(request: Request):
        if request.headers.get("origin") != request.app.state.public:
            return Response(status_code=403)
        now = time.monotonic()
        while failures and now - failures[0] >= 60:
            failures.popleft()
        if len(failures) >= 10:
            return Response("请稍后再试", 429, headers={"Retry-After": "60"})
        fields = form(await request.body())
        key = fields.get("key", "")
        admin = request.app.state.store.get("admin")
        if not admin or not key or not hmac.compare_digest(digest(key), admin):
            failures.append(now)
            return page(True)
        token = uid()
        ttl = REMEMBER if fields.get("remember") == "yes" else TTL
        update_sessions(request, new=(token, ttl, admin))
        response = RedirectResponse("/", 303)
        response.set_cookie(
            cookie_name(request),
            token,
            max_age=ttl,
            secure=cookie_name(request) == COOKIE,
            httponly=True,
            samesite="strict",
        )
        return response

    @router.post("/logout")
    async def logout(request: Request):
        if request.headers.get("origin") != request.app.state.public:
            return Response(status_code=403)
        update_sessions(request, logout=True)
        response = RedirectResponse("/login", 303)
        response.delete_cookie(
            cookie_name(request),
            secure=cookie_name(request) == COOKIE,
            httponly=True,
            samesite="strict",
        )
        return response

    from . import admin

    router.include_router(admin.routes())
    return router
