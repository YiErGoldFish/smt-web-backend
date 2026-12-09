# AI Agent 架构文档（现状）

> 描述 2026-09-03 时点的落地实现。早期选型与设计取舍见 `docs/agent_system_detailed_design.md`（设计稿，与实现有出入，以本文档为准）。

## 一、总览

为 SMT 平台提供两个 AI Agent（`office` 办公 / `coding` 编程），共用同一套端点与编排，人格由 `assistant_type` 区分。自研轻量引擎（无 LangChain 等框架），核心能力：

- **流式对话**：SSE 增量推送，token 预算内的历史裁剪与滚动压缩
- **长期记忆**：每轮对话后台抽取，跨会话注入 system prompt
- **技能系统**：Anthropic Agent Skills 格式的技能包，渐进式披露（清单进 prompt，正文经 `read_skill` 工具按需读取）
- **代码执行**：`run_python` 工具在一次性工作区里真实执行 Python，产物文件自动作为聊天附件返还用户
- **多模态附件**：图片（base64 进视觉模型）、文本/Excel/PDF/Word/PPT（抽文本注入消息）
- **双轨上游**：内网中转站（relay）/ DeepSeek 开放平台按 `LLM_PROVIDER`切换，另有离线 mock 模式

```
前端 (Vue3)                        后端 (FastAPI, app/)
    │  POST /api/v1/ai/chat/stream     ┌─────────────────────────────┐
    │─────────────────────────────────▶│ ai_api.py 路由层             │
    │◀──── SSE: session/delta/tool/    │  resolve_session（404 前置） │
    │      done/error/[DONE]           └──────────┬──────────────────┘
    │                                             │
    │  POST /attachments / GET /attachments/{id}/raw         ▼
    │  GET/POST/DELETE /sessions…                 ┌─────────────────────┐
    │  GET/DELETE /memory                         │ agent_service.py    │
    │  GET /ai/status                             │ 编排 + 压缩 + 工具循环│
    └─────────────────────────────────────────────└──┬───┬───┬───┬─────┘
                                                     │   │   │   │
              ┌──────────────────┬───────────────────┘   │   └───────────────┐
              ▼                  ▼                       ▼                   ▼
      agent_memory.py      skill_service.py       code_exec_service.py  attachment_service.py
      会话/长期记忆 JSON    技能扫描+read_skill     run_python 子进程      附件存储/解析/产物落盘
              │                  │                       │                   │
              └──────────────────┴───────────┬───────────┴───────────────────┘
                                             ▼
                                     llm.py（唯一上游出口）
                                     relay / deepseek / mock
```

## 二、模块职责

| 模块 | 行数约 | 职责 |
|---|---|---|
| `app/routers/ai_api.py` | 232 | `/api/v1/ai` 全部端点；dict 事件 → SSE 文本流；流前错误走 HTTP、流中错误转 error 事件 |
| `app/services/agent_service.py` | 625 | 编排一轮对话：会话定位 → 上下文组装/压缩 → 工具调用循环 → 产物收集 → 记忆后台抽取 |
| `app/services/agent_memory.py` | 371 | 会话 JSON 与长期记忆 JSON 的落盘层（原子写、按文件加锁、ID 白名单防穿越） |
| `app/services/skill_service.py` | 280 | 扫描 `storage/skills/<type>/<skill>/SKILL.md`，指纹缓存免重启热更新；`read_skill` 工具执行 |
| `app/services/code_exec_service.py` | 270 | `run_python`：工作区准备/快照/产物收集/清理，子进程执行与安全限制 |
| `app/services/mail_tool_service.py` | 140 | `send_mail`（仅 office）：收件人域名白名单校验，经公司邮件接口真实发信 |
| `app/services/attachment_service.py` | 396 | 附件上传校验、sidecar 元数据、多模态构建、六类文件抽文本、产物登记 |
| `app/core/llm.py` | 412 | 唯一上游出口：双 provider payload 差异、SSE 解析、tool_calls 分片累积、mock 流 |
| `app/core/prompts.py` | 124 | 两个 agent 的人格 prompt + 记忆注入/技能清单/压缩/抽取四套模板 |
| `app/schemas/ai.py` | 110 | 请求/响应 Pydantic 模型（SSE 事件不在此定义，契约见 ai_api.py 顶部注释） |
| `app/core/storage.py` | — | `AGENT_*` 存储目录定义与启动时创建 |

