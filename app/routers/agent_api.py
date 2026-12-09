"""
Agent 记忆档案路由（/api/v1/agent）
===================================
记忆 V2 的记忆面板端点：USER.md / MEMORY.md 两个 Markdown 档案的查看、
手动编辑与清空。与 /api/v1/ai/memory（旧版 items JSON 端点）并存：

- GET    /api/v1/agent/memory  返回 {"user_md": "...", "memory_md": "..."} 原文
- PUT    /api/v1/agent/memory  更新（body 里为 None 的文件不修改），单文件上限 8000 字符
- DELETE /api/v1/agent/memory  清空当前用户的全部记忆档案（含 history.jsonl 与游标）

权限：一律只操作当前登录用户本人的档案（user_id 来自鉴权信息，不接受参数）。
"""
from fastapi import APIRouter, Depends

from app.core.response import success
from app.dependencies import CurrentUser, get_current_user_info
from app.schemas.ai import MemoryDocsUpdate
from app.schemas.exception import BusinessException, ErrorCode
from app.services.agent_service import AgentService

agent_api = APIRouter(prefix="/api/v1/agent", tags=["AI"])


@agent_api.get("/memory")
async def get_memory_docs(
    user: CurrentUser = Depends(get_current_user_info),
    service: AgentService = Depends(),
):
    """读取当前用户的记忆档案原文（记忆 V2 的 USER.md / MEMORY.md）"""
    docs = await service.memory.read_memory_docs(user.user_id)
    return success(data=docs)


@agent_api.put("/memory")
async def update_memory_docs(
    payload: MemoryDocsUpdate,
    user: CurrentUser = Depends(get_current_user_info),
    service: AgentService = Depends(),
):
    """手动更新记忆档案。body 中为 null 的文件不修改；后台 curator 与手动编辑
    共用用户级锁，不会被并发整理覆盖。"""
    if payload.user_md is None and payload.memory_md is None:
        raise BusinessException(
            code=ErrorCode.PARAM_ERROR, message="至少提供一个要更新的文件内容", status_code=400
        )
    await service.memory.write_memory_docs(user.user_id, payload.user_md, payload.memory_md)
    return success(message="保存成功")


@agent_api.delete("/memory")
async def delete_memory_docs(
    user: CurrentUser = Depends(get_current_user_info),
    service: AgentService = Depends(),
):
    """清空当前用户的全部记忆档案（Markdown、history.jsonl、游标与旧版 JSON）"""
    cleared = await service.memory.delete_memory_docs(user.user_id)
    return success(data={"cleared": cleared}, message="已清空")
