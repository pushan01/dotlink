import pytest
from fastapi.testclient import TestClient

from dotlink.cli import port
from dotlink.main import app


def test_base(monkeypatch):
    assert TestClient(app()).get("/health").json()["ok"]
    monkeypatch.setenv("DOTLINK_PORT", "0")
    with pytest.raises(ValueError):
        port()