依赖方向：`agent_service → {agent_memory, skill_service, code_exec_service, attachment_service, llm}`；`skill_service → code_exec_service`（引用 `RUN_PYTHON_TOOL` 定义）；`code_exec_service → attachment_service`（产物黑名单复用 `_ARTIFACT_DENIED_EXTS`）。

## 三、API 一览（prefix `/api/v1/ai`）

| 端点 | 说明 |
|---|---|
| `POST /chat/stream` | 唯一聊天端点，SSE 流式。`session_id` 为空自动建会话 |
| `POST /chat/answers` | 回答 `ask_user` 提问，唤醒原 SSE 流继续生成；超时/已回答返回 404 |
| `POST /attachments` | 上传附件，返回元数据供 `chat/stream` 的 `attachment_ids` 引用 |
| `GET /attachments/{id}/raw` | 附件本体（预览/下载）；`<img>` 场景兼容 `?token=` query 鉴权 |
| `POST/GET /sessions`、`GET/DELETE /sessions/{id}` | 会话 CRUD（列表分页、详情含消息流） |
| `GET/DELETE /memory` | 长期记忆读取 / 清空 |
| `GET /status` | 上游连通性探测（provider/mock/reachable），联调入口 |

### SSE 事件契约（无 event 名，靠 JSON `type` 分流）

```
data: {"type":"session","session_id":"...","assistant_type":"office","title":"..."}
data: {"type":"delta","content":"你"}          # 空串 = 推理模型思考期心跳
data: {"type":"tool","name":"run_python","status":"running"}
data: {"type":"notice","event":"truncated_resume","attempt":1}
data: {"type":"question","question_id":"q-...","session_id":"...","content":"请选择导出格式",
       "options":["PDF","Word"],"multi_select":false,"allow_free_text":true,"timeout_seconds":180}
data: {"type":"heartbeat"}                     # 等待回答期间约 15s 一次保活，前端忽略
data: {"type":"done","session_id":"...","message_id":"m-...","content":"<全文>",
       "attachments":[...],"context_usage":{"used_tokens":5200,"max_tokens":32768,"percent":15.9},
       "node_id":"...","queue_wait_ms":0,"notified":true}
data: {"type":"error","code":502,"message":"..."}
data: [DONE]
```

`notice` 是非致命状态提醒：`truncated_resume`=输出被 max_tokens 截断、正在自动续写（delta 随后继续追加，前端无需重置已收内容）；`truncated_final`=续写后仍可能不完整。`done.context_usage` 是本轮结束后的上下文占用，同时持久化在会话 JSON `context_usage`，随 `GET /sessions/{id}` 返回，供前端进度条在切换会话/刷新后恢复。`done.notified=true` 表示后端已调度站内任务通知（消息中心异步落库），前端据此稍后刷新未读数。

`question` 是 `ask_user` 工具发起的前端交互：本轮 SSE 保持打开并暂停在工具调用处，前端渲染选项卡片，用户提交后经 `POST /chat/answers` 唤醒同一进程内的 Future，回答作为 tool 结果回填并沿原流继续；等待期间每 15 秒一条 `heartbeat` 防止反向代理掐断静默连接。超时（`AGENT_ASK_USER_TIMEOUT_SECONDS`）后后端不再等待，模型基于合理假设继续，前端把卡片置为失效。待答问题存进程内存，部署需保持单进程/单 worker。

错误处理分工：**流开始前**（未登录/参数非法/会话不存在）由路由层在返回 `StreamingResponse` 之前抛标准异常 → 全局处理器返回信封 JSON + HTTP 状态码；**流开始后**（上游不可用等）无法再改状态码，一律转 `error` 事件 + `[DONE]` 收尾。未知 `type` 前端容错跳过，新增事件对旧前端无破坏。

## 四、一轮对话的执行流程（`agent_service.stream_turn`）

