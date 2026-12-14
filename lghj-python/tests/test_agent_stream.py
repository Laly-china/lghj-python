"""离线单元测试：AI 投顾过程事件流（逐字输出 + 执行过程可视化）。

不依赖运行中的服务，也不调用真实 LLM——8091 的模型客户端与运行时用假对象驱动，
8501 的事件折算与轨迹时间线是纯函数，直接断言。覆盖：
- LiteLlmClient 流式补全：增量回调顺序、分片拼回的消息 dict 与阻塞补全同形、失败回落；
- InMemoryRunner 过程事件：顺序、streamed 标记、不传 sink 时行为不变（trace 仍是 5 种事件）；
- ChatService.handle_message_events：线程 + 队列的事件流，done / error / ping 帧；
- 前端 SSE 解析与客户端（事件逐条回调、终止帧、旧版 8091 回落标记、连接失败不抛出）、
  事件折算（进行中占位 / 临时文本撤回）、轨迹时间线模型与泳道 HTML。

运行：cd lghj-python && python -m pytest tests/test_agent_stream.py -v
"""

from __future__ import annotations

import json
import os
import sys
import time

import httpx
import pytest

_AGENT_DIR = os.path.join(os.path.dirname(__file__), "..", "ai-agent-server")
_WEB_DIR = os.path.join(os.path.dirname(__file__), "..", "streamlit-web")
for _path in (_AGENT_DIR, _WEB_DIR):
    _abs = os.path.abspath(_path)
    if _abs not in sys.path:
        sys.path.insert(0, _abs)

import agent_events  # noqa: E402  (streamlit-web)
import api as web_api  # noqa: E402  (streamlit-web)
import components as ui  # noqa: E402  (streamlit-web)

from app.domain.agent.service.armory import model_client as mc  # noqa: E402
from app.domain.agent.service.armory import runtime as rt  # noqa: E402
from app.domain.agent.service.chat_service import ChatService  # noqa: E402


class Obj(dict):
    """属性访问的 dict（模拟 openai/litellm 的 Message / Chunk 对象）。"""

    def __getattr__(self, name: str):
        try:
            return self[name]
        except KeyError as exc:
            raise AttributeError(name) from exc


def _chunk(content=None, reasoning=None, tool=None) -> Obj:
    """一帧流式分片：choices[0].delta。"""
    return Obj(choices=[Obj(delta=Obj(content=content, reasoning_content=reasoning, tool_calls=tool))])


def _message(content=None, tool_calls=None) -> Obj:
    """一帧阻塞响应：choices[0].message。"""
    return Obj(choices=[Obj(message=Obj(content=content, tool_calls=tool_calls))])


# ====================== LiteLlmClient：流式补全 ======================

def _client(monkeypatch, completion) -> mc.LiteLlmClient:
    monkeypatch.setitem(sys.modules, "litellm", Obj(completion=completion))
    return mc.LiteLlmClient("deepseek-chat", "https://api.deepseek.com", "/v1/chat/completions", "k")


def test_streaming_client_reassembles_text_and_reasoning(monkeypatch):
    """on_delta 按到达顺序回调思考/正文增量；返回 dict 与阻塞补全同形。"""
    seen_kwargs = []

    def completion(**kwargs):
        seen_kwargs.append(kwargs)
        return iter([_chunk(reasoning="先想"), _chunk(content="你好"), _chunk(content="，世界"), _chunk()])

    deltas: list[tuple[str, str]] = []
    client = _client(monkeypatch, completion)
    msg = client.chat([{"role": "user", "content": "hi"}], None, on_delta=lambda k, t: deltas.append((k, t)))
    assert msg == {"role": "assistant", "content": "你好，世界"}
    assert deltas == [("reasoning", "先想"), ("text", "你好"), ("text", "，世界")]
    assert seen_kwargs[0].get("stream") is True, "给了回调应走流式补全"


