from . import attachment_index, session_tools, todo_tools, instructions
from fastapi import APIRouter, Request, Response, HTTPException
from fastapi.responses import JSONResponse

router = APIRouter()
version = "2025-11-25"
info = dict(name="dotlink", version="0.1.0")
tools = {}


def tool(name, scope, description, fields="", optional=""):
    props = {
        k: {"type": {"limit": "integer", "retryable": "boolean"}.get(k, "string")}
        for k in (fields + " " + optional).split()
    }
    tools[name] = (
        scope,
        dict(
            name=name,
            description=description,
            inputSchema=dict(
                type="object",
                properties=props,
                required=fields.split(),
                additionalProperties=False,
            ),
            annotations={
                "readOnlyHint": scope in ("service.status", "wechat.read")
                and name != "wechat_turn_start"
            },
        ),
    )


tool(
    "wechat_bootstrap",
    "wechat.read",
    "只读初始化或手动更新。all 自行处理，coordinator 分发，worker 执行。不自动订阅或领取。",
    optional="role",
)
tools["wechat_bootstrap"][1]["inputSchema"]["properties"]["role"].update(
    enum=list(instructions.ROLES), default="all"
)

tool("wechat_status", "service.status", "查询连接、订阅和队列状态")


def call(s, name, a, g):
    if name.startswith("todo_"):
        return todo_tools.call(s, name, a, g)
    if name.startswith(session_tools.PREFIX):
        return session_tools.handle(s, name, a, g)
    if name == "wechat_send":
        from .outbound import send

        return send(s, **a)
    if a.get("turn_id", "").startswith("test_"):
        from .probe import handle

        return handle(s, name, a, g)
    if name == "wechat_turn_defer":
        if "wechat.read" not in g:
            raise PermissionError()
        from .dependencies import defer

        return defer(s, a, g)
    if name == "wechat_progress":
        from .progress import send

        return send(s, a, g)
    if name in ("wechat_turn_start", "wechat_get_history", "wechat_turn_status"):
        from .turns import read

        return read(s, name, a, g)
    if name in ("wechat_reply", "wechat_turn_fail"):
        from .turns import finish

        return finish(s, name, a, g)
    from .runtime import status

    from .diagnostics import report

    return dict(status(s), diagnostics=report(s))


def attachment_reply(params):
    args = params.get("arguments")
    return (
        params.get("name") == "wechat_attachment_send"
        and isinstance(args, dict)
        and "attempt_id" in args
    )