1. **会话定位**（`resolve_session`，流前完成）：有 `session_id` 则校验归属（他人会话与不存在同样 404），无则用首条消息前 20 字建新会话。
2. **用户消息落盘**：附件 ID 经 `resolve_owned` 校验过滤后随消息入会话 JSON。落盘的 `assistant_type` 为准，防前端传错人格串味。
3. **工具清单决策**：`AGENT_SKILLS_ENABLED` 且该 agent 装载了技能 → `read_skill`（+ `run_python`，若 `AGENT_CODE_EXEC_ENABLED`）；`AGENT_MAIL_ENABLED` 时 office agent 额外获得 `send_mail`（独立于技能开关）；`AGENT_ASK_USER_ENABLED` 时所有 Agent 获得 `ask_user`（需要会话与用户上下文）；无任何 tools 时循环退化为单轮。
4. **工作区准备**（启用代码执行时）：`storage/agent/workspaces/{session_id}/{turn_uuid}`，非图片附件按清洗后的原文件名复制进去，取文件快照（size, mtime_ns）用于后续区分输入与产物。
5. **上下文组装**（`_compose_messages`）：
   - system prompt = 人格 prompt + 长期记忆块 + 技能清单（渐进式披露）
   - 历史取最近 `AGENT_HISTORY_TURNS` 条；**附件只对最近一条 user 消息展开**（图片 → base64 content part；文本/Excel → 抽全文并注明已进工作区），更早轮次只留 `[图片: xx]` 占位
   - 超出 token 预算（`AGENT_CONTEXT_MAX_TOKENS − 输出预留 − system` 成本）→ 历史压缩（见下节）；压缩失败或仍超预算 → 从最旧开始兜底裁剪，至少保留最新一条，绝不阻断对话
6. **工具调用循环**（`messages_work` 工作副本，不落盘不进历史）：
   - `llm.stream_chat` 增量 yield `delta` 事件
   - 上游返回 `tool_calls` → 追加 `assistant(tool_calls)` 消息 → 逐个执行（先 yield `tool` 事件维持 SSE 活跃）→ 结果作为 `tool` 消息回填 → 继续下一轮
   - 工具执行期间通过 ContextVar 事件队列边等边转发 `question`/`heartbeat`：`ask_user` 借此暂停本轮等待用户回答，回答后工具返回「用户回答：…」继续循环
   - 轮数超 `AGENT_SKILL_MAX_TOOL_ROUNDS`（当前 6）后剥掉 tools 强制收尾，并注入一条 user 消息要求直接作答；硬保险丝防异常上游死循环
   - 工具任何失败（未知工具/半截 JSON/SkillError/超时）都转成 tool 结果文本让模型自纠，不中断流
7. **截断自动续写**：`finish_reason=length` 且无 tool_calls 时，重置为组装消息、把已流出的部分答案拼回 assistant 消息并附「从中断处继续」指令重发（截断根因是输出预算而非输入超窗，压缩输入无效），每次重发先 yield `notice/truncated_resume`，最多 `AGENT_TRUNCATION_MAX_RETRIES` 次；耗尽后空正文 → `error`，非空正文 → `notice/truncated_final` 后收尾。
8. **上下文用量**：done.context_usage = 最后一次请求的 prompt+completion tokens（deepseek `stream_options.include_usage` 上报；mock/relay 无 usage 时降级本地估算），写入会话 JSON `context_usage` 供进度条恢复。
9. **产物收集**：对比工作区快照，「新增或被修改」且不在产物黑名单（可执行/脚本类）内的文件 → `persist_artifact` 挂到 assistant 消息；未知/无扩展名按 kind=file、octet-stream 普通文件下载 → `done.attachments` 事件携带 → 前端复用附件渲染（气泡卡片 + 预览 + 下载）。
10. **站内任务通知**（后台 task，不阻塞 done）：本轮实际调用过工具或产出文件时，以系统身份向消息中心写一条 `agent` 类型提醒；产物随消息附带（最多 `AGENT_NOTIFY_MAX_ATTACHMENTS` 个，直接走消息附件下载），`ref_type=agent_{office|coding}` + `ref_id=session_id` 支持前端一键跳回会话。普通闲聊不写，写库失败只记日志。
11. **记忆抽取**（后台 task，不阻塞回复）：正文非空时调度，见第七节。
12. **finally 清理工作区**：一次性目录，异常路径同样删除，避免磁盘残留。

