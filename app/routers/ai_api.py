"""
AI Agent 资源路由（/api/v1/ai）
===============================
两个 Agent（办公 / 编程）共用同一套端点，人格由请求体或查询参数的 assistant_type 区分，
不再按 Agent 拆成两条聊天路径——那样只是把同一个 body 字段搬到了 URL 上。
chat/stream 的 assistant_type 还接受 "auto"：首轮按规则/LLM 兜底路由，已有会话默认粘滞；
route.mode 取值 explicit / sticky / rule / llm / tool / default。

流式契约（SSE，无 event 名，靠 JSON 内的 type 字段分流）：
    data: {"type":"session","session_id":"...","assistant_type":"coding",
           "agent":{"id":"coding","display_name":"编程智能体"},
           "route":{"mode":"rule","reason":"命中 代码块"},"title":"..."}
    data: {"type":"delta","content":"你"}
    data: {"type":"tool","name":"run_python","status":"running"}
    data: {"type":"notice","event":"truncated_resume","attempt":1}
    data: {"type":"question","question_id":"q-...","session_id":"...","content":"请选择导出格式",
           "options":["PDF","Word"],"multi_select":false,"allow_free_text":true,
           "timeout_seconds":180}
    data: {"type":"heartbeat"}
    data: {"type":"done","session_id":"...","message_id":"m-...","content":"<完整回复>",
           "attachments":[{"id":"...","filename":"...","mime":"...","size":1,"kind":"ppt"}],
           "context_usage":{"used_tokens":5200,"max_tokens":32768,"percent":15.9},
           "node_id":"node-1","queue_wait_ms":0}
    data: {"type":"error","code":502,"message":"..."}
    data: [DONE]

done.attachments 是本轮 run_python 生成的产物文件（元数据形态与消息内嵌附件一致），
前端把它并入回复消息的 attachments 即复用现有附件渲染；tool 事件当前前端可忽略。
notice 是非致命状态提醒：truncated_resume=回复被 max_tokens 截断、正在自动续写（delta
随后继续追加，前端无需重置已收内容）；truncated_final=续写后仍可能不完整。
done.context_usage 是本轮结束后的上下文占用（usage 优先、估算兜底），同时持久化在
会话 JSON 的 context_usage 字段，随 GET /sessions/{id} 返回，供前端进度条在切换
会话/刷新后恢复显示。
unknown type 一律容错跳过，新增事件类型对旧前端无破坏。

done.content 带完整文本，前端用它对齐一次，防止中途丢 delta 导致内容缺失。

question 是 ask_user 工具发起的前端交互：本轮生成暂停等待，前端渲染选项卡片，
用户点击/输入后调 POST /chat/answers 提交，回答作为工具结果回填并沿原 SSE 流继续；
等待期间每 15 秒一条 heartbeat（前端忽略），防止反向代理掐断静默连接。
提问超时后后端不再等待，模型基于合理假设继续，question 卡片可提示已失效。

错误处理的分工：流开始**前**能判定的错（未登录、参数非法、会话不存在）走全局异常处理器，
返回标准信封 JSON + 对应 HTTP 状态码；流开始**后**的错（中转站不可用）无法再改状态码，
一律转成 error 事件并以 [DONE] 收尾，保证连接干净关闭。
"""
import json
from typing import Any, AsyncIterator, Dict, Optional

from fastapi import APIRouter, Depends, File, Query, UploadFile
from fastapi.responses import FileResponse, StreamingResponse

from app.core.llm import LLMUpstreamError, probe_relay
from app.core.logging import logger
from app.core.response import success
from app.dependencies import CurrentUser, get_current_user_info, get_current_user_info_flexible
from app.schemas.ai import (
    AgentOut,
    AttachmentOut,
    AssistantType,
    ChatAnswerRequest,
    ChatStreamRequest,
    SessionCreate,
)
from app.schemas.exception import BusinessException, ErrorCode
from app.services import ask_user_service, attachment_service
from app.services.agent_profiles import list_profiles
from app.services.agent_service import AgentService

ai_api = APIRouter(prefix="/api/v1/ai", tags=["AI"])

# 终止标记与 SSE 响应头
_DONE = "data: [DONE]\n\n"
_STREAM_HEADERS = {
    "Cache-Control": "no-cache",
    # 生产环境经 nginx 反代时禁用缓冲，否则增量会被攒到结束才一次性下发
    "X-Accel-Buffering": "no",
}