def dispatch(s, m, p, g):
    caps = {"tools": {}}
    if "events.subscribe" in g:
        caps["events"] = {}
    if m in ("events/list", "events/subscribe", "events/unsubscribe"):
        from .events import subscribe

        return subscribe(s, m, p, g)
    if m == "initialize":
        return dict(
            protocolVersion=p.get("protocolVersion")
            if p.get("protocolVersion") in ("2025-03-26", "2025-06-18", version)
            else version,
            serverInfo=info,
            capabilities=caps,
        )
    if m == "server/discover":
        return dict(
            resultType="complete",
            supportedVersions=["2026-07-28"],
            serverInfo=info,
            capabilities=caps,
        )
    if m == "ping":
        return {}
    if m == "tools/list":
        return {
            "tools": [
                v
                for scope, v in tools.values()
                if (scope in g or (scope == "wechat.send" and "wechat.reply" in g))
                and (
                    not v["name"].startswith((session_tools.PREFIX, "todo_"))
                    or "wechat.read" in g
                )
            ]
        }
    if m == "tools/call":
        name = p["name"]
        if not isinstance(name, str) or name not in tools:
            raise NotImplementedError()
        scope, spec = tools[name]
        if attachment_reply(p):
            scope = "wechat.reply"
        if scope not in g:
            raise PermissionError("scope")
        a = p.get("arguments", {})
        sch = spec["inputSchema"]
        if (
            not isinstance(a, dict)
            or set(a) - sch["properties"].keys()
            or not set(sch["required"]) <= a.keys()
        ):
            raise ValueError()
        for k, v in a.items():
            if k == "depends_on":
                if not isinstance(v, list):
                    raise ValueError()
                continue
            if (
                type(v)
                is not dict(string=str, integer=int, boolean=bool)[
                    sch["properties"][k]["type"]
                ]
                or isinstance(v, str)
                and not 0
                < len(v)
                <= (2800000 if k in ("image_base64", "file_base64") else 12000)
            ):
                raise ValueError()
        import json

        from . import media

        if name == "wechat_bootstrap":
            available = [
                t["name"]
                for t in dispatch(s, "tools/list", {}, g)["tools"]
                if tools[t["name"]][0] in g
                or (t["name"] == "wechat_attachment_send" and "wechat.reply" in g)
            ]
            result = instructions.bootstrap(s, a.get("role", "all"), g, available)
            return dict(
                content=[dict(type="text", text=json.dumps(result, ensure_ascii=False))]
            )
        if name == "wechat_attachment_list" or (
            name == "wechat_attachment_get" and a.get("mode") == "info"
        ):
            data = attachment_index.metadata(s, g, a)
        elif name in ("wechat_attachment_get", "wechat_attachment_send"):
            import httpx

            try:
                if name == "wechat_attachment_get":
                    return attachment_index.get(s, g, a)
                data = attachment_index.send(s, g, a)
            except PermissionError:
                raise
            except Exception as exc:
                msg = "附件获取或校验失败。请核对来源，无法读取时请本人重新发送。发送结果未知时不要重发。"
                if isinstance(
                    exc, httpx.HTTPStatusError
                ) and exc.response.status_code in (403, 404, 410):
                    msg = "微信 CDN 引用不可用或已过期，请本人重新发送附件。"
                elif isinstance(exc, httpx.RequestError):
                    msg = "微信 CDN 暂时无法连接，稍后再读取。"
                elif isinstance(exc, ValueError) and str(exc) == "size":
                    msg = "附件为空或超限。直接发送文件上限 2 MiB，接收及转发原件上限 8 MiB。"
                return dict(isError=True, content=[dict(type="text", text=msg)])
        else:
            data = call(s, name, a, g)
        if name == "wechat_turn_start" and data.get("images"):
            content = []
            for item in data["images"][:2]:
                try:
                    content.append(media.read(s, a["turn_id"], g, item["image_id"]))
                    item["attached"] = True
                except Exception:
                    item["attached"] = False
            return dict(
                content=[
                    dict(type="text", text=json.dumps(data, ensure_ascii=False)),
                    *content,
                ],
                structuredContent=data,
            )
        return dict(
            content=[dict(type="text", text=json.dumps(data, ensure_ascii=False))],
            structuredContent=data,
        )
    raise NotImplementedError()


def log_rejection(s, params, e):
    if not isinstance(params, dict) or params.get("name") != "wechat_turn_start":
        return
    import logging

    reason = str(e)
    if reason not in ("scope", "owner", "turn", "event", "inactive"):
        reason = "other"
    logging.getLogger(__name__).warning("wechat_turn_start denied reason=%s", reason)
    args = params.get("arguments")
    t = args.get("turn_id") if isinstance(args, dict) else None
    if not isinstance(t, str) or len(t) > 128:
        return
    try:
        with s.tx() as d:
            d.execute(
                """insert into timeline(ref,at,kind,state,seq)
                select turn,(julianday('now')-2440587.5)*86400,'claim_denied',?,seq
                from queue where turn=? and not exists (
                select 1 from timeline where ref=? and kind='claim_denied' and state=?
                and at>unixepoch()-30)""",
                (reason, t, t, reason),
            )
    except Exception:
        logging.getLogger(__name__).warning("claim diagnostic unavailable")