### 上下文压缩（`_compress_history` / `_summarize_dropped`）

- 估算方式：中文 1 字 ≈ 1 token、其余 4 字符 ≈ 1 token（不引 tokenizer，误差约两成，靠输出预留兜底）；图片按 1000 token/张高估
- 超预算时把「最近 `AGENT_COMPRESSION_KEEP_RECENT`（6）条」之外的历史连同**上一次摘要**交给模型压成 ≤300 字要点，滚动合并后持久化在会话 JSON 的 `context_summary.text`，`covered_ids` 记账防重复压缩
- 仅在本轮真的压缩过时才注入摘要（预算充足走全文时注入会与原文重复）
- 全链路降级：内容太少不压、LLM 失败不压、mock 模式用确定性本地拼接——压缩只是优化，任何失败都退回兜底裁剪

## 五、存储设计（纯文件系统，不进数据库）

```
storage/
├── agent/                          # AGENT_STORAGE_DIR
│   ├── sessions/{session_id}.json  # 单会话完整消息流 + context_summary
│   ├── memory/{user_id}.json       # 长期记忆条目
│   ├── attachments/{id}.{ext}      # 附件/产物本体（id = uuid4 hex）
│   │            {id}.json          # sidecar 元数据（含 user_id 归属）
│   └── workspaces/{session_id}/{turn_uuid}/   # 一次性执行工作区，用后即删
└── skills/                         # AGENT_SKILLS_DIR
    ├── office/{pptx,xlsx,docx,pdf,demo-skill}/SKILL.md (+ references/ 等)
    └── coding/{code-review,systematic-debugging,verification-before-completion}/SKILL.md
```

关键约定：

- **原子写**：tmp → `replace`；Windows 文件被占用时重试一次（`agent_memory._atomic_write`）
- **并发**：按文件粒度 `asyncio.Lock`（`session:{id}` / `memory:{user_id}`），会话之间互不阻塞
- **防路径穿越**：`session_id` / `user_id` / 附件 ID 直接用作文件名，必须过 `^[A-Za-z0-9_-]{1,64}$` 白名单
- **读降级**：文件不存在 / JSON 损坏一律按空结构处理，不抛给调用方
- **归属校验**：会话、附件的所有权都记在文件里，读取时校验 `user_id`；不存在与无权限统一 404 不泄露存在性
- **技能热插拔**：清单指纹 = 各技能目录名 + 目录 mtime + SKILL.md mtime，变化才重扫；丢文件进目录免重启生效
- 已知取舍：`list_sessions` 遍历目录逐个读文件（数百会话内可接受，量大需建索引或迁库）；单会话消息无上限（每轮全量读写，量大需分片）；上传后未发送的孤儿附件不清理（内网低频，磁盘成本可忽略）

## 六、技能系统（渐进式披露）

- 技能包 = 目录 + `SKILL.md`（YAML frontmatter：name/description）+ 可选 `references/` 等；脚本 `scripts/` 不执行
- system prompt 只注入「技能名 + 一句话描述」清单（`SKILL_MANIFEST_TEMPLATE`），正文由模型按需调 `read_skill(skill_name[, path])` 获取——省上下文，且技能内容不进每轮预算
- `read_skill` 校验链（skill_service.py:229）：名字合法 → 清单白名单 → 相对路径形态（拒绝对路径/盘符/反斜杠/`..`）→ resolve 后不越出技能目录（拦符号链接逃逸）→ 文本扩展名白名单 → 存在性 → 大小上限；SKILL.md 剥掉 frontmatter 只回正文
- 技能存在时工具清单附加 `run_python`：read_skill 拿「怎么做」，run_python 才能真实产出文件，两者配合完成「Excel → PPT」这类生成型任务

## 七、长期记忆

