import base64
import io
import json
from urllib.parse import urlencode
import httpx
from PIL import Image, ImageOps
from cryptography.hazmat.primitives import padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from .store import uid, now

CDN = "https://novac2c.cdn.weixin.qq.com/c2c"
MAX = 8 * 1024 * 1024


def endpoint(full, action, param, **extra):
    base = CDN + "/" + action
    if param:
        return base + "?" + urlencode(dict(encrypted_query_param=param, **extra))
    if not full or not full.startswith(base + "?") or len(full) > 16384:
        raise ValueError("unsupported CDN")
    return full


def fetch(url):
    with httpx.stream(
        "GET",
        url,
        timeout=6,
        trust_env=False,
        follow_redirects=False,
        headers={"Accept-Encoding": "identity"},
    ) as r:
        r.raise_for_status()
        data = bytearray()
        for block in r.iter_raw(65536):
            if len(data) + len(block) > MAX + 16:
                raise ValueError("size")
            data.extend(block)
        return bytes(data)


def normalize(raw):
    if len(raw) > MAX:
        raise ValueError("size")
    with Image.open(io.BytesIO(raw), formats=["PNG", "JPEG", "WEBP"]) as im:
        if im.width * im.height > 16000000 or getattr(im, "is_animated", False):
            raise ValueError("image")
        im.thumbnail((1600, 1600))
        rgb = ImageOps.exif_transpose(im).convert("RGB")
        for quality in (88, 72, 50):
            out = io.BytesIO()
            rgb.save(out, "JPEG", quality=quality)
            if out.tell() <= 900000:
                return out.getvalue()
        raise ValueError("preview")


def download(img, *, document=False):
    m = img["media"]
    raw = fetch(endpoint(m.get("full_url"), "download", m.get("encrypt_query_param")))
    if img.get("aeskey") or m.get("aes_key"):
        key = (
            bytes.fromhex(img["aeskey"])
            if img.get("aeskey")
            else base64.b64decode(m["aes_key"], validate=True)
        )
        if len(key) == 32:
            key = bytes.fromhex(key.decode())
        if len(key) != 16:
            raise ValueError("key")
        dec = Cipher(algorithms.AES(key), modes.ECB()).decryptor()
        pad = padding.PKCS7(128).unpadder()
        raw = pad.update(dec.update(raw) + dec.finalize()) + pad.finalize()
    return raw if document else normalize(raw)


def save(s, d, mid, images):
    for img in images:
        d.execute(
            "insert into pictures values(?,?,?,?)",
            (uid(), mid, s.box.encrypt(json.dumps(img).encode()), now()),
        )


def read(s, t, g, picture, *, original=False):
    from .attachment_index import lookup

    before = lookup(s, g, t, picture, "image")
    item = json.loads(s.box.decrypt(before[1]))
    mime = "image/jpeg"
    if original:
        raw = download(item, document=True)
        if len(raw) > MAX:
            raise ValueError("size")
        with Image.open(io.BytesIO(raw), formats=["PNG", "JPEG", "WEBP"]) as im:
            if im.width * im.height > 16000000 or getattr(im, "is_animated", False):
                raise ValueError("image")
            mime = Image.MIME[im.format]
            im.verify()
    else:
        raw = download(item)
    if before != lookup(s, g, t, picture, "image"):
        raise PermissionError()
    return dict(type="image", mimeType=mime, data=base64.b64encode(raw).decode())


def upload(b, raw, filename=None):
    import hashlib
    import secrets
    from . import ilink

    key = secrets.token_bytes(16)
    filekey = secrets.token_hex(16)
    pad = padding.PKCS7(128).padder()
    enc = Cipher(algorithms.AES(key), modes.ECB()).encryptor()
    ciphertext = enc.update(pad.update(raw) + pad.finalize()) + enc.finalize()
    cfg = ilink.request(
        "getuploadurl",
        b,
        filekey=filekey,
        media_type=3 if filename else 1,
        to_user_id=b["owner"],
        rawsize=len(raw),
        rawfilemd5=hashlib.md5(raw, usedforsecurity=False).hexdigest(),
        filesize=len(ciphertext),
        no_need_thumb=True,
        aeskey=key.hex(),
    )
    url = endpoint(
        cfg.get("upload_full_url"), "upload", cfg.get("upload_param"), filekey=filekey
    )
    with httpx.stream(
        "POST",
        url,
        content=ciphertext,
        headers={"Content-Type": "application/octet-stream"},
        trust_env=False,
        follow_redirects=False,
        timeout=12,
    ) as response:
        response.raise_for_status()
        param = response.headers["x-encrypted-param"]
        if not param or len(param) > 16384:
            raise ValueError("cdn")
    if filename:
        return dict(
            type=4,
            file_item=dict(
                file_name=filename,
                len=str(len(raw)),
                media=dict(
                    encrypt_query_param=param,
                    aes_key=base64.b64encode(key.hex().encode()).decode(),
                    encrypt_type=1,
                ),
            ),
        )
    return dict(
        type=2,
        image_item=dict(
            mid_size=len(ciphertext),
            media=dict(
                encrypt_query_param=param,
                aes_key=base64.b64encode(key.hex().encode()).decode(),
                encrypt_type=1,
            ),
        ),
    )


def send(s, a, g, *, reply=None):
    from . import outbound

    binding = s.get("binding")
    if not binding:
        return dict(status="not_bound")
    if set(a) == {"image_base64", "request_id"}:
        raw = normalize(base64.b64decode(a["image_base64"], validate=True))
    elif "attachment_id" in a and set(a) <= {"turn_id", "attachment_id", "request_id"}:
        raw = base64.b64decode(read(s, a.get("turn_id"), g, a["attachment_id"])["data"])
    else:
        raise ValueError("provide one image source")
    return outbound.send(
        s, "[image]", a["request_id"], image=raw, expected=binding, reply=reply
    )
