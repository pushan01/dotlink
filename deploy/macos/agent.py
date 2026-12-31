"""Generate a private launchd agent. Run from a checked out project."""

import argparse
import os
import plistlib
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LABEL = "org.eu.pushan.dotlink"
DOMAIN = f"gui/{os.getuid()}"


def config(root, url):
    return dict(
        Label=LABEL,
        ProgramArguments=[str(root / ".venv/bin/python"), "-m", "dotlink.cli", "serve"],
        WorkingDirectory=str(root),
        EnvironmentVariables={
            "DOTLINK_HOME": os.getenv("DOTLINK_DATA_DIR")
            or os.getenv("DOTLINK_HOME")
            or (str(root / ".local/data") if (root / ".local/data").is_dir() else ""),
            "DOTLINK_PUBLIC_URL": url or "",
            "DOTLINK_PORT": os.getenv("DOTLINK_PORT", "8767"),
        },
        RunAtLoad=True,
        KeepAlive=True,
        ThrottleInterval=15,
        StandardErrorPath=str(root / ".local/error.log"),
        StandardOutPath=str(root / ".local/output.log"),
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "action", choices=["start", "stop", "install", "uninstall", "render"]
    )
    parser.add_argument("--url", default=os.getenv("DOTLINK_PUBLIC_URL"))
    a = parser.parse_args()
    os.umask(0o077)
    local = ROOT / ".local"
    local.mkdir(exist_ok=True, mode=0o700)
    folder = (
        Path.home() / "Library/LaunchAgents"
        if a.action in ("install", "uninstall")
        else local
    )
    file = folder / (LABEL + ".plist")
    if a.url is None and (local / "public-url").is_file():
        a.url = (local / "public-url").read_text().strip()
    settings = config(ROOT, a.url)
    if file.exists() and plistlib.loads(file.read_bytes()).get(
        "WorkingDirectory"
    ) != str(ROOT):
        raise SystemExit("Label already in use")
    if a.action in ("stop", "uninstall"):
        if not file.exists():
            raise SystemExit("No local configuration")
        subprocess.run(["launchctl", "bootout", DOMAIN + "/" + LABEL], check=True)
        if a.action == "uninstall":
            file.unlink()
        return
    folder.mkdir(exist_ok=True, parents=True)
    file.write_bytes(plistlib.dumps(settings))
    subprocess.run(["plutil", "-lint", str(file)], check=True)
    if a.action != "render":
        subprocess.run(["launchctl", "bootstrap", DOMAIN, str(file)], check=True)


if __name__ == "__main__":
    main()
