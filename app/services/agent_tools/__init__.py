"""
Agent 工具包
============
对外入口：build_registry(profile) 按 Profile 的工具分组与功能开关组装工具集。

可用性规则：
- 工具白名单来自 Agent Profile 的 tool_groups（见 app/services/agent_profiles.py），
  功能开关只负责二次收紧；
- 技能开关开启且该 Profile 的技能目录非空 → 注册 read_skill；白名单含 run_python
  且代码执行开关开启才追加；
- 白名单含 send_mail 且邮件开关开启 → 注册 send_mail（独立于技能开关）；
- 路由开启、存在多个已启用 Agent 且拿到会话上下文 → 注册 switch_agent；
- 提问开关开启且拿到会话与用户上下文 → 注册 ask_user（向用户提问并暂停本轮）。

每轮对话新建一次 registry（小对象，开销可忽略）：不缓存是为了保留
「技能目录热加载」语义——往技能目录丢文件后下一轮立即可用，无需重启。
"""
from typing import Any, Optional

from app.core.config import settings
from app.services import skill_service
from app.services.agent_profiles import AgentProfile, list_profiles, profile_tool_names
from app.services.agent_tools.registry import ToolRegistry
from app.services.agent_tools.tools import (
    make_ask_user_tool,
    make_read_skill_tool,
    make_run_python_tool,
    make_send_mail_tool,
    make_switch_agent_tool,
)

__all__ = ["ToolRegistry", "build_registry"]


def build_registry(
    profile: AgentProfile,
    *,
    session_id: Optional[str] = None,
    memory: Optional[Any] = None,
    user_id: Optional[str] = None,
) -> ToolRegistry:
    """按 Profile 白名单、配置开关与技能装载情况，组装该 Agent 的工具注册表

    switch_agent 仅在路由开启、存在多个已启用 Agent 且拿到会话上下文时挂载
    （设计稿 5.5）；ask_user 需要会话与用户上下文（回答归属校验），
    缺上下文（如单元测试直接构造）时不挂载。
    """
    allowed = set(profile_tool_names(profile))
    registry = ToolRegistry(profile.id)
    if (
        "read_skill" in allowed
        and settings.AGENT_SKILLS_ENABLED
        and skill_service.list_skills(profile.skills_dir)
    ):
        registry.register(make_read_skill_tool(profile.id, profile.skills_dir))
        if "run_python" in allowed and settings.AGENT_CODE_EXEC_ENABLED:
            registry.register(make_run_python_tool(profile.id))
    if "send_mail" in allowed and settings.AGENT_MAIL_ENABLED:
        registry.register(make_send_mail_tool(profile.id))
    if (
        settings.AGENT_ROUTING_ENABLED
        and len(list_profiles()) > 1
        and session_id
        and memory is not None
    ):
        registry.register(make_switch_agent_tool(profile.id, session_id, memory))
    if settings.AGENT_ASK_USER_ENABLED and session_id and user_id:
        registry.register(make_ask_user_tool(profile.id, session_id, user_id))
    return registry