def _sse(event: Dict[str, Any]) -> str:
    """把事件序列化成一行 SSE。json.dumps 负责转义换行与引号，中文不转义以保持可读。"""
    return f"data: {json.dumps(event, ensure_ascii=False)}\n\n"


async def _event_stream(turn: AsyncIterator[Dict[str, Any]]) -> AsyncIterator[str]:
    """把 AgentService 产出的事件转成 SSE 文本流，并负责异常收尾

    客户端中断时 Starlette 会取消本生成器，CancelledError 属 BaseException 不会被
    下面的 except 捕获，直接向上抛出终止即可——此时连接已断，写不出也不需要写任何东西。
    """
    try:
        async for event in turn:
            yield _sse(event)
    except LLMUpstreamError as exc:
        logger.warning(f"中转站不可用，向前端推送 error 事件: {exc.message}")
        yield _sse({"type": "error", "code": exc.status_code, "message": exc.message})
    except Exception as exc:
        logger.exception(f"Agent 流式对话异常: {exc}")
        yield _sse({
            "type": "error",
            "code": ErrorCode.SERVER_ERROR,
            "message": "对话生成失败，请稍后重试",
        })
    yield _DONE


# ---------- 流式对话 ----------

@ai_api.post("/chat/stream")
async def chat_stream(
    payload: ChatStreamRequest,
    user: CurrentUser = Depends(get_current_user_info),
    service: AgentService = Depends(),
):
    """
    发起一轮流式对话（唯一的聊天端点，办公与编程 Agent 共用）
    - body：{session_id?, assistant_type, message, context?}
    - session_id 为空时自动新建会话，新 ID 由首个 session 事件返回，前端无需先调 POST /sessions
    - 响应为 text/event-stream，事件格式见本模块顶部注释
    """
    # 会话归属校验必须在返回 StreamingResponse 之前完成，否则 404 会变成半截 SSE。
    # 附件先解析出文件名供路由判类型（.py 偏编程、.pptx 偏办公），解析失败会被过滤掉
    attachment_metas = (
        attachment_service.resolve_owned(user.user_id, payload.attachment_ids)
        if payload.attachment_ids
        else []
    )
    session, decision = await service.resolve_session(
        user.user_id,
        payload.session_id,
        payload.assistant_type,
        payload.message,
        [meta.get("filename") for meta in attachment_metas],
    )
    turn = service.stream_turn(
        user_id=user.user_id,
        session=session,
        message=payload.message,
        attachment_ids=payload.attachment_ids,
        route=decision.as_event(),
    )
    return StreamingResponse(
        _event_stream(turn), media_type="text/event-stream", headers=_STREAM_HEADERS
    )


@ai_api.post("/chat/answers")
async def chat_answer(
    payload: ChatAnswerRequest,
    user: CurrentUser = Depends(get_current_user_info),
):
    """提交对 Agent 提问的回答（POST /api/v1/ai/chat/answers）

    回答会唤醒当前流中等待的 ask_user 工具，生成沿原 SSE 连接继续。
    问题超时/已回答/不属于当前用户时返回 404，前端可把卡片标记为已失效。
    """
    if not ask_user_service.answer(payload.question_id, user.user_id, payload.answer):
        raise BusinessException(
            code=ErrorCode.NOT_FOUND,
            message="提问已失效或已回答，请等待当前回复结束",
            status_code=404,
        )
    return success(data={"question_id": payload.question_id}, message="已提交")


# ---------- Agent 列表 ----------

@ai_api.get("/agents")
async def list_agents(user: CurrentUser = Depends(get_current_user_info)):
    """可选 Agent 列表（GET /api/v1/ai/agents）

    前端据此渲染入口卡/下拉，不再硬编码 office/coding；只返回已启用的 Profile。
    """
    return success(
        data=[
            AgentOut(
                id=profile.id,
                display_name=profile.display_name,
                description=profile.description,
                enabled=profile.enabled,
            )
            for profile in list_profiles()
        ]
    )


# ---------- 附件 ----------

