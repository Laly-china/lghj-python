# -*- coding: utf-8 -*-
"""agent_events.py —— AI 投顾过程事件缓冲（线程安全）与折算（纯计算，不依赖 Streamlit）

AI 投顾页的后台线程消费 8091 的 SSE 过程事件流（/api/v1/chat_events），每条事件经
ChatRunBuffer.feed 写入；页面的刷新片段定时取快照渲染。本模块只做「事件流 → 可渲染
状态」的折算，渲染在 components.py：
- reduce_events：把过程事件折算成与 /api/v1/trace 同形的事件列表——已结束的动作取其
  结束事件，未结束的模型/工具调用以「进行中」占位（_open=True）。思考芯片面板、管家
  状态灯、轨迹时间线因此不必区分「实时」与「回放」；
- 同时给出回答文本（已确认的各段 + 正在生成的临时文本）与终止帧（done / error）。
"""

from __future__ import annotations

import threading
from typing import Any

# 模型思考文本（推理模型的 reasoning 增量）只保留尾部，防止长思考撑爆前端
_REASONING_CLIP = 4000
# 输出结论事件的结果摘要长度（对齐 8091 trace 的 agent_text 截断）
_TEXT_CLIP = 120

#: 事件流模式：走过程事件流（回答逐字流出 + 执行过程实时可见）
MODE_EVENTS = "events"
#: 回落模式：8091 版本过旧（无 /api/v1/chat_events），阻塞对话 + 轮询 /trace
MODE_LEGACY = "legacy"


def reduce_events(events: list[dict[str, Any]]) -> dict[str, Any]:
    """把一轮对话的过程事件（按到达顺序）折算成可渲染状态。

    返回：
        trace    与 /api/v1/trace 同形的事件列表；进行中的模型/工具调用 _open=True、
                 durationMs=None，result 为「思考中…」/「执行中…」。模型调用另附：
                 reasoning（推理模型的思考文本）、narration（该次决策前模型说的话，
                 如「我先查一下行情」——模型先吐字再调工具时，这段字会从回答区移到这里）
        answer   回答文本 = 已确认的各段文本 + 正在生成的临时文本
        provisional  回答尾部是否有正在生成、尚未确认的文本
        done / error  终止帧（未到则为 None）
    """
    trace: list[dict[str, Any]] = []
    texts: list[str] = []
    open_llm: dict[str, Any] | None = None            # 最近一个未结束的模型调用（trace 中的同一对象）
    open_tools: dict[tuple[str, str], dict[str, Any]] = {}  # (agent, name) -> 未结束的工具调用
    done: dict[str, Any] | None = None
    error: dict[str, Any] | None = None

    for e in events:
        etype = e.get("type")
        if etype == "llm_delta":
            if open_llm is not None:
                piece = str(e.get("text") or "")
                if e.get("kind") == "reasoning":
                    open_llm["reasoning"] = ((open_llm.get("reasoning") or "") + piece)[-_REASONING_CLIP:]
                else:
                    open_llm["_text"] = open_llm.get("_text", "") + piece
            continue
        if etype == "text":
            text = str(e.get("text") or "")
            texts.append(text)
            trace.append({
                "type": "agent_text", "agent": e.get("agent"), "ts": e.get("ts"),
                "result": text[:_TEXT_CLIP] + ("…" if len(text) > _TEXT_CLIP else ""),
            })
            continue
        if etype == "done":
            done = e
            continue
        if etype == "error":
            error = e
            continue

        if etype == "llm_start":
            open_llm = {"type": "llm_call", "agent": e.get("agent"), "ts": e.get("ts"),
                        "result": "思考中…", "durationMs": None, "_open": True}
            trace.append(open_llm)
        elif etype == "llm_end":
            # 结束事件覆盖占位的 ts/result/durationMs
            target = open_llm if open_llm is not None else {"type": "llm_call", "agent": e.get("agent")}
            if open_llm is None:
                trace.append(target)
            target.update({k: v for k, v in e.items() if k != "type"})
            target["_open"] = False
            # 模型常先说一句「我先查一下…」再调工具：这段话不属于回答，留作该次决策的说明；
            # 以文本收尾时其内容由随后的 text 事件确认，这里直接丢弃
            said = target.pop("_text", "")
            if said and str(e.get("result") or "").startswith("调用工具"):
                target["narration"] = said
            open_llm = None
        elif etype == "tool_start":
            key = (str(e.get("agent") or ""), str(e.get("name") or ""))
            target = {"type": "tool", "agent": e.get("agent"), "ts": e.get("ts"), "name": e.get("name"),
                      "args": e.get("args"), "result": "执行中…", "durationMs": None, "_open": True}
            open_tools[key] = target
            trace.append(target)
        elif etype == "tool_end":
            key = (str(e.get("agent") or ""), str(e.get("name") or ""))
            target = open_tools.pop(key, None)
            if target is None:
                target = {"type": "tool", "agent": e.get("agent")}
                trace.append(target)
            target.update({k: v for k, v in e.items() if k != "type"})
            target["_open"] = False
        else:  # run_start / transfer：字段与 trace 完全一致，原样收录
            trace.append(dict(e))

    for seq, ev in enumerate(trace, 1):
        ev["seq"] = seq

    provisional = (open_llm or {}).get("_text", "")
    return {
        "trace": trace,
        "answer": "\n".join(texts) + provisional,
        "provisional": bool(provisional),
        "done": done,
        "error": error,
    }


class ChatRunBuffer:
    """一轮对话的过程事件缓冲：后台线程写（feed），页面线程读（snapshot）。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._events: list[dict[str, Any]] = []
        #: events = 过程事件流；legacy = 8091 版本过旧，已回落阻塞对话（轨迹由页面轮询）
        self.mode = MODE_EVENTS

    def feed(self, event: dict[str, Any]) -> None:
        """接收一条 SSE 事件（事件流的 on_event 回调，在后台线程执行）。"""
        with self._lock:
            self._events.append(event)

    def snapshot(self) -> dict[str, Any]:
        """当前状态的只读快照（见 reduce_events）。"""
        with self._lock:
            events = list(self._events)
        return reduce_events(events)
