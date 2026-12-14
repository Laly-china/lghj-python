"""AI 智能体对话服务实现类。

复现自原 Java 类：
    ai-agent-scaffoid-feng-domain/.../agent/service/IChatService.java
    ai-agent-scaffoid-feng-domain/.../agent/service/chat/ChatService.java

核心功能（逻辑与文案严格照抄原 Java）：
- 查询已装配的智能体配置列表
- 创建会话（userId -> sessionId 内存 Map 复用，线程安全）
- 阻塞式对话 / 流式对话（事件流）/ 过程事件流（逐字输出 + 执行过程可视化）
- 自动注入用户交易画像上下文（仅 investment-advisor；上限 6000 字符，超出截断）
"""

from __future__ import annotations

import logging
import queue
import threading
from collections.abc import Iterator

from app.domain.agent.adapter.model.entity import ChatCommandEntity
from app.domain.agent.adapter.model.valobj import AgentTableVO, AiAgentAutoConfigProperties
from app.domain.agent.adapter.port import SimTradeProfilePort
from app.domain.agent.service.armory.factory import DefaultArmoryFactory
from app.domain.agent.service.armory.runtime import Content, Event, InMemoryRunner, Part
from app.types.app_exception import AppException
from app.types.response_code import ResponseCode

logger = logging.getLogger(__name__)

# 过程事件流空闲多久发一次 ping（秒）：模型首字延迟/耗时工具期间保持连接不断
_EVENT_IDLE_SECONDS = 15.0
# run_start 过程事件里原始提问的截断长度（对齐 runtime 轨迹的提问摘要长度）
_QUESTION_CLIP = 100


def _error_message(exc: Exception) -> str:
    """执行失败时对外给出的原因：业务异常用其文案，其余按统一「未知失败」。"""
    if isinstance(exc, AppException):
        try:
            return exc.info or ResponseCode(exc.code).info
        except ValueError:  # noqa: BLE001 —— 非标准 code 时只能给统一文案
            return ResponseCode.UN_ERROR.info
    return ResponseCode.UN_ERROR.info


