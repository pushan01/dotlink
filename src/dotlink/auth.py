import hashlib
import hmac
import re
import html
from urllib.parse import urlencode, parse_qsl, urlsplit
from fastapi import APIRouter, Request, HTTPException
from fastapi.responses import HTMLResponse, RedirectResponse
from .store import uid, now

router = APIRouter()
SCOPES = "wechat.read wechat.reply wechat.send events.subscribe service.status"


def digest(x):
    return hashlib.sha256(x.encode()).hexdigest()


def check(ok):
    if not ok:
        raise HTTPException(400, "invalid_request")


def site(r):
    return r.app.state.public


def store(r):
    return r.app.state.store


def form(data):
    a = parse_qsl(data.decode(), keep_blank_values=True, max_num_fields=32)
    check(len(a) == len(dict(a)))
    return dict(a)


@router.get("/.well-known/oauth-protected-resource/mcp")
@router.get("/.well-known/oauth-protected-resource")
def protected(request: Request):
    u = site(request)
    return dict(
        resource=u + "/mcp", authorization_servers=[u], scopes_supported=SCOPES.split()
    )


@router.get("/.well-known/oauth-authorization-server")
def metadata(request: Request):
    u = site(request)
    return dict(
        issuer=u,
        authorization_endpoint=u + "/oauth/authorize",
        token_endpoint=u + "/oauth/token",
        registration_endpoint=u + "/oauth/register",
        revocation_endpoint=u + "/oauth/revoke",
        scopes_supported=SCOPES.split(),
        response_types_supported=["code"],
        grant_types_supported=["authorization_code", "refresh_token"],
        code_challenge_methods_supported=["S256"],
        token_endpoint_auth_methods_supported=["none"],
    )


@router.post("/oauth/register", status_code=201)
async def register(request: Request):
    a = await request.json()
    urls = a.get("redirect_uris", [])
    check(0 < len(urls) <= 8 and a.get("token_endpoint_auth_method", "none") == "none")
    for url in urls:
        u = urlsplit(url)
        check(
            u.scheme == "https"
            and u.netloc in ("chatgpt.com", "chat.openai.com", "platform.openai.com")
            and not u.query
            and not u.fragment
            and re.fullmatch(r"/[a-zA-Z0-9/_-]+", u.path)
        )
    cid = uid()
    store(request).put("client:" + cid, urls)
    return dict(
        client_id=cid,
        redirect_uris=urls,
        token_endpoint_auth_method="none",
        grant_types=["authorization_code", "refresh_token"],
        response_types=["code"],
    )


def consent_page(request, p, nonce, scopes, error=False):
    target = urlsplit(p["redirect_uri"])
    origin = "https://" + target.netloc
    notice = (
        '<p role="alert">本机授权码不正确，请使用最近一次生成的授权码重试。</p>'
        if error
        else ""
    )
    return HTMLResponse(
        f"""<!doctype html><meta charset=utf-8><title>DotLink</title><h2>授权本人微信连接</h2>{notice}<p>{html.escape(site(request))} → {html.escape(p["redirect_uri"])}</p><p>客户端 {html.escape(p["client_id"])}</p><p>{html.escape(scopes)}</p>{"<p>允许主动向本人微信发送文字，无需先收到消息。</p>" if "wechat.send" in scopes.split() else ""}<form action="/oauth/authorize" method=post><input type=hidden name=nonce value="{nonce}"><label>本机授权码 <input type=password name=key autocomplete=off></label><button name=choice value=yes>允许</button><button name=choice value=no>拒绝</button></form>""",
        status_code=401 if error else 200,
        headers={
            "Content-Security-Policy": f"default-src 'none'; form-action 'self' {origin}; frame-ancestors 'none'",
            "Referrer-Policy": "strict-origin",
        },
    )


