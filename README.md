# SMT_WEB — SMT 产线管理平台（后端）

基于 FastAPI 的产线业务平台后端：认证与模块权限、生产数据看板、开班点检、样品管理、ICT 维护、一键查询、玻璃存储、知识库、应用商店、消息中心，以及一套**完全离线运行**的 AI Agent 子系统（办公助手 / 编程助手）。

配套前端：[smt-web-frontend](https://github.com/YiErGoldFish/smt-web-frontend)

> 本仓库为脱敏版本：所有内网地址、账号、域名、库名均已替换为示例值，不含任何真实凭据。

---

## 功能概览

### 业务模块

| 模块 | 说明 |
|---|---|
| 生产数据 | 生产卡片、目标值维护、NG 率趋势与作业量图表 |
| 一键查询 | 按 LOTID / 文件类型 / 站点类型批量检索，附件在线预览与批量下载 |
| 样品管理 | 样品台账、到期提醒（每日摘要写入消息中心） |
| ICT 维护 | ICT 标准上传/更新、站点维护、邮件与站内通知 |
| 开班点检 | 每日 07:00 / 19:00 自动生成点检任务，支持图片证据、NG 提醒、证据图保留策略 |
| 玻璃存储 | 玻璃入库/审核/出库流程与通知 |
| 知识库 | 分片上传、文件元数据与实体分离存储、科室通知 |
| 应用商店 | 应用与版本管理、大文件上传（默认上限 2GB） |
| 消息中心 | 系统/业务通知、附件、未读计数 |
| 料架报错清理 | MySQL / Oracle 双数据源查询与清理（MES 对接） |

### 认证与权限

- **双 Token**：Access Token（JWT RS256，30 分钟）+ Refresh Token（7 天，HttpOnly Cookie 下发，每次刷新轮转）
- **模块档位权限**：`production / inquire / sample / ict / check / rack / glass / knowledge / appstore` 九个模块，各自独立的 0~N 档能力矩阵，前后端共用一套定义
- **灰度开关**：`PERMISSION_ENFORCE=shadow` 只告警不拦截，`on` 时不足档位直接 `403 / code=1007`
- **单设备登录**：新登录使旧设备下线（可配置）
- **请求治理**：限流中间件、request_id 链路日志、统一异常兜底、自研纯 ASGI CORS（异常响应也保证带 CORS 头）

### AI Agent 子系统（离线）

| 能力 | 说明 |
|---|---|
| 双助手 | 办公助手（Excel/PPT/Word 处理）、编程助手（代码生成/调试） |
| 统一路由 | `auto` 按关键词/附件类型选择助手；`rules` / `hybrid` / `llm` 三种路由模式 |
| 长期记忆 V2 | 对话原文写入 `history.jsonl`，后台 curator 定时整理进 `USER.md` / `MEMORY.md` |
| 上下文治理 | 超预算时压缩早期轮次为持久化摘要；空闲会话后台预压缩（autocompact） |
| Skills | 兼容 Anthropic Agent Skills 格式（`SKILL.md`），热加载 + function calling |
| 工具集 | 邮件（收件人域名白名单）、`ask_user` 弹窗提问、`run_python` 代码执行、文件产物回传 |
| 模型接入 | OpenAI 兼容接口，生产走内网 LM Studio 负载均衡中转，调试可切 DeepSeek |

---

## 技术栈

| 分层 | 技术 |
|---|---|
| Web 框架 | FastAPI 0.136 / Starlette / Uvicorn |
| 数据访问 | SQLAlchemy 2.0（异步）+ SQLModel + aioodbc（SQL Server） |
| 数据校验 | Pydantic v2 / pydantic-settings |
| 认证 | python-jose（RS256）、passlib、cryptography |
| 日志 | loguru（每日轮转 + zip 压缩，接管 uvicorn 日志） |
| 文档处理 | openpyxl / python-docx / python-pptx / pdfplumber / pypdf |
| OCR / 视觉 | rapidocr-onnxruntime / OpenCV / Pillow |
| 测试 | pytest / pytest-asyncio / pytest-cov |
| 运行环境 | Python 3.10+（本地验证 3.13）/ SQL Server 2014+ |

依赖已全量锁定版本，并保留离线安装包机制，可在无外网的内网环境部署。

## 架构

```
routers/      18 个路由模块，只做参数解析与鉴权编排
  ↓
services/     32 个业务服务：业务规则、事务、外部系统调用
  ↓
models/       ORM 模型（SQLModel + 原生 SQL 混合）
  ↓
SQL Server    业务主库（异步连接池）
        ↑
core/         配置、JWT、日志、限流、CORS、异常、存储
dependencies/ 会话、分页、权限依赖
workers       点检任务、样品到期、批量打包、Agent curator
```

请求链路：`CORS → 限流 → 请求日志(request_id) → 路由 → 权限依赖 → 服务层`，响应统一为：

```json
{ "code": 200, "message": "请求成功", "data": {} }
```

## 关键设计

1. **双 Token 与轮转**：Access Token 只放内存，Refresh Token 走 HttpOnly Cookie；刷新时旧 token 立即失效，前端 401 用单飞（single-flight）队列合并并发刷新。
2. **权限灰度上线**：新权限体系先用 `shadow` 模式全量观察日志，再逐人分配档位切到 `on`，避免一次性拦截生产用户。
3. **后台 worker 与启动补偿**：点检任务按北京时间固定时刻生成，服务重启后自动补生成；点检图、打包产物、样品提醒都有各自的保留/清理策略。
4. **大批量下载转后台**：有效文件数 > 200 或总体积 > 500MB 时转为后台打包任务，完成后经消息中心通知，产物链接 72 小时有效。
5. **Agent 上下文治理**：历史过长时压缩为持久化摘要而非直接丢弃；空闲会话提前压缩，避免用户次日回来首轮请求卡在压缩上。
6. **代码执行的安全边界（如实说明）**：`run_python` 以内网可信环境为前提，并非安全沙箱——防线只有超时强杀、最小化环境变量、输出截断与产物扩展名白名单。公开演示环境请设置 `AGENT_CODE_EXEC_ENABLED=false`。

## 快速开始

### 1. 准备

- Python 3.10+
- SQL Server 2014+（可访问的实例）
- 建表脚本见 `docs/sql/`（Navicat 导出的 DDL，按需在目标库执行）

### 2. 安装与配置

```bash
python -m venv .venv
.venv\Scripts\activate            # Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt

copy .env.example .env            # Linux/macOS: cp .env.example .env
# 编辑 .env：数据库连接为必填项
```

### 3. 生成 JWT 密钥对（不入库）

```bash
mkdir keys
openssl genrsa -out keys/private.pem 2048
openssl rsa -in keys/private.pem -pubout -out keys/public.pem
```

`keys/` 与 `.env` 已加入 `.gitignore`，请勿提交。

### 4. 启动

```bash
uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

- Swagger UI：`http://localhost:8000/docs`
- ReDoc：`http://localhost:8000/redoc`

前端联调：克隆 [smt-web-frontend](https://github.com/YiErGoldFish/smt-web-frontend)，`npm install && npm run dev`，开发代理会把 `/api` 转到 `127.0.0.1:8000`。

## 测试

```bash
pip install pytest pytest-asyncio pytest-cov
pytest                                   # 15 个测试模块
pytest --cov=app --cov-report=term-missing
```

本地实测行覆盖率约 59%（`htmlcov/`），覆盖认证、权限、点检 worker 生命周期、Agent 路由、消息通知等关键路径。

## 文档

| 文档 | 内容 |
|---|---|
| [docs/md/API接口文档.md](docs/md/API接口文档.md) | 全量接口说明与设计稿 |
| [docs/md/RESTful接口规范.md](docs/md/RESTful接口规范.md) | 接口规范与新旧映射 |
| [docs/md/FastAPI架构教学.md](docs/md/FastAPI架构教学.md) | 分层与最佳实践 |
| [docs/agent_system_detailed_design.md](docs/agent_system_detailed_design.md) | Agent 系统详细设计 |
| [docs/agent_architecture.md](docs/agent_architecture.md) | Agent 总体架构与配置 |
| [docs/md/stream_download_guide.md](docs/md/stream_download_guide.md) | 流式下载与打包任务 |

## 目录结构

```
SMT_WEB/
├── app/
│   ├── main.py               # 入口：中间件、路由注册
│   ├── core/                 # 配置、JWT、日志、限流、CORS、异常、存储
│   ├── dependencies/         # 会话、分页、权限依赖
│   ├── models/               # 数据模型
│   ├── routers/              # 18 个路由模块
│   ├── schemas/              # 请求/响应 Schema
│   └── services/             # 32 个业务服务（含 Agent 子系统）
├── tests/                    # pytest 测试
├── docs/                     # 设计文档、接口文档、DDL
├── scripts/                  # 运维脚本
├── static/                   # 静态资源
├── .env.example              # 配置模板（全部为示例值）
├── requirements.txt
└── pytest.ini
```

## 安全说明

- 本仓库不含真实凭据；`.env.example` 与代码默认值中的地址、账号均为 `example.com` 占位。
- 生产部署前请：`PERMISSION_ENFORCE=on`、`CORS_ORIGINS` 配置具体域名白名单、关闭 `LLM_MOCK`、生成独立密钥对。
- 如曾使用过旧密钥或旧数据库口令，请一并轮换。
- 仓库未附开源许可证；默认仅用于学习与交流。
