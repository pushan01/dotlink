"""Create only the private state directory, then relinquish root before serving."""

import http.client
import os
from pathlib import Path
import sys
from urllib.parse import urlsplit

from dotlink import cli, persistence


def main():
    os.umask(0o077)
    os.environ["DOTLINK_CONTAINER"] = "1"
    if sys.argv[1:] == ["health"]:
        _, port, public = cli.server_config()
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
        conn.request("GET", "/health", headers={"Host": urlsplit(public).netloc})
        return 0 if conn.getresponse().status == 200 else 1
    mount = persistence.mount_root()
    if not mount:
        raise SystemExit("Missing persistent mount")
    persistence.external_box(mount)
    root = Path(
        os.getenv("DOTLINK_DATA_DIR") or os.getenv("DOTLINK_HOME") or mount / "dotlink"
    )
    persistence.validate_path(root, mount)
    if os.getuid() == 0:
        import pwd

        user = pwd.getpwnam("dotlink")
        if not root.exists():
            root.mkdir(mode=0o700)
            os.chown(root, user.pw_uid, user.pw_gid, follow_symlinks=False)
        os.setgroups([])
        os.setgid(user.pw_gid)
        os.setuid(user.pw_uid)
    os.execvp("dotlink", ["dotlink", *sys.argv[1:]])


if __name__ == "__main__":
    sys.exit(main())
