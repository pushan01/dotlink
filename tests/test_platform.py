import pytest
from dotlink import cli


def test_platform(monkeypatch):
    for k in (
        "RENDER",
        "PORT",
        "DOTLINK_HOST",
        "DOTLINK_PORT",
        "DOTLINK_PUBLIC_URL",
        "RENDER_EXTERNAL_URL",
    ):
        monkeypatch.delenv(k, raising=False)
    assert cli.server_config() == ("127.0.0.1", 8767, "http://127.0.0.1:8767")
    monkeypatch.setenv("DOTLINK_PUBLIC_URL", "https://dot.example/")
    assert cli.server_config() == ("127.0.0.1", 8767, "https://dot.example")
    monkeypatch.setenv("RENDER", "true")
    monkeypatch.setenv("RENDER_EXTERNAL_URL", "https://sample.onrender.com")
    monkeypatch.setenv("PORT", "10000")
    assert cli.server_config() == ("0.0.0.0", 10000, "https://dot.example")
    monkeypatch.delenv("DOTLINK_PUBLIC_URL")
    assert cli.server_config()[2] == "https://sample.onrender.com"
    monkeypatch.setenv("DOTLINK_PORT", "65536")
    with pytest.raises(ValueError):
        cli.server_config()


def test_private_origin(monkeypatch, tmp_path):
    from dotlink.main import service
    from dotlink.store import Store
    from fastapi.testclient import TestClient

    for k in ("DOTLINK_MOUNT", "RENDER", "DOTLINK_PUBLIC_URL", "RENDER_EXTERNAL_URL"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.delenv("DOTLINK_CONTAINER", raising=False)
    monkeypatch.setenv("DOTLINK_HOST", "0.0.0.0")
    with pytest.raises(SystemExit):
        cli.server_config()
    monkeypatch.setenv("DOTLINK_CONTAINER", "1")
    assert cli.server_config()[2].startswith("http://127.0.0.1:")
    monkeypatch.setenv("DOTLINK_PUBLIC_URL", "http://example.com")
    with pytest.raises(SystemExit):
        cli.server_config()
    s = Store(tmp_path)
    with pytest.raises(ValueError):
        service(s, "http://example.com", local_port=8767)
    c = TestClient(
        service(s, "https://dot.example", local_port=8767),
        base_url="http://127.0.0.1:8767",
    )
    assert c.get("/login").status_code == 403
    assert c.post("/mcp", json={}).status_code == 401
    assert (
        c.get("/.well-known/oauth-authorization-server").json()["issuer"]
        == "https://dot.example"
    )


def test_admin_adoption(tmp_path, monkeypatch):
    from dotlink import auth, bootstrap
    from dotlink.store import Store

    s = Store(tmp_path)
    for key in ("short", " " * 32):
        monkeypatch.setenv("DOTLINK_ADMIN_KEY", key)
        with pytest.raises(SystemExit):
            bootstrap.configure_admin(s)
    old = "a" * 32
    s.put("admin", auth.digest(old))
    monkeypatch.setenv("DOTLINK_ADMIN_KEY", "b" * 32)
    with pytest.raises(SystemExit):
        bootstrap.configure_admin(s)
    assert s.get("admin") == auth.digest(old)
    monkeypatch.setenv("DOTLINK_ADMIN_KEY", old)
    bootstrap.configure_admin(s)
    assert s.get("env_admin")


def test_shared_http_launcher(tmp_path):
    import subprocess
    from pathlib import Path

    target = tmp_path / "tunnel-client"
    target.write_text("""#!/bin/sh
test -z "$DOTLINK_ADMIN_KEY$DOTLINK_MASTER_KEY" || exit 4
printf '%s\\n' "$@"
""")
    target.chmod(0o700)
    env = dict(
        PATH=str(tmp_path) + ":/usr/bin:/bin",
        CONTROL_PLANE_TUNNEL_ID="test",
        CONTROL_PLANE_API_KEY="dummy",
        DOTLINK_ADMIN_KEY="dummy",
        DOTLINK_MASTER_KEY="dummy",
    )
    exe = Path(__file__).resolve().parents[1] / "start-tunnel.sh"
    for port in ("8767", "19080"):
        args = subprocess.check_output(["sh", exe], env=env, text=True).splitlines()
        assert (
            args[args.index("--mcp.server-url") + 1] == f"http://127.0.0.1:{port}/mcp"
        )
        env["DOTLINK_PORT"] = "19080"
    for bad in ("65536", "0", "8767/mcp,channel=x"):
        env["DOTLINK_PORT"] = bad
        assert subprocess.run(["sh", exe], env=env).returncode == 2