def test_streaming_client_reassembles_tool_calls(monkeypatch):
    """tool_calls 分片按 index 续接（name / arguments 可能分多帧），且不当作正文增量。"""
    client = _client(monkeypatch, lambda **kw: iter([
        _chunk(tool=[Obj(index=0, id="call_1",
                         function=Obj(name="querySimTradeProfile", arguments='{"userId":'))]),
        _chunk(tool=[Obj(index=0, id=None, function=Obj(name=None, arguments='"42"}'))]),
    ]))
    deltas: list[tuple[str, str]] = []
    tools = [{"type": "function", "function": {"name": "querySimTradeProfile", "parameters": {}}}]
    msg = client.chat([{"role": "user", "content": "hi"}], tools, on_delta=lambda k, t: deltas.append((k, t)))
    assert msg == {
        "role": "assistant", "content": None,
        "tool_calls": [{"id": "call_1", "type": "function",
                        "function": {"name": "querySimTradeProfile", "arguments": '{"userId":"42"}'}}],
    }
    assert deltas == []


def test_blocking_path_unchanged_without_callback(monkeypatch):
    """不传 on_delta：仍走阻塞补全（不带 stream），与非流式响应同形。"""
    seen_kwargs = []

    def completion(**kwargs):
        seen_kwargs.append(kwargs)
        return _message(content="阻塞结果")

    client = _client(monkeypatch, completion)
    assert client.chat([{"role": "user", "content": "hi"}], None) == {"role": "assistant", "content": "阻塞结果"}
    assert "stream" not in seen_kwargs[0]


def test_streaming_client_falls_back_before_first_delta(monkeypatch):
    """首个分片到达前失败（网关不支持 stream）→ 回落阻塞补全。"""
    def completion(**kwargs):
        if kwargs.get("stream"):
            raise RuntimeError("gateway does not support stream")
        return _message(content="回落结果")

    deltas: list[tuple[str, str]] = []
    client = _client(monkeypatch, completion)
    msg = client.chat([{"role": "user", "content": "hi"}], None, on_delta=lambda k, t: deltas.append((k, t)))
    assert msg == {"role": "assistant", "content": "回落结果"}
    assert deltas == []


def test_streaming_client_raises_after_delta_emitted(monkeypatch):
    """已回调过增量后失败：直接抛出（不回落，否则调用方会看到重复文本）。"""
    def completion(**kwargs):
        def frames():
            yield _chunk(content="已输出")
            raise RuntimeError("boom")

        return frames()

    deltas: list[tuple[str, str]] = []
    client = _client(monkeypatch, completion)
    with pytest.raises(RuntimeError):
        client.chat([{"role": "user", "content": "hi"}], None, on_delta=lambda k, t: deltas.append((k, t)))
    assert deltas == [("text", "已输出")]


# ====================== InMemoryRunner：过程事件 ======================

class _ScriptedClient:
    """按调用次序返回预设回复的假模型客户端，并记录每次调用是否传入了增量回调。"""

    def __init__(self, script: list[dict]) -> None:
        self._script = list(script)
        self.streaming: list[bool] = []

    def chat(self, messages, tools, user_id=None, on_delta=None):
        self.streaming.append(on_delta is not None)
        reply = self._script.pop(0)
        if on_delta is not None:
            for kind, text in reply.get("deltas", []):
                on_delta(kind, text)
        return {"role": "assistant", "content": reply.get("content"),
                "tool_calls": reply.get("tool_calls")}


def _tool_call(call_id: str, name: str, arguments: str) -> dict:
    return {"id": call_id, "type": "function", "function": {"name": name, "arguments": arguments}}


#: 三次模型调用：①队长决定「加载技能 + 转交专家」②专家输出结论 ③队长输出最终回答
_SCRIPT = [
    {"content": None, "deltas": [("reasoning", "想想")], "tool_calls": [
        _tool_call("a", "load_skill", '{"skill_name": "投研"}'),
        _tool_call("b", "transfer_to_agent", '{"agent_name": "RiskExpert"}'),
    ]},
    {"content": "专家结论", "deltas": [("text", "专家"), ("text", "结论")]},
    {"content": "最终回答", "deltas": [("text", "最终"), ("text", "回答")]},
]


