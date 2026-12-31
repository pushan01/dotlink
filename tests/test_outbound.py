from concurrent.futures import ThreadPoolExecutor
import pytest
from dotlink import rpc, ilink, runtime, turns
from dotlink.store import Store


@pytest.fixture
def env(tmp_path, monkeypatch):
    s = Store(tmp_path)
    turns.setup(s)
    s.put("binding", dict(id="current", owner="self"))
    calls = []

    def post(route, b, msg):
        assert route == "sendmessage"
        calls.append(msg)
        return {"ret": 0}

    monkeypatch.setattr(ilink, "request", post)
    return s, calls


def call(s, g=("wechat.send",), **kw):
    a = {"text": "你好", "request_id": "one", **kw}
    return rpc.dispatch(s, "tools/call", dict(name="wechat_send", arguments=a), g)[
        "structuredContent"
    ]


def test_permissions(env):
    s, c = env
    with pytest.raises(PermissionError):
        call(s, ["wechat.reply"])
    for args in [
        dict(to_user_id="other"),
        dict(text=" "),
        dict(text="字" * 12001),
        dict(request_id="!"),
        dict(turn_id="test_1"),
    ]:
        with pytest.raises(ValueError):
            call(s, **args)
    s.put("expired", "current")
    assert call(s)["status"] == "binding_expired"
    s.put("binding", None)
    assert call(s)["status"] == "not_bound"
    assert not c


def test_parallel(env):
    s, c = env
    with ThreadPoolExecutor(4) as pool:
        results = list(pool.map(lambda _: call(s), range(8)))
    assert sum(not r["duplicate"] for r in results) == 1
    assert call(s)["status"] == "accepted_by_ilink"
    assert call(s, text="changed")["status"] == "request_conflict"
    assert len(c) == 1 and c[0]["to_user_id"] == "self" and "context_token" not in c[0]
    assert s.db.execute("select count(*) from turns").fetchone()[0] == 0


def test_context(env):
    s, c = env
    for i, bid in enumerate(["current", "current", "previous"]):
        s.db.execute(
            "insert into inbox(bid,ctx,at) values(?,?,?)",
            (bid, s.box.encrypt(str(i).encode()), i),
        )
    assert call(s)["used_context"]
    assert c[0]["context_token"] == "1"
    s.put("binding", dict(id="next", owner="other"))
    assert call(s)["status"] == "request_conflict"
    assert len(c) == 1


@pytest.mark.parametrize(
    "error,state",
    [
        (TimeoutError(), "uncertain"),
        (ilink.Expired(), "binding_expired"),
        (ilink.ProtocolError("iLink rejected"), "rejected"),
    ],
)
def test_failure(env, monkeypatch, error, state):
    s, c = env

    def fail(*args, **kw):
        c.append(1)
        raise error

    monkeypatch.setattr(ilink, "request", fail)
    assert call(s)["status"] == state
    assert call(s)["duplicate"]
    s.db.execute("update outbound set state='sending'")
    runtime.recover(s)
    assert call(s)["status"] == "uncertain"
    assert len(c) == 1


def test_long_send(env):
    s, c = env
    text = "长" * 1800
    assert call(s, text=text)["status"] == "accepted_by_ilink"
    assert call(s, text=text)["duplicate"]
    assert len(c) == 2 and c[0]["client_id"] != c[1]["client_id"]
    assert "".join(x["item_list"][0]["text_item"]["text"] for x in c) == text


def test_partial(env, monkeypatch):
    s, c = env

    def send(route, b, msg):
        c.append(msg)
        if len(c) > 1:
            raise ilink.ProtocolError("iLink rejected")
        return {"ret": 0}

    monkeypatch.setattr(ilink, "request", send)
    for _ in range(2):
        assert call(s, text="中" * 3200)["status"] == "uncertain"
    assert len(c) == 2


def test_saved(env):
    from dotlink import outbound, admin

    s, c = env
    cid = call(s)["send_id"]
    assert outbound.content(s, cid) == "你好"
    assert (
        "你好".encode() not in s.db.execute("select content from outtext").fetchone()[0]
    )
    assert admin.messages(s, {}, None, "current")["rows"][0]["body"] == "你好"
    assert call(s)["duplicate"]
    s.db.execute("update outtext set at=1")
    assert outbound.content(s, cid) is None
