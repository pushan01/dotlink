import os
import uvicorn
import argparse
import json
import sys
from . import runtime, auth, ilink, probe, turns
from .main import service
from .store import Store, uid


def port():
    n = int(os.getenv("DOTLINK_PORT") or os.getenv("PORT") or "8767")
    if not 0 < n < 65536:
        raise ValueError("invalid port")
    return n


def server_config():
    render = os.getenv("RENDER", "").lower() == "true"
    host = os.getenv("DOTLINK_HOST") or ("0.0.0.0" if render else "127.0.0.1")
    public = os.getenv("DOTLINK_PUBLIC_URL") or os.getenv("RENDER_EXTERNAL_URL")
    if not public:
        container = host == "0.0.0.0" and os.getenv("DOTLINK_CONTAINER") == "1"
        if render or (host != "127.0.0.1" and not container):
            raise SystemExit("Set DOTLINK_PUBLIC_URL for non-local listeners")
        public = f"http://127.0.0.1:{port()}"
    elif not public.startswith("https://"):
        raise SystemExit("DOTLINK_PUBLIC_URL requires HTTPS")
    return host, port(), public.rstrip("/")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "command",
        choices="serve login logout status doctor trace test init key revoke resolve backup restore".split(),
    )
    parser.add_argument("--turn")
    parser.add_argument("--decision", choices=["confirmed", "abandon"])
    parser.add_argument("--file")
    parser.add_argument("--to")
    a = parser.parse_args()
    os.umask(0o077)
    if a.command == "restore" and a.file and os.path.isabs(a.file):
        from . import backup

        if not a.to:
            parser.error("restore requires --to NEW_DIRECTORY")
        backup.restore_external(a.file, a.to)
        print("已校验并恢复至新目录。继续使用原环境密钥，未切换在线服务。")
        return
    s = Store()
    if a.command in ("backup", "restore"):
        from . import backup

        if a.command == "backup":
            print(backup.save(s))
        else:
            if not a.file or not a.to:
                parser.error("restore requires --file NAME --to NEW_DIRECTORY")
            backup.restore(s, a.file, a.to)
            print("已校验并恢复至新目录，未切换在线服务。")
        return
    turns.setup(s)
    cmd = a.command
    if cmd == "serve":
        host, listen_port, public = server_config()
        api = service(s, public, local_port=listen_port)
        stop = runtime.start(s)
        try:
            uvicorn.run(
                api,
                host=host,
                port=listen_port,
                access_log=False,
                proxy_headers=False,
            )
        finally:
            stop.set()
    elif cmd in ("login", "logout"):
        try:
            getattr(ilink, cmd)(s)
        except Exception as ex:
            raise SystemExit(
                "绑定操作未完成 "
                + type(ex).__name__
                + "。请检查网络、现有绑定与微信验证要求。"
            ) from None
        print("操作完成")
    elif cmd == "key":
        if os.getenv("DOTLINK_ADMIN_KEY") is not None:
            raise SystemExit("Rotate DOTLINK_ADMIN_KEY in the environment")
        if not sys.stdout.isatty():
            raise SystemExit("Run in a local terminal")
        secret = uid()
        with s.tx():
            s.put("setup_used", True)
            s.put("admin", auth.digest(secret))
            s.put("env_admin", False)
        print(secret)
    elif cmd == "test":
        print(probe.create(s))
    elif cmd == "trace":
        print(json.dumps(runtime.trace(s), indent=2))
    elif cmd == "revoke":
        with s.tx() as d:
            s.put("setup_used", True)
            d.execute(
                "delete from access.kv where k like 'grant:%' or k like 'code:%' or k like 'consent:%' or k in ('admin','sub')"
            )
    elif cmd == "resolve":
        if not a.turn or not a.decision:
            parser.error("specify turn and decision")
        runtime.resolve(s, a.turn, a.decision)
    else:
        result = runtime.status(s)
        if cmd == "doctor":
            result["last_24h"] = runtime.report(s)
        if cmd == "doctor":
            result["database"] = [
                s.db.execute(f"pragma {schema}.quick_check").fetchone()[0]
                for schema in ("main", "access")
            ]
            result["key_source"] = "environment" if s.external_key else "file"
            result["mount_checked"] = s.mount is not None
            result["public_url"] = os.getenv("DOTLINK_PUBLIC_URL") or os.getenv(
                "RENDER_EXTERNAL_URL"
            )
        print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