def _build_runner():
    client = _ScriptedClient(_SCRIPT)
    skill = rt.ToolSpec("load_skill", "加载技能", {"type": "object"},
                        handler=lambda args: {"success": True, "skill_name": args["skill_name"]})
    expert = rt.LlmAgent(name="RiskExpert", model=rt.ChatModel(client=client), output_key="risk")
    boss = rt.LlmAgent(name="Boss", model=rt.ChatModel(client=client, tools=[skill]), sub_agents=[expert])
    return rt.InMemoryRunner(boss, "app"), client


def test_runner_emits_process_events_in_order():
    """传 sink：过程事件按动作发生顺序推送，模型走流式补全，文本事件带 streamed 标记。"""
    runner, client = _build_runner()
    events: list[dict] = []
    texts = [e for e in runner.run_async("u", "s", rt.Content.from_text("问题"), sink=events.append)]

    assert [e["type"] for e in events] == [
        "run_start",
        "llm_start", "llm_delta", "llm_end",
        "tool_start", "tool_end",
        "transfer",
        "llm_start", "llm_delta", "llm_delta", "llm_end",
        "llm_start", "llm_delta", "llm_delta", "llm_end",
    ]
    by_type = {t: [e for e in events if e["type"] == t] for t in {e["type"] for e in events}}
    assert by_type["run_start"][0]["name"] == "问题" and by_type["run_start"][0]["agent"] == "Boss"
    assert by_type["llm_delta"][0] == {"type": "llm_delta", "agent": "Boss", "kind": "reasoning", "text": "想想"}
    assert "ts" not in by_type["llm_delta"][0], "增量帧不带时间戳（高频，时间线只用开始/结束帧）"
    # 结束帧与 trace 同形：ts / result / durationMs
    assert by_type["llm_end"][0]["result"] == "调用工具: load_skill, transfer_to_agent"
    assert isinstance(by_type["llm_end"][0]["durationMs"], int) and "ts" in by_type["llm_end"][0]
    tool_start, tool_end = by_type["tool_start"][0], by_type["tool_end"][0]
    assert tool_start["name"] == "load_skill" and tool_start["args"] == {"skill_name": "投研"}
    assert tool_end["result"].startswith('{"success": true') and isinstance(tool_end["durationMs"], int)
    assert by_type["transfer"][0]["name"] == "RiskExpert"
    assert all("ts" in e for t, items in by_type.items() if t != "llm_delta" for e in items)

    # 事件流里的各段文本 == 生成器产出的文本事件
    assert [e.stringify_content() for e in texts] == ["专家结论", "最终回答"]
    assert [e.author for e in texts] == ["RiskExpert", "Boss"]
    assert all(e.streamed for e in texts), "逐字推送过的文本事件应标记 streamed"
    assert client.streaming == [True, True, True]


def test_runner_without_sink_keeps_previous_behavior():
    """不传 sink：模型不流式（on_delta=None），文本事件 streamed=False，trace 仍是原 5 种事件。"""
    runner, client = _build_runner()
    texts = list(runner.run_async("u", "s", rt.Content.from_text("问题")))
    assert [e.stringify_content() for e in texts] == ["专家结论", "最终回答"]
    assert not any(e.streamed for e in texts)
    assert client.streaming == [False, False, False]

    session = runner.session_service.get_session("app", "u", "s")
    assert [t["type"] for t in session.trace] == [
        "run_start", "llm_call", "tool", "transfer", "llm_call", "agent_text", "llm_call", "agent_text",
    ]
    for t in session.trace:
        assert {"seq", "ts", "type", "agent"} <= set(t)


# ====================== ChatService.handle_message_events ======================

