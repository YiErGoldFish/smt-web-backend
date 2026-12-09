from fastapi import FastAPI
import asyncio
import logging
from app.core.config import settings
from app.core.logging import logger
from app.core.cors import GlobalCORSMiddleware
from app.core.middleware import request_logging_middleware
from app.core.rate_limit import RateLimitMiddleware
from app.core.exceptions_handler import register_globel_exception_handles
from app.core.storage import ensure_storage_dirs
from app.routers import (
    auth_api, user_api, inquire_api, file_api, glass_api, sample_api,
    production_api, ict_api, knowledge_api, appstore_api,
    inspections_api, inspection_records_api, inspection_items_api, inspection_steps_api,
    feedback_api, ai_api, agent_api, rack_error_clean_api, message_api, check_api,
)



# 将标准的logging日志消息转发给loguru
class InterceptHandler(logging.Handler):
    def emit(self, record):
        # 获取对应的loguru级别
        logger_opt = logger.opt(depth=6,exception =record.exc_info)
        logger_opt.log(record.levelname, record.getMessage())

# 修改 uvicorn的日志配置
logging.getLogger("uvicorn").handlers = [InterceptHandler()]
logging.getLogger("uvicorn.access").handlers = [InterceptHandler()]

app = FastAPI(
    title="SMT_WEB",
    description="SMT智慧数据面板",
    version="1.0.0",
    docs_url="/docs",
    redoc_url="/redoc",
    openapi_url="/openapi.json",
)

# 注册请求日志中间件
app.middleware("http")(request_logging_middleware)

# 注册限流中间件
app.add_middleware(RateLimitMiddleware)

# 注册全局CORS中间件（必须最后注册 → 位于所有用户中间件最外层）
# 安全约束：通配符 "*" 与携带凭据（Cookie）互斥。
# 生产环境请在 .env 中把 CORS_ORIGINS 配置为具体域名白名单，
# 白名单模式下才允许跨域携带 HttpOnly 的 refresh_token Cookie。
# 用自研纯 ASGI 实现（app/core/cors.py）替代 Starlette CORSMiddleware：
# 后者在 BaseHTTPMiddleware（日志/限流）参与时，错误响应会绕过 CORS 加头，
# 浏览器会把 500 误报为 CORS 拦截；自研版对任何响应（含异常兜底）都加头。
cors_origins = [o.strip() for o in settings.CORS_ORIGINS.split(",") if o.strip()]
allow_all_origins = "*" in cors_origins
app.add_middleware(
    GlobalCORSMiddleware,
    allow_origins=["*"] if allow_all_origins else cors_origins,
    allow_credentials=not allow_all_origins,
    allow_methods=["*"],
    allow_headers=["*"],
)

# 注册全局异常处理器
register_globel_exception_handles(app)

# 注册路由（RESTful 资源路由，统一 /api/v1 前缀）
app.include_router(auth_api)
app.include_router(user_api)
app.include_router(inquire_api)
app.include_router(file_api)
app.include_router(sample_api)
app.include_router(glass_api)
app.include_router(production_api)
app.include_router(ict_api)
app.include_router(knowledge_api)
app.include_router(appstore_api)
app.include_router(inspections_api)
app.include_router(inspection_records_api)
app.include_router(inspection_items_api)
app.include_router(inspection_steps_api)
app.include_router(feedback_api)
app.include_router(ai_api)
app.include_router(agent_api)
app.include_router(rack_error_clean_api)
app.include_router(message_api)
app.include_router(check_api)

# 初始化本地存储目录（知识库/点检 JSON 数据落盘位置）
ensure_storage_dirs()

# 启动期挂起的后台任务；保留引用，否则任务对象可能在完成前被 GC 回收
_startup_tasks: set[asyncio.Task] = set()


@app.on_event("startup")
async def startup_net_share_auth():
    """启动时自动认证网盘共享（NET_SHARE_ENABLED=true 时生效）。

    探测/写凭据是阻塞的 SMB/子进程调用，放线程池执行避免卡住事件循环；
    认证失败只告警不阻断启动（文件接口会 500，其余功能正常）。
    """
    if not settings.NET_SHARE_ENABLED:
        logger.info("NET_SHARE_ENABLED=false，跳过网盘共享自动认证")
        return
    import asyncio
    from app.core.net_share_auth import ensure_net_share_auth

    await asyncio.to_thread(ensure_net_share_auth)


@app.on_event("startup")
async def startup_agent_maintenance():
    """LLM 配置自检 + Agent 后台维护任务启动（记忆 curator / autocompact）。

    自检失败只告警；维护任务是可取消的 asyncio 后台循环，
    应用关闭时由 agent_service.cancel_background_tasks 统一收尾。
    """
    from app.core import llm
    from app.services.agent_memory import AgentMemoryService
    from app.services.agent_service import start_maintenance_tasks

    # 自检要连 LLM 上游，连不到时等满 5s 才返回。--reload 期间 uvicorn 已经占住端口，
    # 这 5s 里进来的请求只会排在 backlog 上等，前端表现为 axios 5000ms timeout，
    # 所以自检放后台，不占用启动路径。
    verify_task = asyncio.create_task(llm.verify_model_config())
    _startup_tasks.add(verify_task)
    verify_task.add_done_callback(_startup_tasks.discard)
    start_maintenance_tasks(AgentMemoryService())


@app.on_event("startup")
async def startup_check_generation():
    from app.services.check_worker import start_check_worker
    start_check_worker()


@app.on_event("startup")
async def startup_file_pack_worker():
    from app.services.file_pack_worker import start_file_pack_worker
    start_file_pack_worker()


@app.on_event("startup")
async def startup_sample_expiry_worker():
    from app.services.sample_worker import start_sample_worker
    start_sample_worker()


@app.on_event("shutdown")
async def shutdown_sample_expiry_worker():
    from app.services.sample_worker import stop_sample_worker
    await stop_sample_worker()


@app.on_event("shutdown")
async def shutdown_file_pack_worker():
    from app.services.file_pack_worker import stop_file_pack_worker
    await stop_file_pack_worker()


@app.on_event("shutdown")
async def shutdown_check_generation():
    from app.services.check_worker import stop_check_worker
    await stop_check_worker()


@app.on_event("shutdown")
async def shutdown_cleanup():
    """应用关闭时清理所有后台任务"""
    import asyncio
    from app.services.knowledge_service import _background_tasks
    from app.services.agent_service import cancel_background_tasks
    
    if _background_tasks:
        logger.info(f"正在取消 {_background_tasks.__len__()} 个后台任务...")
        for task in _background_tasks:
            task.cancel()
        
        # 等待所有任务完成取消
        await asyncio.gather(*_background_tasks, return_exceptions=True)
        logger.info("所有后台任务已清理完成")

    # Agent 的长期记忆抽取任务（独立跟踪集合）
    await cancel_background_tasks()

