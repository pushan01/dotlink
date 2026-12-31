from pathlib import Path
import importlib.util
import json
from subprocess import CompletedProcess
import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "publish_image", ROOT / "deploy/publish_image.py"
)
pub = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pub)


@pytest.mark.parametrize(
    "version",
    [
        "latest",
        "01.2.3",
        "1.0",
        "0.1.0-beta",
        "1.0.0-rc.01",
        "v1.2.3",
        "1.0.0+build",
        "1.0.0;echo",
    ],
)
def test_bad_tag(version):
    with pytest.raises(ValueError):
        pub.aliases(version)


def test_order():
    assert pub.aliases("1.2.3") == ["1.2", "1", "latest"]
    assert pub.aliases("0.1.0-beta.1") == ["beta"]
    assert pub.aliases("0.1.0-rc.1") == ["rc"]
    assert pub.advance("latest", "1.10.0", "1.9.9")
    assert pub.advance("beta", "1.0.0-beta.10", "1.0.0-beta.2")
    assert not pub.advance("rc", "0.1.0-rc.2", "0.2.0-rc.1")
    with pytest.raises(ValueError):
        pub.advance("latest", "1.0.0", "0.1.0-beta.1")


def test_publish_sequence(monkeypatch):
    store = {}
    builds = []

    def run(cmd, check):
        assert check
        tags = [cmd[i + 1] for i, arg in enumerate(cmd) if arg == "--tag"]
        if cmd[2] == "build":
            assert "linux/amd64,linux/arm64" in cmd
            builds.append(tags[0])
            meta = dict(x.split("=", 1) for x in cmd if x.startswith("index:"))
            store[tags[0]] = (
                meta["index:" + pub.OCI + "version"],
                meta["index:" + pub.OCI + "revision"],
            )
        else:
            assert cmd[2:4] == ["imagetools", "create"]
            for tag in tags:
                store[tag] = store[cmd[-1]]

    monkeypatch.setattr(pub, "inspect", store.get)
    monkeypatch.setattr(pub.subprocess, "run", run)
    for i, version in enumerate(
        ["0.1.0-beta.1", "0.1.0", "0.2.0", "0.1.2", "1.0.0-rc.1"]
    ):
        pub.publish("ghcr.io/x/y", version, str(i) * 40)
        if not i:
            assert "ghcr.io/x/y:latest" not in store
    assert store["ghcr.io/x/y:latest"] == store["ghcr.io/x/y:0"] == ("0.2.0", "2" * 40)
    assert store["ghcr.io/x/y:0.1"] == ("0.1.2", "3" * 40)
    del store["ghcr.io/x/y:0.1"]
    pub.publish("ghcr.io/x/y", "0.1.2", "3" * 40)
    assert store["ghcr.io/x/y:0.1"] == ("0.1.2", "3" * 40)
    assert len(builds) == 5
    with pytest.raises(ValueError):
        pub.publish("ghcr.io/x/y", "0.1.2", "9" * 40)


def test_inspect(monkeypatch):
    def mock(status, out="", err=""):
        monkeypatch.setattr(
            pub.subprocess,
            "run",
            lambda *a, **k: CompletedProcess([], status, out, err),
        )

    mock(1, err="ERROR: image:latest: not found")
    assert pub.inspect("image:latest") is None
    mock(1, err="denied")
    with pytest.raises(RuntimeError):
        pub.inspect("image:latest")
    index = {
        "annotations": {pub.OCI + "version": "0.2.0", pub.OCI + "revision": "abc"},
        "manifests": [
            {"platform": {"os": "linux", "architecture": arch}}
            for arch in ["amd64", "arm64"]
        ],
    }
    mock(0, json.dumps(index))
    assert pub.inspect("image:latest") == ("0.2.0", "abc")
    index["manifests"].pop()
    mock(0, json.dumps(index))
    with pytest.raises(ValueError):
        pub.inspect("image:latest")


def test_image_compose_matches_source():
    source = (ROOT / "compose.yaml").read_text()
    image = (ROOT / "compose.image.yaml").read_text()
    assert (
        image.replace(
            "image: ghcr.io/pushan01/dotlink:${DOTLINK_VERSION:?Set DOTLINK_VERSION to a published version}",
            "build: .",
        )
        == source
    )