class _Register:
    appName = "app"
    agentId = "investment-advisor"

    def __init__(self, runner: rt.InMemoryRunner) -> None:
        self.runner = runner


def _chat_service(runner: rt.InMemoryRunner) -> tuple[ChatService, list[tuple]]:
    """只装配事件流所需依赖的 ChatService：上下文构建与落库替换为记录器（不触网、不连库）。"""
    service = ChatService.__new__(ChatService)
    service._factory = Obj(get_ai_agent_register_vo=lambda agent_id: _Register(runner)
                           if agent_id == "investment-advisor" else None)
    persisted: list[tuple] = []
    service._build_user_context_message = lambda agent_id, user_id, message: f"用户问题：{message}"
    service._persist_turn = lambda *args: persisted.append(args)
    return service, persisted


def test_handle_message_events_streams_frames_and_persists():
    """过程帧按序产出，done 收尾（带完整回答与轨迹），且 done 在历史落库之后给出。"""
    runner, _ = _build_runner()
    service, persisted = _chat_service(runner)

    frames = list(service.handle_message_events("investment-advisor", "u", "s", "问题"))

    assert [f["type"] for f in frames][:3] == ["run_start", "llm_start", "llm_delta"]
    assert frames[0]["name"] == "问题", "run_start 帧应带原始提问，而非拼好上下文的用户消息"
    assert frames[-1]["type"] == "done"
    text_frames = [f for f in frames if f["type"] == "text"]
    assert [(f["agent"], f["text"], f["streamed"]) for f in text_frames] == [
        ("RiskExpert", "专家结论", True), ("Boss", "最终回答", True),
    ]
    done = frames[-1]
    assert done["content"] == "专家结论\n最终回答"
    assert [t["type"] for t in done["trace"]] == [
        "run_start", "llm_call", "tool", "transfer", "llm_call", "agent_text", "llm_call", "agent_text",
    ]
    # 落库一次：(register_vo, userId, sessionId, 提问, 完整回答, 轨迹起点)
    assert len(persisted) == 1 and persisted[0][1:] == ("u", "s", "问题", "专家结论\n最终回答", 0)


def test_handle_message_events_error_frame(monkeypatch):
    """模型调用抛异常：以 error 帧收尾（对外只给统一文案），不落库。"""
    client = _ScriptedClient([])
    client.chat = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("upstream down"))
    boss = rt.LlmAgent(name="Boss", model=rt.ChatModel(client=client))
    service, persisted = _chat_service(rt.InMemoryRunner(boss, "app"))

    frames = list(service.handle_message_events("investment-advisor", "u", "s", "问题"))

    assert [f["type"] for f in frames] == ["run_start", "llm_start", "error"]
    assert frames[-1]["message"] == "未知失败"
    assert persisted == []


def test_handle_message_events_ping_while_idle(monkeypatch):
    """长时间无事件时发 ping 保活帧（模型调用期间连接不断）。"""
    monkeypatch.setattr("app.domain.agent.service.chat_service._EVENT_IDLE_SECONDS", 0.05)
    client = _ScriptedClient([{"content": "慢回答"}])

    def slow_chat(messages, tools, user_id=None, on_delta=None):
        time.sleep(0.3)
        return _ScriptedClient.chat(client, messages, tools, user_id=user_id, on_delta=on_delta)

    client.chat = slow_chat
    boss = rt.LlmAgent(name="Boss", model=rt.ChatModel(client=client))
    service, _ = _chat_service(rt.InMemoryRunner(boss, "app"))

    types = [f["type"] for f in service.handle_message_events("investment-advisor", "u", "s", "问题")]

    assert types[0] == "run_start" and types[-1] == "done" and "ping" in types


def test_handle_message_events_unknown_agent():
    """agentId 不存在：与阻塞对话一致，抛 E0001。"""
    runner, _ = _build_runner()
    service, _ = _chat_service(runner)
    with pytest.raises(Exception) as exc:
        list(service.handle_message_events("no-such-agent", "u", "s", "问题"))
    assert getattr(exc.value, "code", None) == "E0001"


