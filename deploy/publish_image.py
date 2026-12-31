"""Publish one multi-platform index, then advance only newer channel tags."""

import json
import os
import re
import subprocess
from pathlib import Path

NUMBER = r"(0|[1-9][0-9]*)"
VERSION = re.compile(rf"{NUMBER}\.{NUMBER}\.{NUMBER}(?:-(beta|rc)\.{NUMBER})?")
OCI = "org.opencontainers.image."


def parse(version):
    match = VERSION.fullmatch(version)
    if not match or len(version) > 128:
        raise ValueError("Expected X.Y.Z, X.Y.Z-beta.N or X.Y.Z-rc.N")
    major, minor, patch, channel, seq = match.groups()
    return (int(major), int(minor), int(patch), int(seq or 0)), channel


def aliases(version):
    (major, minor, _, _), channel = parse(version)
    return [channel] if channel else [f"{major}.{minor}", str(major), "latest"]


def advance(alias, version, previous):
    if alias not in aliases(version) or (previous and alias not in aliases(previous)):
        raise ValueError(f"Unexpected version for {alias}")
    return previous is None or parse(version)[0] > parse(previous)[0]


def inspect(ref):
    result = subprocess.run(
        ["docker", "buildx", "imagetools", "inspect", "--raw", ref],
        capture_output=True,
        text=True,
    )
    if result.returncode:
        error = result.stderr.strip()
        if error.endswith(ref + ": not found") or "manifest unknown" in error.lower():
            return None
        raise RuntimeError(error)
    index = json.loads(result.stdout)
    platforms = {
        (m.get("platform", {}).get("os"), m.get("platform", {}).get("architecture"))
        for m in index["manifests"]
    }
    if not {("linux", "amd64"), ("linux", "arm64")} <= platforms:
        raise ValueError(f"Incomplete platform index: {ref}")
    meta = index["annotations"]
    version = meta[OCI + "version"]
    parse(version)
    return version, meta[OCI + "revision"]


def publish(image, version, revision):
    moving = aliases(version)
    exact = image + ":" + version
    sha = image + ":sha-" + revision[:12]
    current = inspect(exact)
    if current and current != (version, revision):
        raise ValueError("Release tag already published from a different commit")
    pinned = inspect(sha)
    if pinned and pinned[1] != revision:
        raise ValueError("Short SHA collision")
    targets = [] if pinned else [sha]
    for name in moving:
        target = image + ":" + name
        old = inspect(target)
        if old and old[0] == version and old[1] != revision:
            raise ValueError("Conflicting channel revision")
        if advance(name, version, old[0] if old else None):
            targets.append(target)
    if not current:
        subprocess.run(
            [
                "docker",
                "buildx",
                "build",
                "--platform",
                "linux/amd64,linux/arm64",
                "--annotation",
                f"index:{OCI}version={version}",
                "--annotation",
                f"index:{OCI}revision={revision}",
                "--label",
                f"{OCI}source=https://github.com/{image.split('/', 1)[1]}",
                "--label",
                f"{OCI}revision={revision}",
                "--label",
                f"{OCI}version={version}",
                "--tag",
                exact,
                "--push",
                ".",
            ],
            check=True,
        )
    if inspect(exact) != (version, revision):
        raise RuntimeError("Published image verification failed")
    if targets:
        args = [arg for target in targets for arg in ("--tag", target)]
        subprocess.run(
            ["docker", "buildx", "imagetools", "create", *args, exact], check=True
        )
        for target in targets:
            if inspect(target) != (version, revision):
                raise RuntimeError(f"Tag verification failed: {target}")
    return [exact, *targets]


if __name__ == "__main__":
    tag = os.environ["GITHUB_REF_NAME"]
    if not tag.startswith("v"):
        raise SystemExit("Expected v-prefixed release tag")
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    refs = publish(
        "ghcr.io/" + os.environ["GITHUB_REPOSITORY"].lower(), tag[1:], revision
    )
    with Path(os.environ["GITHUB_STEP_SUMMARY"]).open("a") as out:
        print(
            "### Verified image tags", *[f"- `{r}`" for r in refs], sep="\n", file=out
        )
