"""A first-use gate only; existing installations cannot be reset through it."""

import os
import hmac
from .auth import digest


def available(s):
    secret = os.getenv("DOTLINK_SETUP_KEY", "")
    if not 24 <= len(secret) <= 128 or not secret.isascii() or not secret.isprintable():
        return False
    with s.lock:
        return not (
            s.get("admin") or s.get("setup_used") or s.get("binding") or s.get("sub")
        )


def initialize(s, fields):
    with s.tx():
        if not available(s):
            return False
        secret = os.environ["DOTLINK_SETUP_KEY"]
        key = fields.get("key", "")
        if (
            not hmac.compare_digest(digest(fields.get("setup", "")), digest(secret))
            or not 24 <= len(key) <= 128
            or not key.isascii()
            or not key.isprintable()
            or key.strip() != key
            or key != fields.get("confirm")
            or key in (secret, os.getenv("DOTLINK_MASTER_KEY"))
        ):
            return False
        s.put("admin", digest(key))
        s.put("setup_used", True)
        return True


FORM = """<h1>初始化 DotLink</h1><p>输入部署时设置的初始化码 DOTLINK_SETUP_KEY，创建供管理后台和 MCP 授权使用的管理员授权码。</p>
<form method="post" action="/setup"><label>初始化码<input name="setup" type="password" required autocomplete="off" maxlength="128"></label>
<label>管理员授权码<input name="key" type="password" required minlength="24" maxlength="128" autocomplete="new-password"></label>
<label>再次输入<input name="confirm" type="password" required minlength="24" maxlength="128" autocomplete="new-password"></label>
<small>请用密码管理器生成 24–128 位随机英文、数字或符号，与初始化码和主密钥分开保存。初始化后用新授权码登录。</small>
<button>创建管理员</button></form></html>"""


def configure_admin(s):
    """Initialize or rotate an environment-managed admin, preserving legacy installs."""
    key = os.getenv("DOTLINK_ADMIN_KEY")
    if key is None:
        if not s.get("admin") and not available(s):
            raise SystemExit("Set DOTLINK_ADMIN_KEY for first launch")
        return
    if (
        not 24 <= len(key) <= 128
        or not key.isascii()
        or not key.isprintable()
        or key.strip() != key
        or key == os.getenv("DOTLINK_MASTER_KEY")
        or (not s.external_key and key.encode() == (s.root / "master.key").read_bytes())
    ):
        raise SystemExit(
            "Invalid DOTLINK_ADMIN_KEY: use a distinct 24–128 character ASCII secret"
        )
    with s.tx():
        current = s.get("admin")
        target = digest(key)
        if current and current != target and not s.get("env_admin"):
            raise SystemExit(
                "DOTLINK_ADMIN_KEY must match the existing administrator on first adoption"
            )
        if current != target:
            s.put("admin", target)
            s.put("web_sessions", {})
        s.put("env_admin", True)
        s.put("setup_used", True)