# ====================== 前端：SSE 解析 ======================

def test_iter_sse_frames_parses_events_and_skips_comments():
    """event:/data: 帧 → dict；注释行（connected / ping）忽略；JSON 里的换行原样还原。"""
    body = (
        ": connected\n\n"
        "event: run_start\n"
        'data: {"type": "run_start", "agent": "Boss", "ts": 1.5}\n'
        "\n"
        "event: llm_delta\n"
        'data: {"type": "llm_delta", "agent": "Boss", "kind": "text", "text": "第一行\\n第二行"}\n'
        "\n"
        ": ping\n\n"
        "event: done\n"
        'data: {"type": "done", "content": "第一行\\n第二行"}\n'
        "\n"
    )
    resp = httpx.Response(200, headers={"content-type": "text/event-stream"},
                          content=body.encode("utf-8"), request=httpx.Request("POST", "http://t/x"))
    frames = list(web_api.iter_sse_frames(resp))
    assert [f["type"] for f in frames] == ["run_start", "llm_delta", "done"]
    assert frames[1]["text"] == "第一行\n第二行"
    assert frames[2]["content"] == "第一行\n第二行"


def test_iter_sse_frames_takes_type_from_event_field():
    """data 里没有 type 时以 event: 行为准（SSE 规范语义）。"""
    body = "event: ping\ndata: {}\n\n"
    resp = httpx.Response(200, content=body.encode("utf-8"), request=httpx.Request("POST", "http://t/x"))
    assert [f["type"] for f in web_api.iter_sse_frames(resp)] == ["ping"]


def _mock_agent_service(monkeypatch, handler) -> None:
    """把前端的共享 HTTP 客户端换成走假传输的客户端（不触网）。"""
    monkeypatch.setattr(web_api, "http", lambda: httpx.Client(transport=httpx.MockTransport(handler)))
    monkeypatch.setattr(web_api, "_headers", lambda: {})


def _sse(*frames: dict, comments: str = "") -> httpx.Response:
    body = comments + "".join(f"event: {f['type']}\ndata: {json.dumps(f, ensure_ascii=False)}\n\n" for f in frames)
    return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=body.encode("utf-8"))


def test_agent_chat_events_dispatches_frames_until_error(monkeypatch):
    """事件逐条回调；error 帧作为终止帧，返回 (False, 原因)，其后的帧不再处理。"""
    frames = [
        {"type": "run_start", "agent": "Boss"},
        {"type": "error", "message": "未知失败"},
        {"type": "done", "content": "不应到达"},
    ]
    _mock_agent_service(monkeypatch, lambda req: _sse(*frames, comments=": connected\n\n"))
    got: list[dict] = []
    ok, info = web_api.agent_chat_events("a", 1, "s", "问题", got.append)
    assert (ok, info) == (False, "未知失败")
    assert [f["type"] for f in got] == ["run_start", "error"]


def test_agent_chat_events_done_and_truncated_stream(monkeypatch):
    """done 帧 → (True, "")；流没给终止帧就断了 → (False, 提示重试)。"""
    _mock_agent_service(monkeypatch, lambda req: _sse({"type": "done", "content": "回答"}))
    assert web_api.agent_chat_events("a", 1, "s", "问题", lambda f: None) == (True, "")

    _mock_agent_service(monkeypatch, lambda req: _sse({"type": "run_start"}))
    ok, info = web_api.agent_chat_events("a", 1, "s", "问题", lambda f: None)
    assert ok is False and "提前结束" in info


