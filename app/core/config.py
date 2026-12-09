"""
配置管理模块
============
本模块负责管理项目的所有配置信息，包括：
- 运行环境配置（开发/生产）
- 数据库连接配置
- JWT认证配置
- 日志配置

使用pydantic_settings实现配置的自动加载和验证，
配置项从.env文件读取，确保敏感信息不硬编码在代码中。

使用示例：
    from app.core.config import settings
    
    # 获取数据库主机地址
    db_host = settings.DB_HOST
    
    # 获取JWT过期时间
    expire_minutes = settings.JWT_ACCESS_TOKEN_EXPIRE_MINUTES
"""

from pydantic_settings import BaseSettings
from functools import lru_cache
from pathlib import Path
from dotenv import load_dotenv

# 加载.env文件到环境变量
# 配置文件路径：项目根目录下的.env文件
ENV_FILE_PATH = Path(__file__).resolve().parent.parent.parent / ".env"
load_dotenv(ENV_FILE_PATH)

class Settings(BaseSettings):
    """
    应用配置类
    
    使用pydantic_settings的BaseSettings作为基类，
    自动从环境变量中读取配置值并进行类型验证。
    
    配置项说明：
    ----------
    运行环境：
        ENV: str - 运行环境标识，可选值：dev（开发）/ prod（生产）
        
    数据库配置：
        DB_HOST: str - 数据库服务器主机地址
        DB_PORT: int - 数据库服务器端口号
        DB_USER: str - 数据库用户名
        DB_PASSWORD: str - 数据库密码（敏感信息，建议从环境变量读取）
        DB_NAME: str - 数据库名称
        DB_CHARSET: str - 数据库字符集，默认utf8
        DB_SCHEMA: str - 数据库架构名称
        DB_POOL_MAX_OPEN: int - 连接池最大连接数
        DB_POOL_MAX_IDLE: int - 连接池最大空闲连接数
        
    JWT认证配置：
        JWT_ALGORITHM: str - JWT签名算法，默认RS256（使用 keys/ 目录下的RSA密钥对）
        JWT_ACCESS_TOKEN_EXPIRE_MINUTES: int - 访问令牌过期时间（分钟），默认30分钟
        JWT_REFRESH_TOKEN_EXPIRE_DAYS: int - 刷新令牌过期时间（天），默认7天
        
    登录策略：
        SINGLE_DEVICE_LOGIN: bool - 单设备登录限制
            True: 新登录会使旧设备下线（推荐用于安全性要求高的场景）
            False: 允许多设备同时登录
            
    日志配置：
        LOG_LEVEL: str - 控制台日志级别，可选值：DEBUG/INFO/WARNING/ERROR/CRITICAL
        LOG_INFO_FILE_PATH: str - 普通日志文件存储路径
        LOG_ERROR_FILE_PATH: str - 错误日志文件存储路径
        LOG_SAVE_DAYS: int - 日志文件保留天数，默认30天

    知识库存储配置：
        KNOWLEDGE_STORAGE_DIR: str - 知识库文件实体存储根目录，默认 storage/knowledge
            相对路径基于项目根目录解析，也可配置绝对路径（如 D:/data/knowledge）；
            其下自动派生 files/（成品，以表主键 ID 命名）与 temp/（分片暂存）

    AI Agent 配置：
        LLM_BASE_URL: str - LM Studio 负载均衡中转站地址（OpenAI 兼容）
        LLM_API_KEY: str - 中转站 API Key，未配置鉴权时留空
        LLM_MOCK: bool - True 时不请求中转站，用本地假流式输出联调
        LLM_TIMEOUT: float - 读超时秒数，需覆盖中转站最长 300 秒排队
        AGENT_STORAGE_DIR: str - Agent 会话与记忆 JSON 根目录，默认 storage/agent
            其下自动派生 sessions/（会话历史）与 memory/（按用户 ID 的长期记忆）
        AGENT_HISTORY_TURNS: int - 送入模型的最大历史消息条数
        AGENT_CONTEXT_MAX_TOKENS: int - 模型上下文窗口（token），与推理端设置保持一致
        AGENT_CONTEXT_OUTPUT_RESERVE_TOKENS: int - 预留给模型输出的 token
        AGENT_COMPRESSION_KEEP_RECENT: int - 压缩历史时原样保留的最近消息条数
        AGENT_MEMORY_ENABLED: bool - 是否启用长期记忆的抽取与注入
        AGENT_MEMORY_MAX_ITEMS: int - 单用户长期记忆条目上限

    Agent 统一入口路由：
        AGENT_ROUTING_ENABLED: bool - 是否允许 assistant_type="auto" 走路由；
            False 时 auto 回落 AGENT_ROUTING_DEFAULT_AGENT，显式指定行为不变
        AGENT_ROUTING_DEFAULT_AGENT: str - 路由无信号时的兜底 Agent id
        AGENT_ROUTING_MODE: str - rules=仅规则；hybrid=规则优先+LLM 兜底；
            llm=首轮 auto 直接询问 LLM（mock 模式下始终走规则）
        AGENT_ROUTING_MIN_CONFIDENCE: float - LLM 路由最低置信度，低于则用默认 Agent
        AGENT_ROUTING_LLM_TIMEOUT_SECONDS: float - 路由请求超时，独立于对话超时
        AGENT_ROUTING_LLM_MAX_TOKENS: int - 路由请求输出上限
        AGENT_STICKY_SESSION: bool - 已有会话是否粘滞当前 Agent（仅强信号才切换）

    Agent 技能配置：
        AGENT_SKILLS_ENABLED: bool - 是否启用技能（function calling 按需读取，默认开启）
        AGENT_SKILLS_DIR: str - 技能根目录，其下 <skills_dir>/<skill-name>/SKILL.md
        AGENT_SKILL_MAX_TOOL_ROUNDS: int - 单轮对话允许模型返回 tool_calls 的轮数上限
        AGENT_SKILL_FILE_MAX_CHARS: int - read_skill 单次返回正文的字符上限
        AGENT_SKILL_DESC_MAX_CHARS: int - 技能清单中单条描述的截断长度

    Agent 邮件工具配置：
        AGENT_MAIL_ENABLED: bool - 是否给办公 Agent 提供 send_mail 工具（经公司邮件接口真实发送）
        AGENT_MAIL_ALLOWED_DOMAIN: str - send_mail 收件人邮箱域名白名单，防止向公司外发信

    Agent 用户提问（ask_user）：
        AGENT_ASK_USER_ENABLED: bool - 是否提供 ask_user 工具（弹卡片提问并暂停本轮）
        AGENT_ASK_USER_TIMEOUT_SECONDS: int - 等待用户回答的超时秒数，超时后模型自行继续

    使用示例：
        settings = Settings()
        db_url = f"mysql://{settings.DB_USER}:{settings.DB_PASSWORD}@{settings.DB_HOST}:{settings.DB_PORT}/{settings.DB_NAME}"
    """
    # 运行环境
    ENV: str = "dev"                # 运行环境: dev/prod

    # 数据库配置
    DB_HOST: str
    DB_PORT: int
    DB_USER: str
    DB_PASSWORD: str
    DB_NAME: str
    DB_CHARSET: str = "utf8"    # 数据库字符集
    DB_SCHEMA: str           # 数据库架构
    DB_POOL_MAX_OPEN: int    # 数据库连接池最大
    DB_POOL_MAX_IDLE: int    # 数据库连接池最大空闲连接数

    # JWT签名（RS256 使用 keys/ 目录下的 RSA 密钥对签名，无需对称密钥）
    JWT_ALGORITHM: str = "RS256"
    JWT_ACCESS_TOKEN_EXPIRE_MINUTES: int = 30
    JWT_REFRESH_TOKEN_EXPIRE_DAYS: int = 7

    # CORS 允许的源（逗号分隔）；生产环境必须配置为具体域名白名单，
    # 通配符 "*" 与携带凭据（Cookie）互斥，见 main.py 中的处理
    CORS_ORIGINS: str = "*"

    # 登录策略
    SINGLE_DEVICE_LOGIN: bool = True  # 单设备登录限制（True=新登录会使旧设备下线）

    # 模块权限开关（见 app/core/permissions.py）
    # shadow = 只算档位并记警告，不拦请求（上线过渡期默认值）
    # on     = 档位不足直接 403，前端也按档位隐藏入口
    PERMISSION_ENFORCE: str = "shadow"

    @property
    def permission_enforced(self) -> bool:
        return (self.PERMISSION_ENFORCE or "").strip().lower() == "on"

    # 日志配置
    LOG_LEVEL: str = "debug"  #控制台日志级别
    LOG_INFO_FILE_PATH: str   #日常生产日志地址
    LOG_ERROR_FILE_PATH: str  #错误生产日志地址
    LOG_SAVE_DAYS:int = 30    #日志保留时间

    # 知识库文件实体存储根目录（元数据在 SQL Server 表 Knowledge_Information）
    # 相对路径基于项目根目录解析，也可配绝对路径（如 D:/data/knowledge）
    KNOWLEDGE_STORAGE_DIR: str = "storage/knowledge"

    # 应用商店文件实体存储根目录（元数据在 SQL Server 表 AppStore_Information）
    # 相对路径基于项目根目录解析，也可配绝对路径（如 D:/data/appstore）；
    # 其下自动派生 apps/{appId}/{versionId} 目录结构
    APPSTORE_STORAGE_DIR: str = "storage/appstore"

    # 邮件发送 API 地址（公司统一邮件接口，见 docs 附件 webapi.xlsx）
    # URL 中的 {encoded_args} 会被替换为 URL 编码后的 JSON 参数
    MAIL_API_URL: str = "http://mail-api.example.com:16041/WebApi/MesCommand?msgFormat=JSON&message={encoded_args}"

    # 一键查询筛选项配置（逗号分隔的字符串，运行时解析为列表）
    INQUIRY_FILE_TYPES: str = "RPT,LOG,PDF,XLS,CSV"      # 文件类型列表
    INQUIRY_SITE_TYPES: str = "AOI,SPI,ICT,SMT,DIP,FCT"  # 站点类型列表

    # 一键查询批量 ID 能力
    # SQL Server 单语句绑定参数上限 2100 个，LOTID 超过该值须分批 IN 查询；
    # 默认 1000，给日期/站点/类型等其余参数留足余量
    INQUIRY_ID_CHUNK_SIZE: int = 1000
    INQUIRY_MAX_IDS: int = 20000          # 单次查询/解析的 ID 上限（跨批合并会全量载入内存）
    INQUIRY_ID_FILE_MAX_MB: int = 5       # ID 文本文件大小上限（MB）

    # ICT 维护筛选项配置（逗号分隔的字符串，运行时解析为列表）
    ICT_STATIONS: str = ""    # 站点列表

    # ICT 数据变动邮件通知收件人（逗号分隔的邮箱列表，默认发送给全课人员）
    ICT_NOTIFY_RECIPIENTS: str = ""

    # 反馈邮件收件人（逗号分隔的邮箱列表，前端"关于"页面的需求反馈/Bug报告）
    FEEDBACK_RECIPIENTS: str = ""

    # MES API 数据库配置（料架报错服务）
    MES_MYSQL_HOST: str = "mes-mysql.example.com"
    MES_MYSQL_PORT: int = 3306
    MES_MYSQL_USER: str = "root"
    MES_MYSQL_PASSWORD: str = ""
    MES_MYSQL_DATABASE: str = "is_rack_demo"

    MES_ORACLE_HOST: str = "mes-oracle.example.com"
    MES_ORACLE_PORT: int = 1521
    MES_ORACLE_USER: str = "mes_readonly"
    MES_ORACLE_PASSWORD: str = "CHANGE_ME"
    MES_ORACLE_SERVICE_NAME: str = "mesdb"

    # Pangu API URL（料架控制接口）
    PANGU_API_URL: str = "http://pangu-api.example.com:85/api/panguCall"

    # ---------- AI Agent（OpenAI 兼容上游，按 LLM_PROVIDER 切换）----------
    # relay  = LM Studio 负载均衡中转站（内网）：X-API-Key 鉴权、_enable_queue 排队、/health 探测
    # deepseek = DeepSeek 开放平台（公网，供中转站不可达时调试）：Bearer 鉴权
    LLM_PROVIDER: str = "relay"
    # 中转站配置（LLM_PROVIDER=relay 时生效）
    LLM_BASE_URL: str = "http://llm-relay.example.com:8000"
    LLM_API_KEY: str = ""           # 中转站未配置 API Key 时留空
    LLM_MODEL: str = "local-model"
    LLM_MOCK: bool = True           # True=用本地假流式输出联调，不请求上游
    LLM_TIMEOUT: float = 300.0
    LLM_TEMPERATURE: float = 0.3
    LLM_MAX_TOKENS: int = 8192

    # DeepSeek 开放平台配置（LLM_PROVIDER=deepseek 时生效）
    DEEPSEEK_BASE_URL: str = "https://api.deepseek.com"
    DEEPSEEK_API_KEY: str = ""
    DEEPSEEK_MODEL: str = "deepseek-chat"

    # Agent 会话与记忆（JSON 落盘，根目录支持相对/绝对路径）
    AGENT_STORAGE_DIR: str = "storage/agent"
    AGENT_HISTORY_TURNS: int = 40        # 送入模型的最大历史消息条数（40 条≈20 轮）
    AGENT_MEMORY_ENABLED: bool = True    # 关闭后不做长期记忆抽取与注入
    AGENT_MEMORY_MAX_ITEMS: int = 50     # 单用户长期记忆条目上限，超出淘汰最旧

    # Agent 统一入口路由（对齐 docs/agent_profile_routing_design.md 第 5 节）：
    # 前端 assistant_type 传 "auto" 时按关键词/附件类型规则选择 Agent；
    # 显式传 office/coding 仍直接采用，旧前端行为不变
    AGENT_ROUTING_ENABLED: bool = False            # 关闭时 auto 回落默认 Agent
    AGENT_ROUTING_DEFAULT_AGENT: str = "office"    # 无路由信号时的兜底 Agent
    AGENT_ROUTING_MODE: str = "rules"              # rules / hybrid / llm
    AGENT_ROUTING_MIN_CONFIDENCE: float = 0.6      # LLM 路由置信度下限
    AGENT_ROUTING_LLM_TIMEOUT_SECONDS: float = 8.0 # 路由请求超时（对话超时仍为 LLM_TIMEOUT）
    AGENT_ROUTING_LLM_MAX_TOKENS: int = 64         # 路由请求输出上限
    AGENT_STICKY_SESSION: bool = True              # 已有会话粘滞，仅强信号切换

    # Agent 上下文压缩（超出预算时把较早轮次交给模型压成持久化摘要，而非直接丢弃）
    AGENT_CONTEXT_MAX_TOKENS: int = 65536            # 模型上下文窗口，需与推理端设置一致（qwen3.6-35B IQ2 跑 64K）
    AGENT_CONTEXT_OUTPUT_RESERVE_TOKENS: int = 12288 # 预留给模型输出的 token（max_tokens + 思考余量）
    AGENT_COMPRESSION_KEEP_RECENT: int = 10          # 压缩时永远原样保留的最近消息条数
    AGENT_COMPRESSION_SOURCE_MAX_CHARS: int = 20000  # 送入压缩提示词的历史原文上限
    AGENT_COMPRESSION_SUMMARY_MAX_TOKENS: int = 800  # 压缩摘要生成的 max_tokens

    # 输出被 max_tokens 截断（finish_reason=length）时的自动续写重试次数：
    # 把已流出的部分答案拼回消息让模型接着写，0=关闭（保持旧行为）
    AGENT_TRUNCATION_MAX_RETRIES: int = 2

    # Agent 聊天附件（图片走视觉模型，文本/Excel 抽取文本注入）
    AGENT_ATTACHMENT_MAX_SIZE_MB: int = 10       # 单附件大小上限
    AGENT_ATTACHMENT_MAX_COUNT: int = 4          # 单条消息附件数上限
    AGENT_ATTACHMENT_TEXT_MAX_CHARS: int = 4000  # 文本/Excel 附件抽取进消息的字符上限

    # 开班点检（/api/v1/check）后台策略配置（管理员可调，改动后重启生效）
    CHECK_IMAGE_RETENTION_DAYS: int = 7          # 未被任何草稿/任务/记录引用的图片保留天数，到期由 worker 清理
    CHECK_IMAGE_CLEANUP_INTERVAL_HOURS: int = 24 # 图片清理轮询周期（小时），默认一天一次

    # 上传大小限制（管理员可调整）
    APPSTORE_MAX_UPLOAD_MB: int = 2048           # AppStore 应用上传大小上限（默认 2GB）
    KNOWLEDGE_MAX_UPLOAD_MB: int = 2048          # 知识库文件上传大小上限（默认 2GB）
    MESSAGE_ATTACHMENT_MAX_MB: int = 10          # 消息中心/反馈附件大小上限（默认 10MB）

    # 批量下载后台打包（一键查询阶段二）：超阈值转异步任务，完成后消息中心通知
    BATCH_ASYNC_FILE_COUNT: int = 200   # 有效文件数超过该值转后台打包
    BATCH_ASYNC_TOTAL_MB: int = 500     # 源文件总大小超过该值（MB）转后台打包
    PACK_JOB_TTL_HOURS: int = 72        # 打包产物保留时长（小时），到期由 worker 清理
    PACK_JOB_MAX_ACTIVE: int = 3        # 单用户同时排队/打包中的任务上限

    # Agent 技能（Anthropic Agent Skills 格式，目录热加载 + function calling 按需读取）
    # 开启前先确认模型支持 function calling（见 docs/ 验证脚本探测说明）；
    # 关闭时行为与纯聊天完全一致，不传 tools、不注入技能清单
    AGENT_SKILLS_ENABLED: bool = True
    AGENT_SKILLS_DIR: str = "storage/skills"  # 技能根目录，其下 <skills_dir>/<skill-name>/SKILL.md
    AGENT_SKILL_MAX_TOOL_ROUNDS: int = 3      # 单轮对话中允许「模型返回 tool_calls」的轮数上限
    AGENT_SKILL_FILE_MAX_CHARS: int = 20000   # read_skill 单次返回正文的字符上限
    AGENT_SKILL_DESC_MAX_CHARS: int = 200     # 技能清单中单条描述的截断长度

    # Agent 代码执行工具（run_python）：模型按技能指引写代码，子进程在工作区内运行。
    # 注意这是内网可信环境下的设计而非安全沙箱——代码以服务进程权限运行，
    # 防线仅有超时杀进程、最小化环境变量、输出截断与产物扩展名白名单
    AGENT_CODE_EXEC_ENABLED: bool = True            # 关闭后 run_python 不进工具清单
    AGENT_CODE_EXEC_TIMEOUT_SECONDS: int = 120      # 单次代码执行超时，超时强杀子进程
    AGENT_CODE_EXEC_OUTPUT_MAX_CHARS: int = 4000    # stdout/stderr 回传模型的字符上限
    AGENT_CODE_EXEC_MAX_CONCURRENCY: int = 2        # 全局并发执行的子进程数上限

    # Agent 邮件工具（send_mail）：办公 Agent 经公司邮件接口真实发信，
    # 收件人限公司邮箱域名（大小写不敏感），防止对话中被诱导向外部地址发信
    AGENT_MAIL_ENABLED: bool = True
    AGENT_MAIL_ALLOWED_DOMAIN: str = "example.com"

    # Agent 用户提问（ask_user）：工具循环中途弹结构化问题卡片，暂停本轮等待用户选择；
    # 用户回答经 POST /api/v1/ai/chat/answers 唤醒，超时后模型基于合理假设继续。
    # 待答问题保存在进程内存，部署需保持单进程/单 worker
    AGENT_ASK_USER_ENABLED: bool = True
    AGENT_ASK_USER_TIMEOUT_SECONDS: int = 180

    # Agent 任务通知：一轮对话实际调用了工具（任务型请求）或产出了文件时，
    # 以系统身份向消息中心写一条提醒，附带产物附件与会话深链；
    # 普通闲聊不写，避免把每条回复都变成站内消息
    AGENT_NOTIFY_ENABLED: bool = True
    AGENT_NOTIFY_MAX_ATTACHMENTS: int = 5   # 单条通知最多携带的产物附件数

    # 业务提醒（写入消息中心）：开班点检待办/NG、样品到期、玻璃审核、
    # 知识库删除/上传全科、应用商店发版、ICT 标准更新、账号安全；
    # 关闭后对应模块只跳过提醒，不影响业务
    CHECK_NOTIFY_ENABLED: bool = True
    SAMPLE_EXPIRY_NOTIFY_ENABLED: bool = True
    SAMPLE_EXPIRY_NOTIFY_HOUR: int = 8      # 每日样品到期摘要的北京时间小时
    GLASS_NOTIFY_ENABLED: bool = True
    KNOWLEDGE_NOTIFY_ENABLED: bool = True
    APPSTORE_NOTIFY_ENABLED: bool = True
    ICT_NOTIFY_ENABLED: bool = True
    SECURITY_NOTIFY_ENABLED: bool = True

    # 工具结果回传上限：tool 消息文本超过该字符数时截断并附提示，
    # 防止单次工具输出（如大文件正文）撑爆下一轮请求的上下文预算
    AGENT_TOOL_RESULT_MAX_CHARS: int = 8000

    # 记忆 V2（两阶段记忆）：对话原文先追加进 history.jsonl，后台 curator 定时
    # 把新条目整理进 USER.md（用户偏好）/ MEMORY.md（项目事实）两个 Markdown 文件；
    # 关闭后回退旧的「每轮 LLM 抽取条目 + memory/{user_id}.json」行为
    AGENT_MEMORY_V2: bool = True
    AGENT_MEMORY_CURATE_INTERVAL_MINUTES: int = 120   # curator 整理周期（分钟）

    # 后台 autocompact：空闲会话的完整历史超过上下文预算时，提前复用压缩逻辑
    # 生成持久化摘要，避免用户隔天回来时首轮请求才触发压缩、拖慢响应
    AGENT_AUTOCOMPACT_ENABLED: bool = True
    AGENT_AUTOCOMPACT_IDLE_MINUTES: int = 15          # 会话空闲超过该分钟数才允许后台压缩
    AGENT_AUTOCOMPACT_SCAN_SECONDS: int = 600         # 后台扫描周期（秒）

    # 网盘共享自动认证（Windows SMB）
    # 后端以 UNC 路径直接访问共享（/api/v1/files），运行账号无权限时文件接口会抛
    # WinError 5 Access is denied；开启后启动阶段自动用以下账号写入
    # Windows 凭据管理器（cmdkey），之后本进程的共享访问自动携带凭据
    NET_SHARE_ENABLED: bool = False   # 总开关，默认关闭（开发机不需要）
    NET_SHARE_HOST: str = ""          # 共享服务器地址，如 fileserver
    NET_SHARE_SHARE: str = ""         # 共享名（含 $ 隐藏符号），如 smtfs$；留空则只写凭据不做探测
    NET_SHARE_DOMAIN: str = ""        # 账号所属域/机器名，可留空
    NET_SHARE_USER: str = ""          # 共享认证账号，建议只读最小权限的专用账号
    NET_SHARE_PASSWORD: str = ""      # 共享认证密码（敏感）；轮换后改此处重启即可


# 定义一个获取设置对象的函数，使用lru_cache装饰器进行缓存
# 返回类型为Settings
@lru_cache()  # 使用缓存装饰器，避免重复创建Settings实例
def get_settings() -> Settings:  # 定义get_settings函数，返回Settings类型的对象
    """
    获取配置实例（单例模式）
    
    使用lru_cache装饰器实现单例模式，
    确保整个应用生命周期内只创建一个Settings实例，
    提高性能并避免重复读取环境变量。
    
    返回：
        Settings: 配置实例对象
        
    使用示例：
        settings = get_settings()
        print(settings.DB_HOST)
        
    注意：
        由于使用了lru_cache，该函数返回的实例会被缓存，
        如果需要重新加载配置，需要清除缓存：
        get_settings.cache_clear()
    """
    return Settings()  # 返回Settings类的实例

# 调用get_settings函数并将结果赋值给settings变量
# 这是全局配置实例，可在整个应用中使用
settings = get_settings()
