"""
Agent 内置工具集
================
把三个既有工具（read_skill / run_python / send_mail）包装成统一的 Tool 实例：

- 工具定义（name/description/parameters）直接引用各服务模块里的现有常量，
  保证与旧版逐字一致、单一来源；
- execute 闭包绑定 assistant_type，日志行与旧版 agent_service._execute_tool 一致；
- run_python 依赖 workspace 入参（本轮未启用代码执行时为 None，返回引导文案）。

工厂函数返回新建实例（无共享状态），由 build_registry 按开关条件注册。
"""
from typing import Any, Dict, Optional

from app.core.config import settings
from app.core.logging import logger
from app.services import ask_user_service, code_exec_service, mail_tool_service, skill_service
from app.services.agent_profiles import is_enabled_agent, list_profiles
from app.services.agent_tools.base import Tool
from app.services.code_exec_service import RUN_PYTHON_TOOL, RUN_PYTHON_TOOL_NAME
from app.services.mail_tool_service import SEND_MAIL_TOOL, SEND_MAIL_TOOL_NAME
from app.services.skill_service import READ_SKILL_TOOL, SKILL_READ_TOOL_NAME

SWITCH_AGENT_TOOL_NAME = "switch_agent"

ASK_USER_TOOL_NAME = "ask_user"

# 提问选项的清洗上限：数量与单条长度都收紧，避免模型把整段说明塞进按钮
_ASK_OPTIONS_MAX = 6
_ASK_OPTION_MAX_CHARS = 40


def _make_tool(wire: Dict[str, Any], executor) -> Tool:
    """从旧版 wire 格式常量构造 Tool（description/parameters 原样引用）"""
    fn = wire["function"]
    return Tool(
        name=fn["name"],
        description=fn["description"],
        parameters=fn["parameters"],
        execute=executor,
    )


def make_read_skill_tool(agent_id: str, skills_dir: str) -> Tool:
    """read_skill 工具：读取技能包文档正文（短同步文件读，直接在事件循环内执行）

    agent_id 仅用于日志标识；skills_dir 决定读取哪个技能目录。
    """

    async def execute(args: Dict[str, Any], workspace: Optional[Any]) -> str:
        skill_name = str(args.get("skill_name") or "")
        path = args.get("path")
        logger.info(
            f"Agent({agent_id}) 调用 {SKILL_READ_TOOL_NAME} skill={skill_name} path={path}"
        )
        return skill_service.read_skill(skills_dir, skill_name, path)

    return _make_tool(READ_SKILL_TOOL, execute)


def make_run_python_tool(assistant_type: str) -> Tool:
    """run_python 工具：在工作区子进程里执行模型写的 Python 代码"""

    async def execute(args: Dict[str, Any], workspace: Optional[Any]) -> str:
        if workspace is None:
            return "run_python 工具本轮不可用，请基于已有信息直接回答。"
        code = str(args.get("code") or "")
        logger.info(f"Agent({assistant_type}) 调用 {RUN_PYTHON_TOOL_NAME}，代码 {len(code)} 字符")
        return await code_exec_service.execute_python(workspace, code)

    return _make_tool(RUN_PYTHON_TOOL, execute)