- 类型三类：`preference`（偏好）/ `fact`（客观事实）/ `project`（进行中工作）；每条 ≤200 字
- 每轮回复完成后**后台**抽取（`asyncio.create_task`，应用关闭时统一取消）：`MEMORY_EXTRACT_PROMPT` 要求严格 JSON 数组输出，解析容错（容忍 markdown 包裹、失败返回空）
- 合并去重：内容归一化（去空白、小写）比对，命中更新、未命中新增；超 `AGENT_MEMORY_MAX_ITEMS`（50）按 `updated_at` 淘汰最旧
- 注入：`render_memory_block` 渲染成条目列表拼进 system prompt，空记忆不渲染空壳；全程吞异常，抽取失败对用户零可见影响

## 八、代码执行（run_python）

安全立场：**内网可信环境的设计取舍，不是安全沙箱**（模型代码与服务进程同权限，无法阻止写工作区外路径；禁网在 Windows 无容器环境做不到）。实际防线：

- 子进程用 `sys.executable`（保证 python-pptx/openpyxl 等依赖可用），cwd = 工作区
- **最小化环境变量**：只带 PATH/SYSTEMROOT/TEMP 等十余个必需项，`.env` 注入的数据库密码、上游 API key 绝不进子进程；`PYTHONIOENCODING=utf-8` 防中文乱码
- 单次超时 `AGENT_CODE_EXEC_TIMEOUT_SECONDS`（120s）强杀（Windows 下先 kill 再收尾 communicate，防残留进程锁文件）；全局并发信号量（2）
- 代码长度 ≤20000 字符；stdout/stderr 截断 ≤4000 字符回传；产物数量 ≤4、单文件 ≤10MB
- 产物收集 = 快照对比「新增或变更」− 锁文件（`~$`/`.`开头）/`__pycache__` − 可执行/脚本类黑名单（exe/dll/bat/ps1 等）；其余任意类型按普通文件下载返还，数量超限保留最新
- 附件白名单 `_EXTENSION_TABLE` 六类 kind：image / text / excel / pdf / word / ppt；doc/xls/ppt 旧格式与压缩包明确拒绝

子进程可用第三方库：python-pptx、openpyxl、python-docx、pypdf、Pillow；**无 pandas/matplotlib/numpy**（技能文档已写明替代方案）。

## 九、LLM 上游（llm.py）

| | relay（默认） | deepseek | mock |
|---|---|---|---|
| 端点 | LM Studio 中转站 `/v1/chat/completions`，X-API-Key | DeepSeek 开放平台，Bearer | 无网络请求 |
| 特殊处理 | `_enable_queue` 私有排队参数；末尾元数据事件 `{"_node_id","_queue_wait_ms"}`；读超时对齐最长 300s 排队 | `reasoning_effort="none"` 强制关思考（v4 混合推理模型的 reasoning 计入 max_tokens，长思考烧穿预算导致正文为空） | 三分支假流式：带 tools 首轮产 tool_call 分片（复用真实累积逻辑）、有 tool 历史时引用结果作答、其余普通回复 |
| 用途 | 生产 | 中转站不可达时调试（当前 `.env` 即此模式，模型 `deepseek-v4-flash`） | 离线验证全链路 |

- 流式解析容忍半包/脏数据（跳过不中断）；tool_calls 按 index 分片累积，兼容「首片全量 + 后续增量」与「末尾完整 message」两种形态
- 推理模型思考期 yield 空 token 当 SSE 心跳，防中间代理静默断流
- `finish_reason=length` 由 agent_service 接管：自动续写重试（见第四节第 7 步），重试耗尽且正文空才报 error
- deepseek 流式请求带 `stream_options.include_usage`，usage（prompt/completion tokens）捕获进 `meta["usage"]`；relay/mock 无 usage，上层降级估算
- `probe_relay()`：relay 探 `/health`，deepseek 探带鉴权的 `/v1/models`

## 十、配置项（app/core/config.py，.env 可覆盖）