@router.api_route("/oauth/authorize", methods=["GET", "POST"])
async def authorize(request: Request):
    s = store(request)
    if request.method == "GET":
        p = form(request.scope["query_string"])
        check(
            p.get("response_type") == "code"
            and p.get("code_challenge_method") == "S256"
            and re.fullmatch("[A-Za-z0-9_-]{43}", p.get("code_challenge", ""))
        )
        check(p.get("redirect_uri") in s.get("client:" + p.get("client_id", ""), []))
        check(p.get("resource", site(request) + "/mcp") == site(request) + "/mcp")
        scopes = p.get("scope") or SCOPES
        check(set(scopes.split()) <= set(SCOPES.split()))
        nonce = uid()
        s.put("consent:" + nonce, dict(p=p, scope=scopes, until=now() + 300))
        return consent_page(request, p, nonce, scopes)
    a = form(await request.body())
    k = "consent:" + a.get("nonce", "")
    with s.tx():
        v = s.get(k)
        if not v or v["until"] <= now():
            return HTMLResponse(
                "<!doctype html><meta charset=utf-8><title>DotLink</title><h2>本次授权已使用或已过期</h2><p>请关闭此页，回到 ChatGPT 查看连接状态。如未连接，请重新发起授权，不要刷新旧页面。</p>",
                status_code=400,
            )
        p = v["p"]
        out = {"state": p.get("state", "")}
        if a.get("choice") == "yes":
            if not hmac.compare_digest(
                digest(a.get("key", "").strip()), s.get("admin", "")
            ):
                return consent_page(request, p, a["nonce"], v["scope"], True)
            code = uid()
            s.put("code:" + digest(code), dict(p=p, scope=v["scope"], until=now() + 90))
            out["code"] = code
        else:
            out["error"] = "access_denied"
        s.put(k, None)
    return RedirectResponse(p["redirect_uri"] + "?" + urlencode(out), 303)


def issue_grant(s, gid, until):
    # Only called after local consent and successful code exchange.
    owner = s.get("owner_id")
    if not owner or s.get("grant_owner:" + gid) is not None:
        raise PermissionError()
    s.put("grant_owner:" + gid, owner)
    s.put("grant:" + gid, until)


def active(s, gid):
    return gid and s.get("grant:" + gid, 0) > now()


@router.post("/oauth/token")
async def token(request: Request):
    import base64

    s = store(request)
    a = form(await request.body())
    refresh = a.get("grant_type") == "refresh_token"
    check(refresh or a.get("grant_type") == "authorization_code")
    key = ("refresh:" if refresh else "code:") + digest(
        a.get("refresh_token" if refresh else "code", "")
    )
    with s.tx():
        v = s.get(key)
        check(v and v["until"] > now() and v["p"]["client_id"] == a.get("client_id"))
        check(a.get("resource", site(request) + "/mcp") == site(request) + "/mcp")
        if refresh:
            check(active(s, v["gid"]))
        else:
            p = v["p"]
            verifier = a.get("code_verifier", "")
            check(
                p["redirect_uri"] == a.get("redirect_uri")
                and re.fullmatch("[A-Za-z0-9._~-]{43,128}", verifier)
            )
            check(
                hmac.compare_digest(
                    p["code_challenge"],
                    base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
                    .decode()
                    .rstrip("="),
                )
            )
            v.update(gid=uid(), until=now() + 2592000)
            issue_grant(s, v["gid"], v["until"])
        s.put(key, None)
        at, rt = uid(), uid()
        lifetime = min(3600, v["until"] - now())
        s.put("access:" + digest(at), dict(v, until=now() + lifetime))
        s.put("refresh:" + digest(rt), v)
        return dict(
            access_token=at,
            refresh_token=rt,
            expires_in=lifetime,
            token_type="Bearer",
            scope=v["scope"],
        )


@router.post("/oauth/revoke")
async def revoke(request: Request):
    s = store(request)
    a = form(await request.body())
    with s.tx():
        for prefix in ("access:", "refresh:"):
            v = s.get(prefix + digest(a.get("token", "")))
            if v:
                s.put("grant:" + v["gid"], 0)
    return {}


def access(r):
    s = store(r)
    h = r.headers.get("authorization", "")
    v = s.get("access:" + digest(h[7:])) if h.startswith("Bearer ") else None
    if not v or v["until"] <= now() or not active(s, v["gid"]):
        raise HTTPException(
            401,
            headers={
                "WWW-Authenticate": 'Bearer resource_metadata="'
                + site(r)
                + '/.well-known/oauth-protected-resource/mcp"'
            },
        )
    return set(v["scope"].split() + ["gid:" + v["gid"]])
