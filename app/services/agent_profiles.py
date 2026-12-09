"""
Agent Profile 注册表
====================
把「一个 Agent」的配置收敛到一处：人格（prompt_key）、技能目录、工具分组、
工具轮数上限与生成参数。新增 Agent 只改本文件 + 在 prompts.py 加一份短提示词，
不再分别改 prompts、skill_service 与 agent_tools 的 if/else。

对齐 docs/agent_profile_routing_design.md 第 4 节：
- id 同时作为 session.assistant_type 的值，字段名与历史会话不变；
- tool_groups 映射到 TOOL_GROUPS，具体工具仍受 AGENT_* 功能开关二次约束；
- skills_dir 是 storage/skills 下的子目录名（内置 Profile 与 id 相同）。

生成参数参考 little-coder 的模型 profile：温度与 max_tokens 跟着角色走，
避免全局一刀切（编程更保守，办公略放宽）。
"""
from dataclasses import dataclass
from typing import Dict, Optional, Tuple


@dataclass(frozen=True)
class AgentProfile:
    """一个 Agent 的静态配置"""

    id: str                        # 唯一标识，同时写入 session.assistant_type
    display_name: str              # 前端展示名
    description: str               # 给入口卡/路由规则看的一句话
    prompt_key: str                # app.core.prompts.SYSTEM_PROMPTS 的键
    skills_dir: str                # storage/skills 下的技能目录名
    tool_groups: Tuple[str, ...]   # 工具组，见 TOOL_GROUPS
    max_tool_rounds: Optional[int] = None   # None = 用 settings.AGENT_SKILL_MAX_TOOL_ROUNDS
    enabled: bool = True
    temperature: float = 0.3
    max_tokens: int = 8192


# 工具组 → 工具名。core 默认挂载；mail 仅办公 Agent 挂载；
# retrieval / internal_api 预留给后续 RAG 与内部接口。
TOOL_GROUPS: Dict[str, Tuple[str, ...]] = {
    "core": ("read_skill", "run_python"),
    "mail": ("send_mail",),
}

AGENT_PROFILES: Dict[str, AgentProfile] = {
    "office": AgentProfile(
        id="office",
        display_name="办公智能体",
        description="撰写文书与邮件、整理信息、按技能生成办公文件。",
        prompt_key="office",
        skills_dir="office",
        tool_groups=("core", "mail"),
        temperature=0.3,
        max_tokens=8192,
    ),
    "coding": AgentProfile(
        id="coding",
        display_name="编程智能体",
        description="审查与编写项目代码、诊断 Bug、补充测试。",
        prompt_key="coding",
        skills_dir="coding",
        tool_groups=("core",),
        temperature=0.2,
        max_tokens=8192,
    ),
}


def get_profile(agent_id: str) -> AgentProfile:
    """按 id 取 Profile；未知 id 回退办公 Profile（与旧版兜底行为一致）"""
    return AGENT_PROFILES.get(agent_id) or AGENT_PROFILES["office"]


def is_enabled_agent(agent_id: str) -> bool:
    """是否为注册表内已启用的 Agent id（路由校验用，不接受 auto）"""
    profile = AGENT_PROFILES.get(agent_id)
    return bool(profile and profile.enabled)


def list_profiles(enabled_only: bool = True):
    """按注册顺序列出 Profile（后续供 /ai/agents 与路由使用）"""
    return [
        profile
        for profile in AGENT_PROFILES.values()
        if profile.enabled or not enabled_only
    ]


def profile_tool_names(profile: AgentProfile) -> Tuple[str, ...]:
    """展开 Profile 的工具组，得到该角色允许的工具名白名单"""
    names = []
    for group in profile.tool_groups:
        names.extend(TOOL_GROUPS.get(group, ()))
    return tuple(names)