@ai_api.post("/attachments")
async def upload_attachment(
    file: UploadFile = File(..., description="聊天附件：图片 / 文本类文件 / Excel / PDF / Word / PPT"),
    user: CurrentUser = Depends(get_current_user_info),
):
    """上传聊天附件（POST /api/v1/ai/attachments）

    返回附件元数据，前端把其中的 id 填进后续 chat/stream 请求的 attachment_ids。
    类型白名单与大小上限见 attachment_service 与 AGENT_ATTACHMENT_* 配置。
    """
    meta = await attachment_service.save(user.user_id, file)
    return success(data=AttachmentOut(**meta), message="上传成功")


@ai_api.get("/attachments/{attachment_id}/raw")
async def get_attachment_raw(
    attachment_id: str,
    user: CurrentUser = Depends(get_current_user_info_flexible),
):
    """附件本体（图片预览 / 文件下载）

    <img> 标签无法设置 Authorization Header，故鉴权兼容 ?token= query 形式
    （get_current_user_info_flexible：Header 优先，query 兜底）。
    """
    meta = attachment_service.get_owned(user.user_id, attachment_id)
    return FileResponse(
        attachment_service.blob_file(meta),
        media_type=meta["mime"],
        filename=meta["filename"],
        # 图片/PDF inline 便于新标签页直接预览；其余类型走 attachment 触发下载
        content_disposition_type="inline" if meta["kind"] in ("image", "pdf") else "attachment",
    )


# ---------- 会话资源 ----------

@ai_api.post("/sessions")
async def create_session(
    payload: SessionCreate,
    user: CurrentUser = Depends(get_current_user_info),
    service: AgentService = Depends(),
):
    """新建空会话（POST /api/v1/ai/sessions）"""
    session = await service.memory.create_session(
        user.user_id, payload.assistant_type, title=payload.title
    )
    return success(data=session, message="创建成功")


@ai_api.get("/sessions")
async def list_sessions(
    user: CurrentUser = Depends(get_current_user_info),
    service: AgentService = Depends(),
    assistant_type: Optional[AssistantType] = Query(None, description="按 Agent 类型筛选"),
    page: int = Query(1, ge=1, description="页码，从 1 开始"),
    page_size: int = Query(20, ge=1, le=100, description="每页数量，最大 100"),
):
    """当前用户的会话列表（按 updated_at 倒序，不含 messages）"""
    data = await service.memory.list_sessions(
        user.user_id, assistant_type=assistant_type, page=page, page_size=page_size
    )
    return success(data=data)


@ai_api.get("/sessions/{session_id}")
async def get_session(
    session_id: str,
    user: CurrentUser = Depends(get_current_user_info),
    service: AgentService = Depends(),
):
    """会话详情，含完整消息流"""
    session = await service.memory.get_session(session_id, user.user_id)
    if session is None:
        raise BusinessException(
            code=ErrorCode.NOT_FOUND, message="会话不存在", status_code=404
        )
    return success(data=session)


@ai_api.delete("/sessions/{session_id}")
async def delete_session(
    session_id: str,
    user: CurrentUser = Depends(get_current_user_info),
    service: AgentService = Depends(),
):
    """删除会话。不存在或不属于当前用户均按 404 处理。"""
    deleted = await service.memory.delete_session(session_id, user.user_id)
    if not deleted:
        raise BusinessException(
            code=ErrorCode.NOT_FOUND, message="会话不存在", status_code=404
        )
    return success(message="删除成功")


# ---------- 长期记忆 ----------

@ai_api.get("/memory")
async def get_memory(
    user: CurrentUser = Depends(get_current_user_info),
    service: AgentService = Depends(),
):
    """当前用户的长期记忆（跨会话生效，会被注入 system prompt）"""
    data = await service.memory.read_memory(user.user_id)
    return success(data=data)


@ai_api.delete("/memory")
async def clear_memory(
    user: CurrentUser = Depends(get_current_user_info),
    service: AgentService = Depends(),
):
    """清空当前用户的长期记忆（联调用）"""
    cleared = await service.memory.clear_memory(user.user_id)
    return success(data={"cleared": cleared}, message="已清空")


# ---------- 状态 ----------

@ai_api.get("/status")
async def agent_status(user: CurrentUser = Depends(get_current_user_info)):
    """探测中转站连通性与当前 mock 状态，联调时先打这个端点"""
    return success(data=await probe_relay())
