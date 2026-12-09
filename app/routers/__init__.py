"""
路由模块
========
集中导出所有 RESTful 资源路由（统一 /api/v1 前缀）
"""
from app.routers.auth_api import auth_api  # noqa: F401
from app.routers.user_api import user_api  # noqa: F401
from app.routers.inquire_api import inquire_api  # noqa: F401
from app.routers.file_api import file_api  # noqa: F401
from app.routers.sample_api import sample_api  # noqa: F401
from app.routers.glass_api import glass_api  # noqa: F401
from app.routers.production_api import production_api  # noqa: F401
from app.routers.ict_api import ict_api  # noqa: F401
from app.routers.knowledge_api import knowledge_api  # noqa: F401
from app.routers.appstore_api import appstore_api  # noqa: F401
from app.routers.inspection_api import (  # noqa: F401
    inspections_api,
    inspection_records_api,
    inspection_items_api,
    inspection_steps_api,
)
from app.routers.feedback_api import feedback_api  # noqa: F401
from app.routers.ai_api import ai_api  # noqa: F401
from app.routers.mes_api import rack_error_clean_api  # noqa: F401
from app.routers.message_api import message_api
from app.routers.agent_api import agent_api
from app.routers.check_api import check_api  # noqa: F401