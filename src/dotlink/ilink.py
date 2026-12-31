import base64
import secrets

import httpx

BASE = "https://ilinkai.weixin.qq.com"


class ProtocolError(Exception):
    pass


class Expired(ProtocolError):
    pass


def base(value):
    from urllib.parse import urlsplit

    u = urlsplit(value)
    if (
        u.scheme != "https"
        or u.netloc != u.hostname
        or not u.hostname
        or not (
            u.hostname == "ilinkai.weixin.qq.com"
            or (
                u.hostname.startswith("ilinkai")
                and u.hostname.endswith(".weixin.qq.com")
                and all(
                    c in "abcdefghijklmnopqrstuvwxyz0123456789.-" for c in u.hostname
                )
            )
        )
        or u.path not in ("", "/")
        or u.query
        or u.fragment
    ):
        raise ProtocolError("unverified iLink endpoint")
    return value.rstrip("/")


def request(route, binding=None, params=None, endpoint=BASE, **data):
    url = base(binding["base"] if binding else endpoint) + "/ilink/bot/" + route
    with httpx.Client(
        headers={
            "iLink-App-Id": "bot",
            "iLink-App-ClientVersion": str(0x02040A),
            "User-Agent": "DotLink/0.1.0",
        },
        timeout=4 if route in ("getconfig", "sendtyping") else 45,
        follow_redirects=False,
        trust_env=False,
    ) as client:
        if binding:
            headers = {
                "AuthorizationType": "ilink_bot_token",
                "Authorization": "Bearer " + binding["token"],
                "X-WECHAT-UIN": base64.b64encode(
                    str(secrets.randbits(32)).encode()
                ).decode(),
            }
            res = client.post(
                url,
                json={
                    **data,
                    "base_info": {
                        "channel_version": "2.4.10",
                        "bot_agent": "DotLink/0.1.0",
                    },
                },
                headers=headers,
            )
        elif route == "get_bot_qrcode":
            res = client.post(
                url,
                params=params,
                json={"local_token_list": []},
                headers={
                    "AuthorizationType": "ilink_bot_token",
                    "X-WECHAT-UIN": base64.b64encode(
                        str(secrets.randbits(32)).encode()
                    ).decode(),
                },
            )
        else:
            res = client.get(url, params=params)
        if res.status_code in (401, 403):
            raise Expired()
        res.raise_for_status()
        obj = res.json()
        if -14 in (obj.get("ret"), obj.get("errcode")):
            raise Expired()
        if obj.get("ret", 0) != 0 or obj.get("errcode", 0) != 0:
            raise ProtocolError("iLink rejected", obj.get("ret"), obj.get("errcode"))
        if binding and "ret" not in obj:
            if obj.get("errmsg"):
                raise ProtocolError("error response")
            if route == "getupdates" and (
                isinstance(obj.get("get_updates_buf"), str)
                or isinstance(obj.get("msgs"), list)
                or isinstance(obj.get("longpolling_timeout_ms"), int)
            ):
                return obj
            if route == "sendmessage" and obj.get("message_id"):
                return obj
            if route == "sendtyping" or (
                route == "getconfig" and obj.get("typing_ticket")
            ):
                return obj
            if route == "getuploadurl" and (
                obj.get("upload_param") or obj.get("upload_full_url")
            ):
                return obj
            raise ProtocolError("missing ret")
        return obj


def credentials(r):
    from .store import uid

    b = dict(
        id=uid(),
        base=base(r.get("baseurl") or BASE),
        token=r["bot_token"],
        owner=r["ilink_user_id"],
        bot=r["ilink_bot_id"],
    )
    if not all(b.values()):
        raise ProtocolError()
    return b


def login(s, show=None):
    import time

    import qrcode

    if s.get("binding"):
        raise ValueError("logout first")

    def display(text):
        qr = qrcode.QRCode()
        qr.add_data(text)
        qr.print_ascii(invert=True, tty=False)

    for _ in range(3):
        q = request("get_bot_qrcode", params={"bot_type": "3"})
        (show or display)(q["qrcode_img_content"])
        params = {"qrcode": q["qrcode"]}
        endpoint = BASE
        until = time.monotonic() + 180
        while time.monotonic() < until:
            try:
                r = request("get_qrcode_status", params=params, endpoint=endpoint)
            except httpx.ReadTimeout:
                continue
            state = r["status"]
            if state == "expired":
                break
            if state == "need_verifycode":
                from getpass import getpass

                code = getpass("请输入微信显示的配对数字：")
                if not code.isdecimal():
                    raise ProtocolError()
                params["verify_code"] = code
                continue
            if state == "scaned_but_redirect":
                endpoint = base("https://" + r["redirect_host"])
                continue
            if state == "scaned":
                params.pop("verify_code", None)
            if state == "confirmed":
                b = credentials(r)
                with s.tx():
                    if s.get("binding"):
                        raise ValueError("already bound")
                    s.put("binding", b)
                return
            if state not in ("wait", "scaned", "scanned"):
                raise ProtocolError("additional verification required")
            time.sleep(1)
    raise Expired()


def logout(s):
    with s.tx():
        s.put("binding", None)
