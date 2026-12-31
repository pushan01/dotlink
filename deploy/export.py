"""Build a clean, tracked-only source archive from the current commit."""

import argparse
import subprocess
from pathlib import Path
from urllib.parse import urlsplit, quote
from zipfile import ZipFile, ZIP_DEFLATED
import re

ROOT = Path(__file__).resolve().parents[1]
INCLUDE = [
    "src/dotlink",
    "tests",
    "docs",
    "deploy",
    ".github/workflows/deployment.yml",
    "pyproject.toml",
    ".gitignore",
    ".dockerignore",
    ".env.example",
    "Dockerfile",
    "compose.yaml",
    "compose.image.yaml",
    "start.sh",
    "start-tunnel.sh",
    "render.yaml",
    "README.md",
    "LICENSE",
    "CONTRIBUTING.md",
    "SECURITY.md",
    "docs/images/overview.png",
    "docs/images/diagnostics.png",
]


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT)


def build(repo):
    if repo:
        u = urlsplit(repo)
        if (
            u.scheme != "https"
            or u.netloc not in ("github.com", "gitlab.com", "bitbucket.org")
            or u.query
            or u.fragment
            or not re.fullmatch(r"/[\w.-]+(?:/[\w.-]+)+", u.path)
        ):
            raise ValueError("Use an HTTPS repository URL without credentials or query")
    name = git("rev-parse", "--short", "HEAD").decode().strip()
    dest = ROOT / "dist" / ("dotlink-" + name + ("-repo" if repo else "") + ".zip")
    dest.parent.mkdir(exist_ok=True)
    with ZipFile(dest, "w", ZIP_DEFLATED) as z:
        for entry in git("ls-tree", "-r", "-z", "HEAD", "--", *INCLUDE).split(b"\0"):
            if not entry:
                continue
            meta, path = entry.decode().split("\t", 1)
            mode, kind, sha = meta.split()
            if (
                kind != "blob"
                or mode not in ("100644", "100755")
                or Path(path).suffix
                not in (".py", ".md", ".html", ".js", ".css", ".toml", ".yml", ".yaml")
                and path not in INCLUDE
                and path != "deploy/macos/dotlink"
                and path not in ("deploy/test-container.sh", "deploy/start-tunnel.sh")
            ):
                raise ValueError("Unexpected file: " + path)
            data = git("cat-file", "blob", sha)
            if repo and path == "README.md":
                data = data.replace(
                    b"](https://render.com/deploy)",
                    b"](https://render.com/deploy?repo="
                    + quote(repo, safe=":/").encode()
                    + b")",
                )
            z.writestr(path, data)
            z.getinfo(path).external_attr = int(mode, 8) << 16
    print(dest)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--repo", help="Optional HTTPS repository URL for the Render button"
    )
    build(parser.parse_args().repo)