def test_agent_chat_events_old_backend_is_reported_as_unsupported(monkeypatch):
    """旧版 8091 没有该接口（404 JSON）：返回 EVENTS_UNSUPPORTED，页面据此回落阻塞对话。"""
    _mock_agent_service(monkeypatch, lambda req: httpx.Response(404, json={"detail": "Not Found"}))
    got: list[dict] = []
    ok, info = web_api.agent_chat_events("a", 1, "s", "问题", got.append)
    assert (ok, info) == (False, web_api.EVENTS_UNSUPPORTED) and got == []


def test_agent_chat_events_session_error_body(monkeypatch):
    """建会话失败的统一 Response 错误体（HTTP 200 JSON）：把 info 作为原因返回。"""
    _mock_agent_service(monkeypatch, lambda req: httpx.Response(200, json={"code": "E0001", "info": "智能体ID不存在"}))
    ok, info = web_api.agent_chat_events("no-such", 1, "", "问题", lambda f: None)
    assert (ok, info) == (False, "智能体ID不存在")


def test_agent_chat_events_connection_failure(monkeypatch):
    """8091 未启动：连接异常 → (False, 可读原因)，不抛出。"""
    def handler(request):
        raise httpx.ConnectError("refused", request=request)

    _mock_agent_service(monkeypatch, handler)
    ok, info = web_api.agent_chat_events("a", 1, "s", "问题", lambda f: None)
    assert ok is False and "8091" in info


# ====================== 前端：过程事件折算 ======================

T0 = 1000.0  # 基准时刻（秒）

#: 一轮「队长加载技能 → 转交专家 → 专家输出 → 队长改调工具」的过程事件（未结束）
_EVENTS = [
    {"type": "run_start", "agent": "Boss", "ts": T0, "name": "问题"},
    {"type": "llm_start", "agent": "Boss", "ts": T0 + 0.1},
    {"type": "llm_delta", "agent": "Boss", "kind": "reasoning", "text": "想想"},
    {"type": "llm_delta", "agent": "Boss", "kind": "reasoning", "text": "…"},
    {"type": "llm_end", "agent": "Boss", "ts": T0 + 1.3, "result": "调用工具: load_skill", "durationMs": 1200},
    {"type": "tool_start", "agent": "Boss", "ts": T0 + 1.3, "name": "load_skill", "args": {"skill_name": "投研"}},
    {"type": "tool_end", "agent": "Boss", "ts": T0 + 1.35, "name": "load_skill", "args": {"skill_name": "投研"},
     "result": "SKILL…", "durationMs": 50},
    {"type": "llm_start", "agent": "Boss", "ts": T0 + 1.4},
    {"type": "llm_end", "agent": "Boss", "ts": T0 + 2.4, "result": "调用工具: transfer_to_agent", "durationMs": 1000},
    {"type": "transfer", "agent": "Boss", "ts": T0 + 2.4, "name": "RiskExpert"},
    {"type": "llm_start", "agent": "RiskExpert", "ts": T0 + 2.4},
    {"type": "llm_delta", "agent": "RiskExpert", "kind": "text", "text": "专家"},
    {"type": "llm_delta", "agent": "RiskExpert", "kind": "text", "text": "结论"},
]


def test_reduce_events_in_progress():
    """生成中：未结束的模型调用以「思考中…」占位，已到的正文是临时文本（尚未确认）。"""
    state = agent_events.reduce_events(_EVENTS)
    assert state["answer"] == "专家结论" and state["provisional"] is True
    assert state["done"] is None and state["error"] is None
    kinds = [(e["type"], e["agent"], e.get("_open"), e.get("result")) for e in state["trace"]]
    assert kinds == [
        ("run_start", "Boss", None, None),
        ("llm_call", "Boss", False, "调用工具: load_skill"),
        ("tool", "Boss", False, "SKILL…"),
        ("llm_call", "Boss", False, "调用工具: transfer_to_agent"),
        ("transfer", "Boss", None, None),
        ("llm_call", "RiskExpert", True, "思考中…"),
    ]
    assert [e["seq"] for e in state["trace"]] == [1, 2, 3, 4, 5, 6]
    assert state["trace"][1]["reasoning"] == "想想…", "推理模型的思考文本挂在该次模型调用上"
    assert state["trace"][2]["name"] == "load_skill" and state["trace"][2]["args"] == {"skill_name": "投研"}