| 配置 | 默认 | 当前 .env | 说明 |
|---|---|---|---|
| `LLM_PROVIDER` | relay | deepseek | 上游类型 |
| `LLM_MOCK` | true | false | mock 模式开关 |
| `AGENT_STORAGE_DIR` | storage/agent | 同 | 会话/记忆/附件/工作区根目录 |
| `AGENT_HISTORY_TURNS` | 20 | 同 | 送入模型的最大历史消息条数 |
| `AGENT_MEMORY_ENABLED` / `AGENT_MEMORY_MAX_ITEMS` | true / 50 | 同 | 长期记忆开关与上限 |
| `AGENT_CONTEXT_MAX_TOKENS` | 8192 | **32768** | 模型上下文窗口（需与推理端一致） |
| `AGENT_CONTEXT_OUTPUT_RESERVE_TOKENS` | 2048 | 同 | 输出预留，其余才是输入预算 |
| `AGENT_COMPRESSION_KEEP_RECENT` | 6 | 同 | 压缩时永远原样保留的最近条数 |
| `AGENT_TRUNCATION_MAX_RETRIES` | 2 | 同 | 输出截断自动续写次数，0=关闭 |
| `AGENT_ATTACHMENT_MAX_SIZE_MB` / `MAX_COUNT` / `TEXT_MAX_CHARS` | 10 / 4 / 4000 | 同 | 附件三限 |
| `AGENT_SKILLS_ENABLED` | false | **true** | 技能开关 |
| `AGENT_SKILL_MAX_TOOL_ROUNDS` | 3 | **6** | 单轮 tool_calls 轮数上限 |
| `AGENT_SKILL_FILE_MAX_CHARS` / `DESC_MAX_CHARS` | 20000 / 200 | 同 | read_skill 正文截断 / 清单描述截断 |
| `AGENT_CODE_EXEC_ENABLED` | true | 同 | run_python 开关 |
| `AGENT_CODE_EXEC_TIMEOUT_SECONDS` / `OUTPUT_MAX_CHARS` / `MAX_CONCURRENCY` | 120 / 4000 / 2 | 同 | 执行三限 |
| `AGENT_MAIL_ENABLED` | true | 同 | send_mail 开关（仅 office agent） |
| `AGENT_MAIL_ALLOWED_DOMAIN` | example.com | 同 | send_mail 收件人域名白名单 |
| `AGENT_ASK_USER_ENABLED` | true | 同 | ask_user 开关（弹卡片提问并暂停本轮） |
| `AGENT_ASK_USER_TIMEOUT_SECONDS` | 180 | 同 | 等待回答超时，超时后模型自行继续 |
| `AGENT_NOTIFY_ENABLED` | true | 同 | 工具型任务/产物写入消息中心 |
| `AGENT_NOTIFY_MAX_ATTACHMENTS` | 5 | 同 | 单条任务通知携带的产物附件上限 |

## 十一、测试

- `tests/test_code_exec_service.py`、`tests/test_skill_service.py`：run_python 与技能服务的单元测试
- `tests/test_agent_stream.py`：stream_turn 截断自动续写与上下文用量（脚本化假上游，离线运行）
- `tests/test_mail_tool_service.py`：send_mail 工具校验链（域名白名单/格式/上限/失败文本）
- `tests/test_ask_user.py`：ask_user 注册条件、question 事件推送、回答唤醒/归属校验、超时清理与 run_turn 续写闭环
- `tests/test_feedback_api.py`：反馈接口离线测试（ASGITransport + dependency_overrides + 邮件 mock）
- `tests/test_auth.py`、`tests/test_api_login.py`、`tests/test_api_sample.py`：既有认证/API 测试（需内网 DB）
- Agent 全链路验证走真实浏览器 + DeepSeek（见项目记忆 2026-09-03 记录）；e2e 临时脚本已随本次清理移除，需要时可按「ASGITransport 进程内跑 FastAPI + RS256 自签 JWT（不查库）」的方式重建

## 十二、已知限制与候选改进

1. 会话列表 O(n) 遍历、单会话 JSON 全量读写——量大时需索引或迁库
2. run_python 非沙箱——模型代码以服务同权限运行，公网环境不可用
3. 孤儿附件、会话无 TTL 清理——长期运行需加清扫任务
4. token 估算是启发式——换强 tokenizer（tiktoken 离线包）可提精度
5. 上下文压缩与记忆抽取共用对话上游——高峰期可能与用户回复争抢中转站排队