@router.post("/mcp")
async def endpoint(request: Request):
    from starlette.concurrency import run_in_threadpool

    s = request.app.state.store
    g = request.app.state.authorize(request)
    q = await request.json()
    if not isinstance(q, dict) or q.get("jsonrpc") != "2.0":
        raise HTTPException(400)
    if "id" not in q:
        return Response(status_code=202)
    params = q.get("params")
    if (
        q.get("method") == "tools/call"
        and isinstance(params, dict)
        and params.get("name") in ("wechat_send", "wechat_attachment_send")
        and not attachment_reply(params)
        and "wechat.send" not in g
    ):
        from .auth import SCOPES

        required = " ".join(k for k in SCOPES.split() if k in g or k == "wechat.send")
        metadata = (
            request.app.state.public + "/.well-known/oauth-protected-resource/mcp"
        )
        challenge = f'Bearer error="insufficient_scope", scope="{required}", resource_metadata="{metadata}"'
        raise HTTPException(
            403, "wechat.send required", headers={"WWW-Authenticate": challenge}
        )
    out = dict(jsonrpc="2.0", id=q["id"])
    try:
        out["result"] = await run_in_threadpool(
            dispatch, s, q["method"], q.get("params") or {}, g
        )
    except Exception as e:
        from .wire import CallbackError

        if isinstance(e, PermissionError) and q["method"] == "tools/call":
            log_rejection(s, params, e)
        if isinstance(e, CallbackError):
            out["error"] = dict(
                code=-32015,
                message="CallbackEndpointError",
                data={"reason": "challenge_failed"},
            )
            return JSONResponse(out)
        code = (
            -32601
            if isinstance(e, NotImplementedError)
            else -32003
            if isinstance(e, PermissionError)
            else -32602
        )
        out["error"] = dict(
            code=code,
            message="Method unavailable" if code == -32601 else "Request rejected",
        )
    else:
        from .store import now

        if s is not None:
            try:
                s.put("mcp_ok", now(), False)
            except Exception:
                import logging

                logging.warning("MCP diagnostic timestamp unavailable")
    return JSONResponse(out)


tool(
    "wechat_turn_start",
    "wechat.read",
    "以事件 eventId 作为 request_id 领取本人对话",
    "turn_id request_id",
)
tool(
    "wechat_reply",
    "wechat.reply",
    "仅回复当前已领取的微信对话一次",
    "turn_id attempt_id request_id text",
)
tool(
    "wechat_get_history",
    "wechat.read",
    "读取本轮之前的本人历史",
    "turn_id",
    "limit before_message_id",
)
tool(
    "wechat_turn_fail",
    "wechat.reply",
    "结束失败轮次，reason 为 tool_unavailable、permission_denied、timeout、invalid_input 或 other",
    "turn_id attempt_id reason retryable",
)

tool(
    "wechat_send",
    "wechat.send",
    "仅在本人明确要求主动给自己微信发文字时使用，不用于事件回复。每条新消息提供唯一 request_id，重复调用沿用原 ID。结果不明禁止重发。",
    "text request_id",
)
schema = tools["wechat_send"][1]["inputSchema"]["properties"]
schema["text"].update(minLength=1, maxLength=12000)
schema["request_id"].update(pattern="^[A-Za-z0-9_.:-]{1,128}$")
tool(
    "wechat_progress",
    "wechat.reply",
    "可选阶段反馈，不结束轮次。每次新气泡唯一 request_id，每轮最多 10 条，间隔 3 秒，最多 1000 字。结果不明禁止重发。",
    "turn_id attempt_id request_id text",
)
tool(
    "wechat_turn_status",
    "wechat.read",
    "按当前领取权查询同一订阅前序轮次的状态、进展和已完成结果摘要",
    "turn_id attempt_id target_turn_id",
)

tool(
    "wechat_turn_defer",
    "wechat.reply",
    "仅在需要更早轮次的结果时登记依赖。waiting 后立即停止，不提交最终回复；ready 则继续。重新唤醒使用新事件和执行凭证，不重复已完成操作。",
    "turn_id attempt_id request_id depends_on",
)
tools["wechat_turn_defer"][1]["inputSchema"]["properties"]["depends_on"] = dict(
    type="array", items=dict(type="string"), minItems=1, maxItems=10, uniqueItems=True
)


session_tools.register(tool, tools)

attachment_index.register(tool, tools)
todo_tools.register(tool, tools)
