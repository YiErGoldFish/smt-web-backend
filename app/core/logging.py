"""
统一全局日志模块
================
本模块使用loguru库实现统一的日志管理，主要功能包括：
- 控制台日志输出（带颜色，便于开发调试）
- 每日滚动的普通日志文件（INFO及以上级别）
- 单独的错误日志文件（ERROR及以上级别）
- 日志文件自动压缩和清理
- 请求ID追踪（便于问题定位）

日志配置：
---------
- 日志级别：从配置文件读取，默认DEBUG
- 日志格式：时间 | 级别 | 模块:函数:行号 - 消息
- 日志路径：logs/daily（普通日志）和logs/error（错误日志）
- 日志保留：默认150天，自动压缩为zip格式
- 异步写入：启用enqueue参数，防止I/O阻塞

使用示例：
    from app.core.logging import logger
    
    # 记录不同级别的日志
    logger.debug("调试信息")
    logger.info("普通信息")
    logger.warning("警告信息")
    logger.error("错误信息")
    logger.exception("异常信息（包含堆栈）")
    
    # 记录业务日志
    logger.info(f"用户登录成功：user_id={user_id}")
    logger.error(f"数据库连接失败：{error}")

日志文件命名：
- 普通日志：SMT_WEB_YYYY-MM-DD.log
- 错误日志：error_YYYY-MM-DD.log
- 压缩文件：SMT_WEB_YYYY-MM-DD.log.zip

注意：
    所有日志都会自动添加request_id，
    便于追踪单个请求的完整处理流程。
"""

import sys
from pathlib import Path
from loguru import logger
from app.core.config import settings
# 从独立的零依赖上下文模块导入，避免与 middleware 形成循环导入
from app.core.context import request_id_context_var

# 获取项目根目录路径
base_path = Path(__file__).resolve().parent.parent

# 配置日志生成路径
# 从配置文件读取日志路径，并确保目录存在
LOG_INFO_DIR = base_path / Path(settings.LOG_INFO_FILE_PATH)
LOG_ERROR_DIR = base_path / Path(settings.LOG_ERROR_FILE_PATH)
LOG_INFO_DIR.mkdir(parents=True, exist_ok=True)
LOG_ERROR_DIR.mkdir(parents=True, exist_ok=True)

# 从配置文件读取日志级别和保留天数
LOG_LEVEL = settings.LOG_LEVEL
LOG_SAVE_DAYS = settings.LOG_SAVE_DAYS

# 移除loguru默认的handler，以便我们完全自定义
logger.remove()

# 自定义一个过滤器，将request_id添加到日志记录的extra字段中
def add_request_id(record):
    """
    日志过滤器：为每条日志添加request_id
    
    从上下文变量中获取当前请求的request_id，
    并添加到日志记录的extra字段中，
    便于追踪单个请求的完整处理流程。
    
    参数：
        record: loguru的日志记录对象
        
    返回：
        bool: True（总是返回True，允许所有日志通过）
        
    使用示例：
        日志输出格式：2024-01-01 10:00:00 | INFO | request_id=abc123 | app.module:function:10 - 消息内容
    """
    record["extra"]["request_id"] = request_id_context_var.get("")
    return True

# 配置输出目标

#控制台日志输出（带有颜色，适合开发调试）
logger.add(
    sys.stdout,
    format="<green>{time:YYYY-MM-DD HH:mm:ss}</green> | <level>{level: <8}</level> | pid={process.id} | request_id={extra[request_id]} | <cyan>{name}</cyan>:<cyan>{function}</cyan>:<cyan>{line}</cyan> - <level>{message}</level>",
    level = LOG_LEVEL,
    colorize= True,
    enqueue=True,
    diagnose=False,
    filter=add_request_id
)

#每日滚动的普通日志文件（生产环境核心）
logger.add(
    LOG_INFO_DIR/"SWT_WEB_{time:YYYY-MM-DD}.log",
    format="{time:YYYY-MM-DD HH:mm:ss} | {level: <8} | pid={process.id} | request_id={extra[request_id]} | {name}:{function}:{line} - {message}",
    level="INFO",             # 生产环境记录INFO及以上级别
    rotation="00:00",         # 每天午夜轮转
    retention=f"{LOG_SAVE_DAYS} days",      # 日志保留天数
    compression="zip",        # 旧日志压缩为.zip格式，节省空间
    enqueue=True,             # 启用异步写入，防止I/O阻塞
    backtrace=True,           # 记录完整的异常堆栈信息
    diagnose=False,
    filter=add_request_id
)

#单独的错误日志（便于快速定位问题）
logger.add(
    LOG_ERROR_DIR/"error_{time:YYYY-MM-DD}.log",
    format="{time:YYYY-MM-DD HH:mm:ss} | {level: <8} | pid={process.id} | request_id={extra[request_id]} | {name}:{function}:{line} - {message}",
    level="ERROR",            # 只记录ERROR及以上级别
    rotation="00:00",
    retention=f"{LOG_SAVE_DAYS} days",      # 日志保留天数
    enqueue=True,
    backtrace=True,
    diagnose=False,
    filter=add_request_id
)

# 导出日志器供全局使用
__all__=["logger"]