def test_reduce_events_done():
    """结束：各段文本确认拼接；模型改调工具前的临时文本被撤回；done 帧原样给出。"""
    events = _EVENTS + [
        {"type": "llm_end", "agent": "RiskExpert", "ts": T0 + 3.9, "result": "输出文本", "durationMs": 1500},
        {"type": "text", "agent": "RiskExpert", "ts": T0 + 3.9, "text": "专家结论"},
        {"type": "llm_start", "agent": "Boss", "ts": T0 + 4.0},
        {"type": "llm_delta", "agent": "Boss", "kind": "text", "text": "我先查一下"},
        {"type": "llm_end", "agent": "Boss", "ts": T0 + 5.0, "result": "调用工具: queryRealtimeMarket",
         "durationMs": 1000},
        {"type": "tool_start", "agent": "Boss", "ts": T0 + 5.0, "name": "queryRealtimeMarket", "args": {"code": "600519"}},
        {"type": "tool_end", "agent": "Boss", "ts": T0 + 6.0, "name": "queryRealtimeMarket", "args": {"code": "600519"},
         "result": "…", "durationMs": 1000},
        {"type": "llm_start", "agent": "Boss", "ts": T0 + 6.1},
        {"type": "llm_delta", "agent": "Boss", "kind": "text", "text": "最终回答"},
        {"type": "llm_end", "agent": "Boss", "ts": T0 + 8.0, "result": "输出文本", "durationMs": 1900},
        {"type": "text", "agent": "Boss", "ts": T0 + 8.0, "text": "最终回答"},
        {"type": "done", "ts": T0 + 8.1, "content": "专家结论\n最终回答", "trace": [{"type": "run_start"}]},
    ]
    state = agent_events.reduce_events(events)
    assert state["answer"] == "专家结论\n最终回答" and state["provisional"] is False
    assert state["done"]["trace"] == [{"type": "run_start"}]
    assert all(not e.get("_open") for e in state["trace"])
    tools = [e for e in state["trace"] if e["type"] == "tool"]
    assert [(t["name"], t["durationMs"]) for t in tools] == [("load_skill", 50), ("queryRealtimeMarket", 1000)]
    # 队长「先说后做」：调工具前说的那句从回答里撤回，留作该次决策的说明
    decisions = [e for e in state["trace"] if e["type"] == "llm_call" and e["agent"] == "Boss"]
    assert [d.get("narration") for d in decisions] == [None, None, "我先查一下", None]


def test_chat_run_buffer_snapshot_is_isolated():
    """缓冲：feed 追加、snapshot 取只读快照（之后的 feed 不影响已取快照）。"""
    buf = agent_events.ChatRunBuffer()
    buf.feed(_EVENTS[0])
    first = buf.snapshot()
    buf.feed(_EVENTS[1])
    assert first["trace"] == [{"type": "run_start", "agent": "Boss", "ts": T0, "name": "问题", "seq": 1}]
    assert len(buf.snapshot()["trace"]) == 2
    assert buf.mode == agent_events.MODE_EVENTS


# ====================== 前端：轨迹时间线 ======================

