"""Encrypted references only. Never interpret filenames as paths."""

import base64
import hashlib
import json
from . import media, attachment_index
from .store import uid, now

DIRECT = 2 * 1024 * 1024
TYPES = {
    "doc": "application/msword",
    "xls": "application/vnd.ms-excel",
    "ppt": "application/vnd.ms-powerpoint",
    "pdf": "application/pdf",
    "txt": "text/plain",
    "csv": "text/csv",
    "md": "text/markdown",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
}


def filename(name):
    if (
        not isinstance(name, str)
        or not name.strip(" .")
        or len(name.encode()) > 240
        or not name.isprintable()
        or any(c in name for c in "/\\:")
    ):
        raise ValueError("invalid filename")
    return name.strip()


def size(item):
    n = str(item.get("len", ""))
    return int(n) if n.isascii() and n.isdigit() and len(n) <= 16 else None


def save(s, d, mid, items):
    for item in items:
        try:
            name = filename(item.get("file_name"))
        except ValueError:
            name = "attachment.bin"
        ref = dict(
            file_name=name, len=size(item), media=item.get("media"), md5=item.get("md5")
        )
        d.execute(
            "insert into attachments values(?,?,?,?)",
            (uid(), mid, s.box.encrypt(json.dumps(ref).encode()), now()),
        )


def listing(s, d, t):
    result = []
    for i, mid, ref in d.execute(
        "select a.id,a.mid,a.ref from attachments a join inbox i on i.id=a.mid where i.turn=? order by a.rowid",
        (t,),
    ):
        item = json.loads(s.box.decrypt(ref))
        result.append(
            dict(
                file_id=i,
                attachment_id=i,
                message_id=mid,
                filename=item["file_name"],
                size=item["len"],
                too_large=(item["len"] or 0) > media.MAX,
            )
        )
    return result


def source(s, a, g):
    def check():
        return attachment_index.lookup(s, g, a.get("turn_id"), a["file_id"], "file")

    before = check()
    item = json.loads(s.box.decrypt(before[1]))
    n = item["len"]
    if n is not None and not 0 < n <= media.MAX:
        raise ValueError("size")
    raw = media.download(item, document=True)
    if not 0 < len(raw) <= media.MAX or n is not None and len(raw) != n:
        raise ValueError("length")
    if (
        item["md5"]
        and hashlib.md5(raw, usedforsecurity=False).hexdigest()
        != str(item["md5"]).lower()
    ):
        raise ValueError("checksum")
    if before != check():
        raise PermissionError()
    return item["file_name"], raw


def read(s, a, g):
    name, raw = source(s, a, g)
    mime = TYPES.get(name.rsplit(".", 1)[-1].lower(), "application/octet-stream")
    resource = dict(uri="dotlink://files/" + a["file_id"], mimeType=mime)
    if mime.startswith("text/") and len(raw) <= 64000:
        try:
            resource["text"] = raw.decode("utf-8")
        except UnicodeDecodeError:
            pass
    if "text" not in resource:
        resource["blob"] = base64.b64encode(raw).decode()
    return dict(
        content=[
            dict(
                type="text",
                text=json.dumps(dict(filename=name, size=len(raw)), ensure_ascii=False),
            ),
            dict(type="resource", resource=resource),
        ]
    )


def send(s, a, g, *, reply=None):
    from . import outbound

    b = s.get("binding")
    if not b:
        return dict(status="not_bound")
    if set(a) == {"request_id", "filename", "file_base64"}:
        name = filename(a["filename"])
        raw = base64.b64decode(a["file_base64"], validate=True)
        if not 0 < len(raw) <= DIRECT:
            raise ValueError("size")
    elif set(a) == {"request_id", "filename", "file_text"}:
        name = filename(a["filename"])
        if not name.lower().endswith((".txt", ".md", ".csv")):
            raise ValueError("text format")
        raw = a["file_text"].encode("utf-8")
        if not 0 < len(raw) <= DIRECT:
            raise ValueError("size")
    elif "attachment_id" in a and set(a) <= {"turn_id", "attachment_id", "request_id"}:
        name, raw = source(
            s, dict(turn_id=a.get("turn_id"), file_id=a["attachment_id"]), g
        )
    else:
        raise ValueError("one file source required")
    return outbound.send(
        s, "[file]", a["request_id"], image=raw, filename=name, expected=b, reply=reply
    )
