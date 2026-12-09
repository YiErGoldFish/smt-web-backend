"""
存储路径常量
===========
集中管理静态资源与本地存储目录（第二批模块的数据落盘位置）。
- static/：Excel 模板、目标值配置表、markdown 内容（随项目分发）
- storage/：运行时生成的数据（知识库文件、点检 JSON、Agent 会话与记忆），不进版本分发

知识库存储根目录可通过 .env 的 KNOWLEDGE_STORAGE_DIR 自由配置：
- 相对路径：基于项目根目录解析（默认 storage/knowledge）
- 绝对路径：直接使用（如 D:/data/knowledge，适合挂大容量磁盘）

Agent 存储根目录同理由 .env 的 AGENT_STORAGE_DIR 控制（默认 storage/agent），
技能根目录由 AGENT_SKILLS_DIR 控制（默认 storage/skills，其下按 agent 类型分子目录）。
"""
from pathlib import Path

from app.core.config import settings

# 项目根目录（app/core/storage.py → 上两级）
PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent

# 静态资源目录
STATIC_DIR = PROJECT_ROOT / "static"
MARKDOWN_DIR = STATIC_DIR / "markdown"

# 目标值配置表（生产分析 targets 读写）
TARGET_FILES = {
    "zdh": STATIC_DIR / "TargetSetting_ZDH.xlsx",
    "sdx": STATIC_DIR / "TargetSetting_SDX.xlsx",
}

# 知识库本地存储：元数据在 SQL Server 表 Knowledge_Information，
# files 存成品文件（以表主键 ID 命名），temp 存上传分片；
# 根目录由 .env 的 KNOWLEDGE_STORAGE_DIR 控制（相对路径基于项目根，也支持绝对路径）
_knowledge_cfg = Path(settings.KNOWLEDGE_STORAGE_DIR)
KNOWLEDGE_DIR = _knowledge_cfg if _knowledge_cfg.is_absolute() else PROJECT_ROOT / _knowledge_cfg
KNOWLEDGE_FILES_DIR = KNOWLEDGE_DIR / "files"
KNOWLEDGE_TEMP_DIR = KNOWLEDGE_DIR / "temp"

# 日常点检 JSON 存储
INSPECTION_DATA_FILE = PROJECT_ROOT / "storage" / "inspection" / "data.json"

# 应用商店本地存储：元数据在 SQL Server 表 AppStore_Information，
# apps/{appId}/{versionId} 存安装包文件，temp 存上传分片（与 apps 同卷保证原子移动）；
# 根目录由 .env 的 APPSTORE_STORAGE_DIR 控制（相对路径基于项目根，也支持绝对路径）
_appstore_cfg = Path(settings.APPSTORE_STORAGE_DIR)
APPSTORE_DIR = _appstore_cfg if _appstore_cfg.is_absolute() else PROJECT_ROOT / _appstore_cfg
APPSTORE_APPS_DIR = APPSTORE_DIR / "apps"
APPSTORE_TEMP_DIR = APPSTORE_DIR / "temp"

# AI Agent 本地存储：会话历史与长期记忆均为 JSON，不依赖数据库
# sessions/{session_id}.json 存单会话完整消息流，memory/{user_id}.json 存跨会话记忆；
# workspaces/{session_id}/{turn_uuid}/ 是 run_python 工具的执行工作区（本轮结束即清理）；
# 根目录由 .env 的 AGENT_STORAGE_DIR 控制（相对路径基于项目根，也支持绝对路径）
_agent_cfg = Path(settings.AGENT_STORAGE_DIR)
AGENT_DIR = _agent_cfg if _agent_cfg.is_absolute() else PROJECT_ROOT / _agent_cfg
AGENT_SESSIONS_DIR = AGENT_DIR / "sessions"
AGENT_MEMORY_DIR = AGENT_DIR / "memory"
AGENT_ATTACHMENTS_DIR = AGENT_DIR / "attachments"
AGENT_WORKSPACES_DIR = AGENT_DIR / "workspaces"

# AI Agent 技能根目录（Anthropic Agent Skills 格式）：
# <AGENT_SKILLS_DIR>/<assistant_type>/<skill-name>/SKILL.md，每个 agent 独立子目录，
# 路径解析惯例同上（相对路径基于项目根，也支持绝对路径）
_skills_cfg = Path(settings.AGENT_SKILLS_DIR)
AGENT_SKILLS_ROOT = _skills_cfg if _skills_cfg.is_absolute() else PROJECT_ROOT / _skills_cfg


# 站内消息附件存储
MESSAGE_ATTACHMENTS_DIR = PROJECT_ROOT / "storage" / "messages" / "attachments"

# 批量下载后台打包产物（元数据在 SQL Server 表 File_PackJob）：
# {job_id}.zip 为成品，{job_id}.{token}.part 为打包中的临时文件，到期由 worker 清理
FILE_JOBS_DIR = PROJECT_ROOT / "storage" / "file_jobs"

def ensure_storage_dirs():
    """确保运行时存储目录存在（应用启动时调用一次）"""
    KNOWLEDGE_FILES_DIR.mkdir(parents=True, exist_ok=True)
    KNOWLEDGE_TEMP_DIR.mkdir(parents=True, exist_ok=True)
    INSPECTION_DATA_FILE.parent.mkdir(parents=True, exist_ok=True)
    APPSTORE_APPS_DIR.mkdir(parents=True, exist_ok=True)
    APPSTORE_TEMP_DIR.mkdir(parents=True, exist_ok=True)
    AGENT_SESSIONS_DIR.mkdir(parents=True, exist_ok=True)
    AGENT_MEMORY_DIR.mkdir(parents=True, exist_ok=True)
    AGENT_ATTACHMENTS_DIR.mkdir(parents=True, exist_ok=True)
    AGENT_WORKSPACES_DIR.mkdir(parents=True, exist_ok=True)
    MESSAGE_ATTACHMENTS_DIR.mkdir(parents=True, exist_ok=True)
    FILE_JOBS_DIR.mkdir(parents=True, exist_ok=True)
    # 预建两个 agent 的技能子目录，用户一看就知道往哪放技能
    AGENT_SKILLS_ROOT.mkdir(parents=True, exist_ok=True)
    (AGENT_SKILLS_ROOT / "office").mkdir(parents=True, exist_ok=True)
    (AGENT_SKILLS_ROOT / "coding").mkdir(parents=True, exist_ok=True)