def test_trajectory_view_lanes_and_stats():
    """泳道归类（技能单列）、时间块起止、统计口径（时长/轮次/调用/子调用）。"""
    events = _EVENTS[:10] + [
        {"type": "llm_start", "agent": "RiskExpert", "ts": T0 + 2.4},
        {"type": "tool_start", "agent": "RiskExpert", "ts": T0 + 3.0, "name": "queryStockNews", "args": {"code": "600519"}},
        {"type": "tool_end", "agent": "RiskExpert", "ts": T0 + 4.0, "name": "queryStockNews", "args": {"code": "600519"},
         "result": "…", "durationMs": 1000},
        {"type": "llm_end", "agent": "RiskExpert", "ts": T0 + 5.0, "result": "调用工具: queryStockNews", "durationMs": 2600},
        {"type": "agent_text", "agent": "RiskExpert", "ts": T0 + 5.0, "result": "专家结论"},
        {"type": "llm_call", "agent": "Boss", "ts": T0 + 7.0, "result": "输出文本", "durationMs": 2000},
        {"type": "agent_text", "agent": "Boss", "ts": T0 + 7.0, "result": "最终回答"},
    ]
    view = ui.trajectory_view(agent_events.reduce_events(events)["trace"])
    rel = lambda b: (b["lane"], b["kind"], round(b["start"] - T0, 1), round(b["end"] - T0, 1), b["running"])  # noqa: E731
    assert [rel(b) for b in view["blocks"]] == [
        ("input", "input", 0.0, 0.0, False),
        ("model", "model", 0.1, 1.3, False),      # 队长决策
        ("skill", "skill", 1.3, 1.4, False),      # load_skill 单列「技能」泳道
        ("model", "model", 1.4, 2.4, False),
        ("expert", "expert", 2.4, 5.0, False),    # 子调用：转交 → 专家给出结论
        ("model", "model", 2.4, 5.0, False),      # 专家的模型调用
        ("tool", "tool", 3.0, 4.0, False),        # 普通工具归「工具」泳道
        ("model", "model", 5.0, 7.0, False),      # 队长收尾
    ]
    assert view["root"] == "Boss"
    assert view["stats"] == {"durationMs": 7000, "rounds": 3, "calls": 2, "subCalls": 1}


def test_trajectory_view_running_extends_to_now():
    """生成中：进行中的模型块与专家块延伸到「现在」，总时长随之增长。"""
    trace = agent_events.reduce_events(_EVENTS)["trace"]
    view = ui.trajectory_view(trace, running=True, now=T0 + 6.0)
    model_blocks = [b for b in view["blocks"] if b["lane"] == "model"]
    expert = [b for b in view["blocks"] if b["lane"] == "expert"][0]
    assert model_blocks[-1]["running"] and round(model_blocks[-1]["end"] - T0, 1) == 6.0
    assert expert["running"] and round(expert["end"] - T0, 1) == 6.0
    assert view["stats"]["durationMs"] == 6000


def test_trajectory_html_renders_lanes_blocks_and_dimming():
    """泳道 HTML：五行泳道标签、每个时间块一个色带；搜索时未命中的块变淡。"""
    trace = agent_events.reduce_events(_EVENTS)["trace"]
    view = ui.trajectory_view(trace)
    html = ui.trajectory_html(view)
    for _lane, label in ui.TRAJECTORY_LANES:
        assert f">{label}</span>" in html
    assert html.count('class="lghj-traj-blk') == len(view["blocks"])
    assert "加载技能：投研" in html and "子调用：" in html, "悬停提示应给出技能名 / 专家名"

    hit = ui.trajectory_html(view, "load_skill")
    assert hit.count("lghj-traj-dim") == sum(1 for b in view["blocks"] if b["kind"] not in ("input", "skill"))


def test_trajectory_axis_ticks_are_bounded():
    """时间轴刻度数有界：普通跨度取整档，超长跨度按 10 分钟向上取整。"""
    trace = agent_events.reduce_events(_EVENTS)["trace"]
    short = ui.trajectory_html(ui.trajectory_view(trace), "")
    assert short.count("<span style=\"left:") <= 9

    long = ui.trajectory_html(ui.trajectory_view([], running=True, now=T0 + 40_000), "")
    assert long.count("<span style=\"left:") <= 9


def test_format_duration():
    assert ui.format_duration(830) == "0.8s"
    assert ui.format_duration(12_400) == "12.4s"
    assert ui.format_duration(65_000) == "1m05s"
    assert ui.format_duration(None) == "—"