class ChatService:
    """AI 智能体对话服务（专门服务于【投资顾问 AI 智能体】）。"""

    #: 投资顾问智能体唯一标识（固定ID，照抄原 Java）
    INVESTMENT_ADVISOR_AGENT_ID = "investment-advisor"

    #: 交易画像上下文最大长度限制，防止超长导致AI模型处理失败（照抄原 Java）
    MAX_PROFILE_CONTEXT_LENGTH = 6000

    def __init__(
        self,
        default_armory_factory: DefaultArmoryFactory,
        ai_agent_auto_config_properties: AiAgentAutoConfigProperties,
        sim_trade_profile_port: SimTradeProfilePort,
    ) -> None:
        self._factory = default_armory_factory
        self._properties = ai_agent_auto_config_properties
        self._sim_trade_profile_port = sim_trade_profile_port
        # 专家团权重服务（可选项；未绑定时权重注入自动跳过）
        # 注：原「userId->sessionId 会话缓存」已随 main 的历史落库改造移除
        # （create_session 改为每次新建，配合「新建对话」与历史持久化语义）
        self._expert_team_service = None

    def bind_expert_team_service(self, service) -> None:
        """绑定专家团服务（由应用启动装配注入，避免构造参数改动影响复现契约）。"""
        self._expert_team_service = service

    # ====================== 对外接口：查询AI智能体配置列表 ======================

    def query_ai_agent_config_list(self) -> list[AgentTableVO]:
        """查询所有可用的 AI 智能体配置列表（对齐原 Java queryAiAgentConfigList）。"""
        tables = self._properties.tables
        agent_list: list[AgentTableVO] = []
        if tables:
            for vo in tables.values():
                if vo.agent is not None:
                    agent_list.append(vo.agent)
        return agent_list

    # ====================== 对外接口：创建AI对话会话 ======================

    def create_session(self, agent_id: str | None, user_id: str | None) -> str:
        """创建用户与 AI 的对话会话（每次调用都新建，配合「新建对话」与历史落库语义）。

        原 Java：userSessions.computeIfAbsent(userId, uid -> runner.sessionService()
            .createSession(appName, uid).blockingGet().id()) —— 同一用户复用同一会话；
        本工程扩展历史持久化后改为每次新建：否则多轮「新建对话」都会折进同一
        历史行（标题永远停在首问、列表看不到新增），新开对话亦无法隔离上下文。
        会话上下文仍由前端 advisor_session 在单次页面会话内复用。
        """
        register_vo = self._factory.get_ai_agent_register_vo(agent_id or "")
        if register_vo is None:
            # 智能体ID不存在
            raise AppException(ResponseCode.E0001.value, ResponseCode.E0001.info)

        runner: InMemoryRunner = register_vo.runner
        return runner.session_service.create_session(
            register_vo.appName, user_id or ""
        ).id

    # ====================== 对外接口：处理消息 ======================

    def handle_message(self, agent_id: str | None, user_id: str | None, session_id: str | None, message: str | None) -> list[str]:
        """阻塞式处理用户消息，返回各事件文本列表（对齐原 Java handleMessage）。"""
        register_vo = self._factory.get_ai_agent_register_vo(agent_id or "")
        if register_vo is None:
            raise AppException(ResponseCode.E0001.value, ResponseCode.E0001.info)

        runner: InMemoryRunner = register_vo.runner
        trace_start = self._trace_start_len(register_vo, user_id or "", session_id or "")
        user_msg = Content.from_text(self._build_user_context_message(agent_id or "", user_id or "", message or ""))
        events: Iterator[Event] = runner.run_async(user_id or "", session_id or "", user_msg)

        outputs: list[str] = []
        for event in events:
            outputs.append(event.stringify_content())

        # 本工程扩展：历史落库（MySQL；失败仅告警不阻断对话）
        self._persist_turn(register_vo, user_id, session_id, message or "",
                           "\n".join(outputs), trace_start)
        return outputs

    # ====================== 扩展辅助：轨迹切片与历史落库（原 Java 无） ======================

    def _trace_start_len(self, register_vo, user_id: str, session_id: str) -> int:
        """运行前的会话轨迹长度（用于切出本轮新增事件）。"""
        session = register_vo.runner.session_service.get_session(register_vo.appName, user_id, session_id)
        return len(session.trace) if session is not None else 0

    def _trace_slice(self, register_vo, user_id: str, session_id: str, start: int) -> list[dict]:
        """切出本轮运行新增的轨迹事件。"""
        session = register_vo.runner.session_service.get_session(register_vo.appName, user_id, session_id)
        return list(session.trace[start:]) if session is not None else []

    def _persist_turn(self, register_vo, user_id: str | None, session_id: str | None,
                      user_text: str, assistant_text: str, trace_start: int) -> None:
        """一轮对话写入 MySQL 历史（agent_chat_session / agent_chat_message）。"""
        try:
            from app.infrastructure import chat_store

            trace = self._trace_slice(register_vo, user_id or "", session_id or "", trace_start)
            chat_store.record_turn(
                session_id=session_id or "",
                agent_id=register_vo.agentId,
                user_id=user_id or "",
                user_text=user_text,
                assistant_text=assistant_text,
                trace=trace,
            )
        except Exception:  # noqa: BLE001 存储不可用时降级为仅内存会话
            logger.warning("persist chat history failed", exc_info=True)

    def handle_message_stream(self, agent_id: str | None, user_id: str | None, session_id: str | None, message: str | None) -> Iterator[Event]:
        """流式处理用户消息，返回事件生成器（对齐原 Java handleMessageStream）。"""
        register_vo = self._factory.get_ai_agent_register_vo(agent_id or "")
        if register_vo is None:
            raise AppException(ResponseCode.E0001.value, ResponseCode.E0001.info)

        runner: InMemoryRunner = register_vo.runner
        trace_start = self._trace_start_len(register_vo, user_id or "", session_id or "")
        user_msg = Content.from_text(self._build_user_context_message(agent_id or "", user_id or "", message or ""))

        def _persisting(gen: Iterator[Event]) -> Iterator[Event]:
            """透传事件流，耗尽后落库历史（对齐阻塞路径的持久化语义）。"""
            outputs: list[str] = []
            for event in gen:
                outputs.append(event.stringify_content())
                yield event
            self._persist_turn(register_vo, user_id, session_id, message or "",
                               "\n".join(outputs), trace_start)

        # 直接返回流，不阻塞，前端实时接收
        return _persisting(runner.run_async(user_id or "", session_id or "", user_msg))

    def handle_message_events(
        self, agent_id: str | None, user_id: str | None, session_id: str | None, message: str | None
    ) -> Iterator[dict]:
        """过程事件流（本工程扩展）：按发生顺序逐条产出一次对话的过程事件。

        每条事件为 dict，type 取值：
        - run_start / llm_start / llm_delta / llm_end / tool_start / tool_end / transfer
          —— 执行过程，动作发生时即给出（见 runtime.PROCESS_*；未收尾的动作即「正在进行」）；
        - text —— 某位智能体的一段最终文本（streamed=True 表示此前已由 llm_delta 逐字给出）；
        - done —— 正常结束（历史已落库），带 content（完整回答）与 trace（本轮轨迹）；
        - error —— 执行失败，带 message；ping —— 空闲保活（长时间无事件时保持连接）。

        智能体在独立线程内运行：模型调用是阻塞的，只有把它与「取事件」解耦，
        增量文本才能在调用进行中被取走。
        """
        register_vo = self._factory.get_ai_agent_register_vo(agent_id or "")
        if register_vo is None:
            raise AppException(ResponseCode.E0001.value, ResponseCode.E0001.info)

        runner: InMemoryRunner = register_vo.runner
        trace_start = self._trace_start_len(register_vo, user_id or "", session_id or "")
        user_msg = Content.from_text(self._build_user_context_message(agent_id or "", user_id or "", message or ""))

        events: queue.Queue = queue.Queue()
        # 消费方停止取事件（客户端断开）后置 False：之后的事件直接丢弃，避免无人消费时无限堆积
        consuming = [True]

        def _sink(event: dict) -> None:
            if not consuming[0]:
                return
            if event.get("type") == "run_start":
                # 运行时只知道拼好上下文的用户消息；对外给原始提问（轨迹图「提问」标记用）
                event = {**event, "name": (message or "")[:_QUESTION_CLIP]}
            events.put(event)

        def _run() -> None:
            outputs: list[str] = []
            try:
                for event in runner.run_async(user_id or "", session_id or "", user_msg, sink=_sink):
                    text = event.stringify_content()
                    if text:
                        outputs.append(text)
                        _sink({"type": "text", "agent": event.author, "text": text, "streamed": event.streamed})
                content = "\n".join(outputs)
                # 与阻塞 / 文本流路径相同的落库语义（存储失败仅告警，不阻断）
                self._persist_turn(register_vo, user_id, session_id, message or "", content, trace_start)
                _sink({
                    "type": "done",
                    "content": content,
                    "trace": self._trace_slice(register_vo, user_id or "", session_id or "", trace_start),
                })
            except Exception as exc:  # noqa: BLE001 —— 失败以 error 事件收尾，详细原因写日志
                logger.error("agent events run failed", exc_info=True)
                _sink({"type": "error", "message": _error_message(exc)})

        threading.Thread(target=_run, name="agent-events", daemon=True).start()
        try:
            while True:
                try:
                    event = events.get(timeout=_EVENT_IDLE_SECONDS)
                except queue.Empty:
                    yield {"type": "ping"}
                    continue
                yield event
                if event["type"] in ("done", "error"):
                    return
        finally:
            consuming[0] = False

    def handle_message_command(self, command: ChatCommandEntity) -> list[str]:
        """复杂消息处理：文本 + 文件 + 内联数据（对齐原 Java handleMessage(ChatCommandEntity)）。"""
        register_vo = self._factory.get_ai_agent_register_vo(command.agentId or "")
        if register_vo is None:
            raise AppException(ResponseCode.E0001.value, ResponseCode.E0001.info)

        parts: list[Part] = []
        # 先加入系统上下文（用户ID + 交易画像）
        parts.append(Part(text=self._build_user_context_message(command.agentId or "", command.userId or "", "")))
        # 1. 文本消息
        for text in command.texts or []:
            parts.append(Part(text=text.message or ""))
        # 2. 文件（URL 方式）：DeepSeek 为文本模型，URI 部件以文本占位（偏差见交付报告）
        for file in command.files or []:
            parts.append(Part(text=f"[文件] {file.fileUri} ({file.mimeType})"))
        # 3. 内联数据（如图片字节流）
        for inline in command.inlineDatas or []:
            size = len(inline.bytes) if inline.bytes else 0
            parts.append(Part(text=f"[内联数据] ({inline.mimeType}) {size} bytes"))

        runner: InMemoryRunner = register_vo.runner
        content = Content(role="user", parts=parts)
        events = runner.run_async(command.userId or "", command.sessionId or "", content)

        outputs: list[str] = []
        for event in events:
            outputs.append(event.stringify_content())
        return outputs

    # ====================== 扩展：执行轨迹与团队结构（Agent 流程可视化，原 Java 无） ======================

    def get_trace(self, agent_id: str | None, user_id: str | None, session_id: str | None) -> list[dict]:
        """查询会话的执行轨迹事件列表（供前端管家团队状态灯与思考面板消费）。

        - agentId 无效：抛 E0001（与创建会话一致的语义）；
        - 会话不存在（服务重启后 / 未创建）：返回空列表宽和降级。
        """
        register_vo = self._factory.get_ai_agent_register_vo(agent_id or "")
        if register_vo is None:
            raise AppException(ResponseCode.E0001.value, ResponseCode.E0001.info)

        runner: InMemoryRunner = register_vo.runner
        session = runner.session_service.get_session(register_vo.appName, user_id or "", session_id or "")
        if session is None:
            return []
        return list(session.trace)

    def get_team(self, agent_id: str | None) -> dict:
        """查询智能体团队结构（Supervisor + 专家职能 + 可用工具名）。

        前端管家卡片的单一数据源：专家的 name/description/outputKey 均来自装配 yml。
        """
        register_vo = self._factory.get_ai_agent_register_vo(agent_id or "")
        if register_vo is None:
            raise AppException(ResponseCode.E0001.value, ResponseCode.E0001.info)

        runner: InMemoryRunner = register_vo.runner
        supervisor = runner.agent
        experts = [
            {
                "name": sub.name,
                "description": sub.description or "",
                "outputKey": getattr(sub, "output_key", None),
            }
            for sub in supervisor.sub_agents
        ]
        model = getattr(supervisor, "model", None)
        tools = [t.name for t in model.tools] if model is not None else []
        return {
            "agentId": register_vo.agentId,
            "supervisor": {"name": supervisor.name, "description": supervisor.description or ""},
            "experts": experts,
            "tools": tools,
        }

    # ====================== 核心：构建用户上下文消息（自动注入交易画像） ======================

    def _build_user_context_message(self, agent_id: str, user_id: str, message: str) -> str:
        """构建给 AI 的用户上下文消息（拼接文案照抄原 Java buildUserContextMessage）。"""
        builder: list[str] = []
        # 系统提示：限定AI只能查询当前用户的数据
        builder.append(
            f"系统上下文：当前用户ID为 {user_id}。如需查询用户个性化交易画像，只能使用该用户ID，不要查询其他用户。"
        )

        # 查询并添加用户交易画像（仅投资顾问智能体）
        profile_json = self._query_sim_trade_profile_context(agent_id, user_id)
        if profile_json and profile_json.strip():
            builder.append(
                f"\n当前用户模拟交易画像JSON：{profile_json}"
                "\n请优先基于这份画像分析账户资金、持仓、近期委托、近期成交、交易行为标签和仓位集中度。"
            )

        # 注入用户自定义的专家团权重（仅投资顾问智能体；未自定义时不注入）
        weight_ctx = self._query_expert_weight_context(agent_id, user_id)
        if weight_ctx:
            builder.append(weight_ctx)

        # 本工程扩展：用户个人知识库文档清单（全体智能体可见，提示可调用检索工具）
        try:
            from app.infrastructure import chat_store

            kb_titles = chat_store.list_kb_titles(user_id, limit=10)
        except Exception:  # noqa: BLE001 存储不可用时跳过注入
            kb_titles = []
        if kb_titles:
            builder.append(
                f"\n用户个人知识库文档：{'、'.join(kb_titles)}。"
                "如需引用其中的内容，请调用 queryKnowledgeBase 工具检索。"
            )

        # 添加用户问题
        if message and message.strip():
            builder.append(f"\n用户问题：{message}")

        return "".join(builder)

    def _query_expert_weight_context(self, agent_id: str, user_id: str) -> str:
        """查询用户自定义的专家团权重上下文（仅投资顾问智能体）。"""
        if self.INVESTMENT_ADVISOR_AGENT_ID != agent_id:
            return ""
        if self._expert_team_service is None:
            return ""
        try:
            return self._expert_team_service.render_weight_context(user_id)
        except Exception:  # noqa: BLE001 权重注入失败不应阻断对话
            logger.warning("渲染专家团权重上下文失败 userId=%s", user_id, exc_info=True)
            return ""

    def _query_sim_trade_profile_context(self, agent_id: str, user_id: str) -> str:
        """查询用户模拟交易画像（仅投资顾问智能体；超长截断到 6000 字符）。"""
        # 非投资顾问智能体，不返回画像
        if self.INVESTMENT_ADVISOR_AGENT_ID != agent_id:
            return ""

        # 远程调用获取画像JSON
        profile_json = self._sim_trade_profile_port.query_profile_json(user_id)
        # 空或长度正常，直接返回
        if profile_json is None or len(profile_json) <= self.MAX_PROFILE_CONTEXT_LENGTH:
            return profile_json or ""
        # 超长截断
        return profile_json[: self.MAX_PROFILE_CONTEXT_LENGTH] + "...[truncated]"
