"""Validate the public ZIP without extracting or printing its contents."""

import posixpath
import re
import sys
from zipfile import ZipFile


def check(path):
    with ZipFile(path) as archive:
        names = set(archive.namelist())
        if archive.testzip() or len(names) != len(archive.namelist()):
            raise ValueError("Damaged or duplicate ZIP entries")
        for item in (
            "LICENSE",
            "SECURITY.md",
            "CONTRIBUTING.md",
            "README.md",
            ".env.example",
            "compose.yaml",
            "render.yaml",
            ".github/workflows/deployment.yml",
        ):
            if item not in names:
                raise ValueError("Missing " + item)
        for item in (
            "start.sh",
            "start-tunnel.sh",
            "deploy/start-tunnel.sh",
            "deploy/macos/dotlink",
        ):
            if not archive.getinfo(item).external_attr >> 16 & 0o111:
                raise ValueError("Not executable: " + item)
        for name in sorted(names):
            if (
                name.startswith(("/", "plugin/"))
                or name in ("plan.md", "todo.md")
                or set(name.split("/")) & {"..", ".git", ".local", "master.key", "data"}
                or re.search(
                    r"(^|/)\.env(?!\.example$)|\.sqlite|\.dlb$|\.pem$|\.key$", name
                )
            ):
                raise ValueError("Private path: " + name)
            data = archive.read(name)
            if re.search(
                rb"/"
                rb"Users/[^/\s]+/|sk-[A-Za-z0-9_-]{24,}|-----BEGIN [A-Z ]*PRIVATE KEY-----",
                data,
            ):
                raise ValueError("Review private content: " + name)
            if name.endswith(".md"):
                for target in re.findall(r"\]\(([^)]+)\)", data.decode()):
                    if target.startswith(("http://", "https://", "#")):
                        continue
                    resolved = posixpath.normpath(
                        posixpath.join(posixpath.dirname(name), target.split("#")[0])
                    )
                    if resolved not in names:
                        raise ValueError("Broken link in " + name + ": " + resolved)
        return len(names)


if __name__ == "__main__":
    print(check(sys.argv[1]), "files verified")
