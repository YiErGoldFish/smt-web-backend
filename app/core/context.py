"""
请求上下文模块
==============
存放跨模块共享的请求级上下文变量（ContextVar）。

设计说明：
    本模块是零依赖的"叶子模块"，不导入项目内任何其他模块。
    logging 与 middleware 都依赖这里的上下文变量，将其独立出来可以
    彻底避免 logging <-> middleware 之间的循环导入。

ContextVar 特性：
    Python 3.7+ 引入，用于在异步环境中安全传递上下文数据，
    每个异步任务（请求）拥有独立的副本，天然适配 FastAPI/ASGI。
"""

from contextvars import ContextVar

# 当前请求的唯一标识：由请求日志中间件写入，日志模块读取
# 用途：把单个请求的全部日志串联起来，便于问题定位
request_id_context_var: ContextVar[str] = ContextVar("request_id", default="")
