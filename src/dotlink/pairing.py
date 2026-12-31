"""Short-lived QR exchange. Only the authenticated initiating browser can advance it."""

import base64
import io
import time
import httpx
import qrcode
from fastapi import APIRouter, HTTPException, Request
from starlette.concurrency import run_in_threadpool
from . import auth, home, ilink
from .store import uid

router = APIRouter()


def png(value):
    buf = io.BytesIO()
    qrcode.make(value, box_size=6, border=4).save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode()


def exchange(request, sid, f):
    s = request.app.state.store
    op = f.get("op")
    with s.lock:
        old = s.get("binding")
        flow = getattr(s, "pairing", None)
        if old and s.get("expired") != old["id"]:
            raise HTTPException(409)
        if op == "start":
            if flow and flow["until"] > time.monotonic() and flow["sid"] != sid:
                raise HTTPException(409)
            if time.monotonic() < getattr(s, "next_pair", 0):
                raise HTTPException(429)
            s.next_pair = time.monotonic() + 5
            flow = s.pairing = dict(
                sid=sid, id=uid(), until=time.monotonic() + 180, endpoint=ilink.BASE
            )
        elif not flow or flow["sid"] != sid or f.get("id") != flow["id"]:
            raise HTTPException(403)
        elif op == "cancel":
            s.pairing = None
            return dict(status="cancelled")
        elif flow["until"] <= time.monotonic():
            s.pairing = None
            return dict(status="expired")
        elif op != "poll" or flow.get("busy") or "qr" not in flow:
            raise HTTPException(409)
        code = f.get("code", "")
        if code and (
            not flow.get("verify")
            or not code.isascii()
            or not code.isdigit()
            or len(code) > 12
        ):
            raise HTTPException(400)
        if flow.get("verify") and not code:
            return dict(status="need_verifycode")
        flow["busy"] = True
    try:
        if op == "start":
            q = ilink.request("get_bot_qrcode", params={"bot_type": "3"})
            image = png(q["qrcode_img_content"])
        else:
            params = dict(qrcode=flow["qr"])
            if code:
                params["verify_code"] = code
            try:
                q = ilink.request(
                    "get_qrcode_status", params=params, endpoint=flow["endpoint"]
                )
            except httpx.ReadTimeout:
                q = dict(status="wait")
        with s.lock:
            if (
                s.pairing is not flow
                or home.update_sessions(request) != sid
                or s.get("binding") != old
            ):
                raise HTTPException(409)
            if flow["until"] <= time.monotonic():
                s.pairing = None
                return dict(status="expired")
            if op == "start":
                flow["qr"] = q["qrcode"]
                return dict(status="wait", id=flow["id"], image=image)
            state = q["status"]
            flow["verify"] = state == "need_verifycode"
            if state == "scaned_but_redirect":
                flow["endpoint"] = ilink.base("https://" + q["redirect_host"])
                state = "scaned"
            if state == "confirmed":
                s.pairing = None
                b = ilink.credentials(q)
                if old:
                    if (b["owner"], b["bot"]) != (old["owner"], old["bot"]):
                        return dict(status="different")
                    b["id"] = old["id"]
                with s.tx():
                    if s.get("binding") != old or (
                        old and s.get("expired") != old["id"]
                    ):
                        raise HTTPException(409)
                    s.put("binding", b)
                    s.put("expired", None)
                    s.put("poll", 0, False)
                    s.put("poll_error", None, False)
                s.wakeup.set()
            elif state == "expired":
                s.pairing = None
            elif state not in ("wait", "scaned", "scanned", "need_verifycode"):
                raise ilink.ProtocolError()
            return dict(status=state)
    except HTTPException:
        raise
    except Exception:
        with s.lock:
            if s.pairing is flow:
                s.pairing = None
        return dict(status="error")
    finally:
        with s.lock:
            flow["busy"] = False


@router.post("/wechat/pair")
async def pair(request: Request):
    if request.headers.get("origin") != request.app.state.public:
        raise HTTPException(403)
    sid = home.update_sessions(request)
    fields = auth.form(await request.body())
    if not sid or fields.get("csrf") != auth.digest("csrf" + sid):
        raise HTTPException(403)
    return await run_in_threadpool(exchange, request, sid, fields)
