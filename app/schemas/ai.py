"""
AI Agent 资源 Schema
====================
RESTful 契约层：定义流式对话、会话资源与长期记忆的请求/响应结构。
两个 Agent（办公 / 编程）共用同一套端点，人格由 assistant_type 区分；
传 auto 时由服务端按规则路由到具体 Agent（见 app/services/agent_router.py）。

SSE 事件不走这里的模型：流式响应由 app/routers/ai_api.py 直接序列化
app/services/agent_service.py 产出的 dict，事件字段契约见该文件顶部注释。
"""
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field

# Agent 人格：office=办公智能体，coding=编程智能体
AssistantType = Literal["office", "coding"]


# ---------- 请求 ----------

class ChatStreamRequest(BaseModel):
    """发起一轮流式对话（POST /api/v1/ai/chat/stream）"""
    session_id: Optional[str] = Field(
        None, description="会话 ID；为空则自动新建会话，新 ID 由首个 session 事件返回"
    )
    assistant_type: str = Field(
        ...,
        min_length=1,
        max_length=32,
        description="Agent 类型：office / coding，或 auto（按规则路由到具体 Agent）",
    )
    message: str = Field(..., min_length=1, max_length=8000, description="用户本轮输入")
    context: Optional[Dict[str, Any]] = Field(
        None, description="前端附带的上下文（选中代码、文件路径等），预留字段"
    )
    attachment_ids: List[str] = Field(
        default_factory=list,
        description="本轮携带的附件 ID 列表（先经 POST /api/v1/ai/attachments 上传获得），"
                    "超出上限的部分会被忽略",
    )


class ChatAnswerRequest(BaseModel):
    """回答 Agent 的提问（POST /api/v1/ai/chat/answers）

    question_id 来自流式响应中的 question 事件；answer 是用户选中的选项
    或自由输入内容（前端按「、」拼接多选）。回答会唤醒同一轮的 ask_user 工具，
    生成沿原 SSE 流继续。
    """
    question_id: str = Field(..., min_length=1, max_length=64, description="提问 ID")
    answer: str = Field(..., min_length=1, max_length=2000, description="用户回答文本")


class SessionCreate(BaseModel):
    """新建空会话（POST /api/v1/ai/sessions）"""
    assistant_type: AssistantType = Field(..., description="Agent 类型：office / coding")
    title: Optional[str] = Field(None, max_length=60, description="会话标题，默认「新对话」")


# ---------- 响应 ----------

class AttachmentOut(BaseModel):
    """聊天附件元数据（上传返回 / 消息内嵌 / run_python 产物）"""
    id: str = Field(..., description="附件 ID（uuid hex）")
    filename: str = Field(..., description="原始文件名（仅展示用）")
    mime: str = Field(..., description="MIME 类型")
    size: int = Field(..., description="字节数")
    kind: str = Field(..., description="类别：image / text / excel / pdf / word / ppt")


class ChatMessageOut(BaseModel):
    """会话中的单条消息"""
    id: str = Field(..., description="消息 ID")
    role: str = Field(..., description="角色：user / assistant")
    content: str = Field(..., description="消息正文")
    timestamp: int = Field(..., description="毫秒时间戳")
    attachments: List[AttachmentOut] = Field(
        default_factory=list, description="消息携带的附件（仅 user 消息可能有）"
    )


class ContextUsageOut(BaseModel):
    """会话结束后的上下文占用（done.context_usage / 会话 JSON 的 context_usage）"""
    used_tokens: int = Field(..., description="本轮结束后的上下文 token 数（上游 usage 优先，估算兜底）")
    max_tokens: int = Field(..., description="上下文预算（AGENT_CONTEXT_MAX_TOKENS）")
    percent: float = Field(..., description="占用百分比")


class ChatSessionOut(BaseModel):
    """会话资源。列表接口不含 messages，详情接口含。"""
    id: str = Field(..., description="会话 ID")
    assistant_type: str = Field(..., description="当前 Agent id（office / coding，可能随路由切换）")
    title: str = Field(..., description="会话标题")
    created_at: int = Field(..., description="创建时间（毫秒）")
    updated_at: int = Field(..., description="最后更新时间（毫秒）")
    message_count: Optional[int] = Field(None, description="消息条数（仅列表接口返回）")
    messages: Optional[List[ChatMessageOut]] = Field(None, description="完整消息流（仅详情接口返回）")
    context_usage: Optional[ContextUsageOut] = Field(
        None, description="最近一轮结束后的上下文占用（详情接口返回，前端进度条用）"
    )


class SessionListOut(BaseModel):
    """会话列表（按 updated_at 倒序分页）"""
    sessions: List[ChatSessionOut] = Field(default_factory=list, description="会话摘要列表")
    total: int = Field(..., description="符合筛选条件的会话总数")


class MemoryItemOut(BaseModel):
    """单条长期记忆"""
    id: str = Field(..., description="记忆 ID")
    type: str = Field(..., description="类型：preference / fact / project")
    content: str = Field(..., description="记忆内容")
    created_at: int = Field(..., description="首次记录时间（毫秒）")
    updated_at: int = Field(..., description="最近更新时间（毫秒）")
    source: str = Field(..., description="来源：extract=对话后自动抽取")


class MemoryOut(BaseModel):
    """当前用户的长期记忆"""
    user_id: str = Field(..., description="用户 ID")
    updated_at: int = Field(..., description="最近更新时间（毫秒），从未写入为 0")
    items: List[MemoryItemOut] = Field(default_factory=list, description="记忆条目")


class MemoryDocsUpdate(BaseModel):
    """手动更新记忆 Markdown（PUT /api/v1/agent/memory）。

    字段为 null 表示不修改该文件；内容为对应文件的完整新文本，
    单文件上限 8000 字符（与服务端 _CURATE_DOC_MAX_CHARS 一致）。"""
    user_md: Optional[str] = Field(
        None, max_length=8000, description="USER.md 完整内容（用户偏好）；null 表示不修改"
    )
    memory_md: Optional[str] = Field(
        None, max_length=8000, description="MEMORY.md 完整内容（项目事实）；null 表示不修改"
    )


class AgentOut(BaseModel):
    """可选的 Agent（GET /api/v1/ai/agents），供前端渲染入口卡/下拉"""
    id: str = Field(..., description="Agent id，同时作为 assistant_type 的取值")
    display_name: str = Field(..., description="展示名")
    description: str = Field(..., description="一句话说明")
    enabled: bool = Field(..., description="是否启用")


class AgentStatusOut(BaseModel):
    """Agent 运行状态（GET /api/v1/ai/status），用于联调时确认上游连通性与 mock 状态"""
    provider: str = Field("relay", description="上游类型：relay（中转站）/ deepseek")
    base_url: str = Field(..., description="中转站地址")
    model: str = Field(..., description="请求中携带的 model 字段（上游会忽略）")
    mock: bool = Field(..., description="是否为本地 mock 模式")
    memory_enabled: bool = Field(..., description="长期记忆是否开启")
    reachable: Optional[bool] = Field(None, description="中转站是否可达；mock 模式下为 null")
    status_code: Optional[int] = Field(None, description="健康检查返回的状态码")
    health: Optional[Dict[str, Any]] = Field(None, description="中转站 /health 响应体")
    error: Optional[str] = Field(None, description="探测失败原因")
    note: Optional[str] = Field(None, description="附加说明")