def make_switch_agent_tool(agent_id: str, session_id: str, memory: Any) -> Tool:
    """switch_agent 工具：把会话转交给另一 Agent，下一轮生效（设计稿 5.5）

    只写待切换信号，不切本轮人格与工具集——一轮内重建 system prompt 会让
    已经展开的上下文与工具结果失去一致性。
    """
    profiles = list_profiles()
    agent_ids = [profile.id for profile in profiles]
    choices = "、".join(f"{profile.id}（{profile.display_name}）" for profile in profiles)

    async def execute(args: Dict[str, Any], workspace: Optional[Any]) -> str:
        target = str(args.get("agent") or "").strip()
        reason = str(args.get("reason") or "").strip() or "未说明原因"
        logger.info(f"Agent({agent_id}) 调用 {SWITCH_AGENT_TOOL_NAME} → {target}（{reason}）")
        if not is_enabled_agent(target):
            return f"未知或未启用的助手：{target}。可选：{choices}。"
        if target == agent_id:
            return f"当前已经是 {target} 助手，无需切换。"
        if not await memory.set_pending_agent(session_id, target, reason):
            return "切换失败：会话不存在，请直接继续回答。"
        return (
            f"已请求切换到 {target} 助手，将在下一轮生效；"
            "本轮请继续用现有工具完成当前回答，并告知用户下一轮会由该助手接手。"
        )

    return Tool(
        name=SWITCH_AGENT_TOOL_NAME,
        description=(
            "请求把后续对话转交给另一位助手（下一轮生效）。仅当用户任务明显属于"
            f"另一位助手的职责时调用，普通提问不要切换。可选：{choices}。"
        ),
        parameters={
            "type": "object",
            "properties": {
                "agent": {
                    "type": "string",
                    "enum": agent_ids,
                    "description": "目标助手 id",
                },
                "reason": {
                    "type": "string",
                    "description": "转交原因（一句话，便于审计）",
                },
            },
            "required": ["agent", "reason"],
        },
        execute=execute,
    )


def make_ask_user_tool(agent_id: str, session_id: str, user_id: str) -> Tool:
    """ask_user 工具：向用户弹出一个结构化问题并暂停本轮等待回答

    仅在信息缺失且显著影响结果时使用。回答经 POST /api/v1/ai/chat/answers 唤醒，
    作为工具结果回填后模型继续生成；超时则引导模型基于合理假设继续。
    """

    async def execute(args: Dict[str, Any], workspace: Optional[Any]) -> str:
        question = str(args.get("question") or "").strip()
        if not question:
            return "问题描述为空，请重新调用 ask_user 并给出明确、简短的问题。"
        raw_options = args.get("options") or []
        options = [
            str(item).strip()[:_ASK_OPTION_MAX_CHARS]
            for item in (raw_options if isinstance(raw_options, list) else [])
            if str(item).strip()
        ][:_ASK_OPTIONS_MAX]
        logger.info(
            f"Agent({agent_id}) 调用 {ASK_USER_TOOL_NAME}，选项 {len(options)} 个"
        )
        answered, text = await ask_user_service.ask(
            session_id=session_id,
            user_id=user_id,
            question=question,
            options=options,
            multi_select=bool(args.get("multi_select")),
            allow_free_text=args.get("allow_free_text") is not False,
            timeout_seconds=float(settings.AGENT_ASK_USER_TIMEOUT_SECONDS),
        )
        return f"用户回答：{text}" if answered else text

    return Tool(
        name=ASK_USER_TOOL_NAME,
        description=(
            "当信息不足且缺失信息会明显影响结果时，向用户弹出选择题卡片并暂停等待回答。"
            "一次只问一个关键问题；能自行判断或从上下文得到的信息不要问；"
            "简单确认不要使用本工具。建议提供 2-4 个简短选项，并允许用户自由补充。"
        ),
        parameters={
            "type": "object",
            "properties": {
                "question": {
                    "type": "string",
                    "description": "要问用户的问题（一句话，避免把多个问题合并）",
                },
                "options": {
                    "type": "array",
                    "items": {"type": "string"},
                    "maxItems": _ASK_OPTIONS_MAX,
                    "description": "2-4 个简短选项；为空表示只让用户自由输入",
                },
                "multi_select": {
                    "type": "boolean",
                    "description": "是否允许多选，默认 false",
                },
                "allow_free_text": {
                    "type": "boolean",
                    "description": "是否允许用户自由输入补充，默认 true",
                },
            },
            "required": ["question"],
        },
        execute=execute,
    )


def make_send_mail_tool(assistant_type: str) -> Tool:
    """send_mail 工具：经公司邮件接口真实发信（仅办公 Agent 注册）"""

    async def execute(args: Dict[str, Any], workspace: Optional[Any]) -> str:
        logger.info(
            f"Agent({assistant_type}) 调用 {SEND_MAIL_TOOL_NAME}，收件人={args.get('recipients')}"
        )
        return await mail_tool_service.execute_send_mail(args)

    return _make_tool(SEND_MAIL_TOOL, execute)
