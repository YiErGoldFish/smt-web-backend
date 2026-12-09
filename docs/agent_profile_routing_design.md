# Agent Profile + 统一入口路由 详细设计稿

> 状态：设计稿 v1（2026-12-02），待评审。本文档是滚动更新的唯一计划源：决策落定后更新第 12 节并在对应步骤标注。
> 关联文档：`docs/agent_architecture.md`（现状实现）、`docs/agent_system_detailed_design.md`（早期选型，部分过时）。
> 本稿只描述设计，不含代码改动。

---

## 1. 背景

### 1.1 现状问题

1. **入口与 Agent 绑定**：前端必须传 `assistant_type`（`Literal["office","coding"]`，见 `app/schemas/ai.py:25`），用户先选"办公/编程"再提问。
2. **配置分散**：新增一个 Agent 要同时改四处——人格在 `prompts.py`、技能目录靠 `assistant_type` 拼路径、工具开关在 `agent_tools/__init__.py:28`、邮件工具里还硬编码了 `assistant_type == "office"`（`agent_tools/__init__.py:35`）。
3. **技能语义重叠**：17 个技能目录中，同一 Agent 内存在多组近义技能（`code-review` / `code-smell-analyzer`、`python` / `senior-python-developer`、`xlsx` / `excel-csv-master`），小模型选择不稳定。
4. **扩展没有挂载点**：后续要接 RAG、内部接口、内部 Agent，目前没有"按 Agent 声明工具与技能"的统一位置。
5. **工具/技能全量加载**：当前 3 个工具无感，但接入 RAG 和内部接口后工具数会突破小模型可稳定选择的规模。

### 1.2 目标

- 提供**统一 AI 入口**：用户不必先选 Agent，系统按规则/模型路由到具体 Agent，同时保留手动指定。
- 把"人格 + 技能 + 工具 + 轮数上限"收敛为**声明式 Agent Profile**，新增能力只改配置、不改编排代码。
- 为 RAG、内部接口、内部 Agent 预留**工具分组**挂载点。
- **完全兼容现有前端与历史会话**，可分步上线、每步可回滚。

### 1.3 非目标

- 不做"总管 Agent 用自由文本指挥子 Agent"的多层自治结构。
- 不引入 LangChain 等 Agent 框架，沿用现有自研轻量引擎。
- 不在本期实现 RAG / 内部接口本体，只做挂载机制。

---

## 2. 现状基线（代码事实）

| 关注点 | 现状 | 位置 |
|---|---|---|
| 请求契约 | `assistant_type` 必填，枚举 office/coding | `app/schemas/ai.py:25` |
| 会话持久化 | 会话 JSON 存 `assistant_type`，以其为权威 | `agent_service.py:426`、`agent_memory.py:157` |
| 人格选择 | `SYSTEM_PROMPTS.get(assistant_type) or SYSTEM_PROMPTS["office"]` | `agent_service.py:243` |
| 技能目录 | `AGENT_SKILLS_ROOT / assistant_type` | `skill_service.py:135` |
| 技能清单注入 | 只注入该目录的 name+description，正文按需 `read_skill` | `skill_service.py:169` |
| 工具注册 | `build_registry(assistant_type)`：read_skill / run_python / send_mail | `agent_tools/__init__.py:28` |
| 工具轮数 | `AGENT_SKILL_MAX_TOOL_ROUNDS`（代码默认 3） | `agent_runner.py:92` |
| 会话切换 | 不支持，`stream_turn` 只读会话里的 `assistant_type` | `agent_service.py:426` |
| 记忆作用域 | 按 `user_id` 全局，不区分 Agent | `agent_memory.py:343` |
| SSE 事件 | session / delta / tool / notice / done / error | `ai_api.py:7` |

结论：**统一入口所需的全部执行能力已经存在**，缺的只是"路由决策"和"配置收敛"两层。

---

## 3. 总体设计

### 3.1 分层

```
              ┌─────────────────────────────────────────────┐
  前端/调用方 →│ 统一入口  POST /api/v1/ai/chat/stream        │
              │   assistant_type = "auto" | "office" | ...  │
              └───────────────────┬─────────────────────────┘
                                  ▼
              ┌─────────────────────────────────────────────┐
              │ 路由层 agent_router                          │
              │  1) 会话粘滞（已有会话 → 沿用当前 Agent）      │
              │  2) 显式指定（请求里给了具体 Agent → 直接采用） │
              │  3) 规则路由（关键词/代码块/附件类型）          │
              │  4) LLM 兜底（规则不命中且开关开启）           │
              │  5) 默认 Agent                               │
              └───────────────────┬─────────────────────────┘
                                  ▼
              ┌─────────────────────────────────────────────┐
              │ Agent Profile 注册表                         │
              │  {prompt_key, skills_dir, tool_groups, ...} │
              └───────────────────┬─────────────────────────┘
                                  ▼
              ┌─────────────────────────────────────────────┐
              │ 现有执行链路（不改）                          │
              │  _compose_messages → run_turn → llm.stream  │
              └─────────────────────────────────────────────┘
```

### 3.2 关键原则

1. **规则优先，LLM 只做兜底**：本地小模型路由误判率高且多一次调用，规则命中即返回。
2. **会话粘滞**：路由只决定首轮；后续轮沿用当前 Agent，避免同一话题每轮换人。显式切换或强信号才改。
3. **Profile 声明式**：人格、技能目录、工具组、轮数上限写在一处。
4. **字段向后兼容**：`session.assistant_type` 语义从"人格"扩展为"当前 Agent id"，字段名与历史数据不变。
5. **工具分组**：工具数 ≤ 阈值时全量下发；超过阈值后按 Profile 只挂对应组，必要时配合元工具。

---

## 4. Agent Profile

### 4.1 数据模型

```python
# app/services/agent_profiles.py
@dataclass(frozen=True)
class AgentProfile:
    id: str                      # 唯一标识，同时作为 session.assistant_type 的值
    display_name: str            # 前端展示名（"办公助手"）
    description: str             # 给路由规则/LLM 路由/前端入口卡看的一句话
    prompt_key: str              # SYSTEM_PROMPTS 的键
    skills_dir: str              # storage/skills 下的子目录名
    tool_groups: tuple[str, ...] # 见 4.3
    max_tool_rounds: int | None  # None = 用全局配置
    enabled: bool = True
```

注册表：

```python
AGENT_PROFILES: dict[str, AgentProfile] = {...}
def get_profile(agent_id: str) -> AgentProfile | None: ...
def list_profiles() -> list[AgentProfile]: ...   # 仅 enabled
def default_profile() -> AgentProfile: ...
```

### 4.2 内置 Profile

| id | display_name | prompt_key | skills_dir | tool_groups |
|---|---|---|---|---|
| `office` | 办公助手 | office | office | core, mail |
| `coding` | 编程助手 | coding | coding | core |

（`core` = read_skill + run_python；`mail` = send_mail。RAG/内部接口后续新增组。）

### 4.3 工具分组

| 组 | 工具 | 何时挂载 |
|---|---|---|
| `core` | read_skill, run_python | 默认 |
| `mail` | send_mail | office |
| `retrieval`（预留） | search_docs, read_doc | 接 RAG 后按 Profile 开 |
| `internal_api`（预留） | 各内部接口适配器 | 接内部接口后按 Profile 开 |

规则：
- 单 Profile 工具总数 ≤ `AGENT_TOOL_GROUP_META_THRESHOLD`（建议 8）时，全量下发，不做元工具。
- 超过阈值时，只下发 `core` + 路由器判定需要的一个组，并提供 `explore_tools` 元工具按组解锁（对应上一轮讨论的环节二）。

### 4.4 与现有代码的映射（行为等价重构）

| 现在 | 改为 |
|---|---|
| `SYSTEM_PROMPTS.get(assistant_type) or SYSTEM_PROMPTS["office"]` | `SYSTEM_PROMPTS[profile.prompt_key]`，未知 id 在请求期拒绝 |
| `AGENT_SKILLS_ROOT / assistant_type` | `AGENT_SKILLS_ROOT / profile.skills_dir` |
| `build_registry(assistant_type)` | `build_registry(profile)` |
| `if settings.AGENT_MAIL_ENABLED and assistant_type == "office"` | `if "mail" in profile.tool_groups and settings.AGENT_MAIL_ENABLED` |
| `session.assistant_type` | 语义改为 agent_id，字段名与存储不变 |

---

## 5. 路由设计

### 5.1 决策优先级

```
输入：session_id?, requested_agent, message, attachment_ids

1. 显式指定：requested_agent ∈ 具体 Agent 且 session 不存在或与当前不同
       → 采用 requested_agent（记录切换原因 "explicit"）
2. 会话粘滞：session 已存在且 requested_agent == "auto"
       → 默认沿用 session.agent；仅当新消息对另一 Agent 有强信号（见 5.3）时切换
3. 规则路由：无会话且 requested_agent == "auto"
       → 规则打分，胜出分 ≥ 阈值且领先 ≥ 1 → 采用（"rule"）
4. LLM 兜底：规则不达标且 AGENT_ROUTING_MODE == "hybrid"/"llm"
       → 一次短请求判定（"llm"），失败/超时 → 默认 Agent
5. 默认：AGENT_ROUTING_DEFAULT_AGENT（"default"）
```

### 5.2 规则表（可配置常量）

| 信号 | 命中条件 | 加权 |
|---|---|---|
| 代码块 | 正文含 ``` 围栏 | coding +2 |
| 代码/报错词 | 报错、异常、堆栈、traceback、bug、修复、重构、单元测试、pytest、函数、接口签名、SQL、索引、慢查询、git、commit、merge | coding +1/命中（累计上限 +3） |
| 办公事务词 | 邮件、发送、通知、周报、月报、会议纪要、请假、排班、日程、流程、公文、通知稿 | office +1/命中（累计上限 +3） |
| 文档生成词 | PPT、幻灯片、Word、Excel、表格、PDF、汇报材料、提案 | office +1/命中（累计上限 +2） |
| 附件类型 | `.py/.ts/.js/.java/.sql/.go` → coding +2；`.pptx/.xlsx/.docx/.pdf` → office +2 |

- 同分或分差 < 1 → 不判定，进入下一步。
- 规则表放在 `app/services/agent_router.py` 的常量区，便于按实际问句迭代。

### 5.3 会话粘滞与强信号切换

- 已有会话：默认保持当前 Agent（零成本、零误判）。
- 强信号切换条件（同时满足）：
  1. 当前 Agent 对本次消息得分为 0；
  2. 另一 Agent 得分 ≥ 2；
  3. `AGENT_STICKY_SESSION=true` 时仍允许强信号切换（即粘滞不是绝对锁）。
- 切换时在会话 JSON 追加 `agent_switches: [{at, from, to, reason}]`，SSE `session` 事件携带新 Agent 与切换原因。

### 5.4 LLM 兜底路由

- 触发：仅首轮、规则不达标、`LLM_MOCK=false`、`AGENT_ROUTING_MODE` 允许。
- 请求：`max_tokens=64`、`temperature=0`、`timeout=8s`（需给 `llm.complete` 增加 `timeout`/`temperature` 参数）。
- 提示词（固定模板）：

```
你是任务路由器。根据用户消息选择最合适的助手，只输出 JSON。
可选助手：
- office：办公事务、文档生成、邮件、报表解读、流程答疑
- coding：代码编写与审查、Bug 诊断、数据库与 Git
输出格式：{"agent":"office|coding","confidence":0.0-1.0}
用户消息：<message>
```

- 输出解析：取首个 `{...}`，校验 agent 属于注册表；`confidence < AGENT_ROUTING_MIN_CONFIDENCE` → 默认 Agent。
- 失败口径：任何异常/超时/解析失败 → 默认 Agent，不重试、不阻断对话。

### 5.5 switch_agent 工具（可选，下一轮生效）

- 工具名：`switch_agent`，参数 `{agent, reason}`。
- 仅当注册表内 enabled 的 Agent 数 > 1 且 `AGENT_ROUTING_ENABLED=true` 时挂载。
- 执行语义：只写入"待切换"信号，**下一轮生效**；本轮继续用当前工具集，避免一轮内重建 system prompt 与工具表。
- 工具返回："已切换到 xxx 助手，将在下一轮生效。"

---

## 6. 接口与契约变更

### 6.1 请求

| 字段 | 现在 | 变更 | 兼容性 |
|---|---|---|---|
| `assistant_type` | 必填 `office`/`coding` | 允许 `"auto"`；合法值改为注册表中 enabled 的 id 或 `auto` | 旧值行为不变 |
| `session_id` | 可选 | 不变 | — |

`SessionCreate.assistant_type` 仍要求具体 Agent，不接受 `"auto"`（建空会话必须有明确归属）。

### 6.2 新增端点

`GET /api/v1/ai/agents`

```json
{
  "code": 0,
  "message": "ok",
  "data": [
    {"id": "office", "display_name": "办公助手", "description": "办公事务、文档生成、邮件、报表解读", "enabled": true},
    {"id": "coding", "display_name": "编程助手", "description": "代码编写与审查、Bug 诊断、数据库与 Git", "enabled": true}
  ]
}
```

供前端渲染入口卡/下拉，不再硬编码两个选项。

### 6.3 SSE `session` 事件扩展（只增不改）

```json
{
  "type": "session",
  "session_id": "...",
  "assistant_type": "coding",
  "agent": {"id": "coding", "display_name": "编程助手"},
  "route": {"mode": "rule", "confidence": 0.85, "reason": "命中代码块 + 报错关键词"},
  "title": "..."
}
```

- `assistant_type` 保留原字段，旧前端无感知。
- `route.mode` 枚举：`explicit | sticky | rule | llm | default`。
- 切换轮次额外携带 `route.switched_from`。

### 6.4 会话 JSON 扩展（只增不改）

```json
{
  "assistant_type": "coding",
  "agent_switches": [{"at": 1767225600000, "from": "office", "to": "coding", "reason": "rule"}]
}
```

旧会话无该字段时按空列表处理。

---

## 7. 技能与工具整理

### 7.1 技能合并（第 1 步，独立于路由）

| 合并 | 动作 |
|---|---|
| `python` + `senior-python-developer` | 合并为 `python`（保留生产级规范内容） |
| `code-review` + `code-smell-analyzer` | 合并为 `code-review`（双轴评审 + 分级缺陷） |
| `xlsx` + `excel-csv-master` | 合并为 `xlsx`（读取分析 + 清洗建模） |
| `office-toolkit` | 正文拆入 `pptx/docx/xlsx/pdf` 的 `references/`，不再作为独立技能 |
| `demo-skill` | 移出技能目录，保留在 `_archive/` 作示例 |
| `database-operations` + `sql-database-toolkit` | 保留两个，重写 description 划清"设计/运维"与"写 SQL/分析" |
| `systematic-debugging` + `verification-before-completion` | 合并为 `debug-and-verify`（查根因 + 完成前验证两条纪律） |

目标：每 Agent 5–6 个技能，描述互斥性提高。

### 7.2 Profile 与技能目录

沿用一 Agent 一目录（`storage/skills/<skills_dir>/`）。若将来两个 Profile 共享技能，`skills_dir` 支持多目录列表（本期不做）。

---

## 8. 配置项（`app/core/config.py`）

| 配置 | 默认 | 说明 |
|---|---|---|
| `AGENT_ROUTING_ENABLED` | `false` | 路由总开关；关闭时 `auto` 按旧逻辑拒绝或回落默认 |
| `AGENT_ROUTING_MODE` | `"rules"` | `rules` / `hybrid` / `llm` |
| `AGENT_ROUTING_DEFAULT_AGENT` | `"office"` | 兜底 Agent |
| `AGENT_ROUTING_MIN_CONFIDENCE` | `0.6` | LLM 路由最低置信度 |
| `AGENT_ROUTING_LLM_TIMEOUT_SECONDS` | `8` | 路由请求超时（独立于对话 300s） |
| `AGENT_ROUTING_LLM_MAX_TOKENS` | `64` | 路由输出上限 |
| `AGENT_STICKY_SESSION` | `true` | 会话粘滞 |
| `AGENT_TOOL_GROUP_META_THRESHOLD` | `8` | 超过则启用工具分组 + 元工具 |

---

## 9. 实施步骤（每步可独立验收与回滚）

### Step 1：技能合并（数据整理，无代码变更）

> 已实施（2026-12-08）：office 5 个（daily-planner/docx/pdf/pptx/xlsx），coding 6 个（code-review/database-operations/debug-and-verify/git-essentials/python/sql-database-toolkit）；被合并的 7 个旧目录在 `storage/skills/_archive/`。

- 改动：按 7.1 合并目录与描述；旧目录先移动到 `storage/skills/_archive/` 而非删除。
- 验收：`list_skills("office")` / `list_skills("coding")` 各 5–6 个；`read_skill` 正常；`pytest tests/test_skill_service.py` 通过；实际对话抽查技能命中。
- 回滚：把 `_archive/` 下目录移回原位。
- 预估：0.5–1 人日（主要是内容合并）。

### Step 2：Agent Profile 注册表（等价重构）

- 改动：新增 `app/services/agent_profiles.py`；`build_registry` 改收 `profile`；`_compose_messages` 用 `profile.prompt_key` / `profile.skills_dir`；`assistant_type` 增加注册表校验。
- 验收：现有 `tests/test_agent_stream.py`、`tests/test_skill_service.py` 全过；同一请求下发给上游的工具清单与人格与改动前一致（对比日志）。
- 回滚：`AGENT_PROFILES_ENABLED=false` 走旧分支（保留一个过渡函数即可）。
- 预估：0.5 人日。

### Step 3：统一入口（显式 + 粘滞）

- 改动：`ChatStreamRequest` 接受 `auto`；`resolve_session` 前增加路由决策；新增 `GET /agents`；`session` 事件扩展 `agent` / `route`；会话切换写入 `agent_switches`。
- 验收：
  - 旧前端传 `office`/`coding` 行为逐字不变（回归用例）；
  - 新前端传 `auto` 首轮按规则/默认选 Agent，后续轮粘滞；
  - 历史会话（无新字段）正常读取。
- 回滚：`AGENT_ROUTING_ENABLED=false`，`auto` 回落为 `AGENT_ROUTING_DEFAULT_AGENT`。
- 预估：0.5–1 人日。

### Step 4：规则路由

- 改动：新增 `app/services/agent_router.py`，实现 5.2 打分；构建 30–50 条典型问句评测集。
- 验收：评测集准确率目标 ≥ 90%，歧义句必须落入"不判定"而非误判；单元测试表驱动覆盖每个规则。
- 回滚：`AGENT_ROUTING_MODE` 切回 `"llm"` 或关闭路由。
- 预估：0.5 人日 + 评测集整理。

### Step 5：LLM 兜底 + switch_agent

> 已实施（2026-12-08）：`llm.complete` 支持 `timeout`/`temperature`；`agent_router.decide_async` 实现 5.4（仅首轮、hybrid/llm 模式、mock 跳过、失败/超时/低置信度回落默认）；`switch_agent` 工具写 `pending_agent`，下一轮 `resolve_session` 消费并记入 `agent_switches`（reason=`switch_agent 工具`）。

- 改动：`llm.complete` 增加 `timeout` / `temperature` 参数；实现 5.4；加 `switch_agent` 工具（下一轮生效）。mock 模式下跳过 LLM 路由。
- 验收：上游不可达/超时 8s 内回落默认 Agent；mock 模式路由结果确定；切换在下一轮生效且有日志。
- 回滚：`AGENT_ROUTING_MODE="rules"`，`switch_agent` 不挂载。
- 预估：1 人日。

### Step 6：工具分组挂载点（为 RAG/内部接口预留）

- 改动：`build_registry(profile)` 按 `tool_groups` 组装；超过阈值启用分组 + `explore_tools`。
- 验收：单 Profile 工具数超阈值时实际下发的 schema token 明显下降；未挂载组的工具调用返回"当前未启用"提示而非报错。
- 回滚：阈值调大即回到全量下发。
- 预估：1 人日（不含 RAG/接口本体）。

---

## 10. 测试与评测

| 类型 | 内容 | 位置 |
|---|---|---|
| 单元 | Profile 解析、规则打分、粘滞切换条件 | 新增 `tests/test_agent_profiles.py`、`tests/test_agent_router.py` |
| 契约 | `auto` / 显式 / 旧请求三种输入的 SSE 字段 | 扩展现有流式测试 |
| 回归 | `tests/test_agent_stream.py` 全过，行为不变 | 现有 |
| 评测 | 30–50 条典型问句 → 期望 Agent，规则与 LLM 分别统计 | 新增评测脚本（离线） |
| 手工 | 前端旧入口、新入口、会话中切换 | 浏览器 |

---

## 11. 风险与缓解

| 风险 | 影响 | 缓解 |
|---|---|---|
| 小模型路由误判 | 答非所问 | 规则优先；低置信度回落默认；会话粘滞；前端可手动改 |
| 路由多一次 LLM 调用 | 首轮延迟 | 仅首轮、仅规则不命中、8s 超时、mock 跳过 |
| 会话中途切换导致上下文串味 | 回答风格突变 | 切换落 `agent_switches` 并在 SSE 告知前端；记忆保持全局 |
| 技能合并破坏现有提示引用 | 技能不可用 | 合并前备份到 `_archive/`；`read_skill` 白名单校验会兜底报错 |
| Profile 配置漂移 | 新增 Agent 漏配 | 启动自检：遍历注册表校验 prompt_key / skills_dir / tool_groups 存在性，WARN 不阻塞 |
| 前端改造量 | 上线协调 | 旧字段与旧取值保持兼容，前端可后置接入 |

---

## 12. 开放决策（待拍板，落定后更新本节）

> 每项：现状 → 选项 → 推荐 → 影响 → 工作量。

**A1. 路由触发策略**
- 现状：前端手动选。
- 选项：A) 纯手动；B) 规则优先 + LLM 兜底；C) 每轮 LLM 路由。
- 推荐：**B**。
- 影响：B 在首轮多一次最多 8s 的调用（可关闭），C 每轮都加延迟且小模型误判率高。
- 工作量：B 约 2 人日；C 在此基础上每轮加调用成本。

**A2. Profile 配置载体**
- 选项：A) Python dataclass 常量；B) YAML 文件；C) 数据库。
- 推荐：**A** 起步，YAML 后置。
- 影响：A 有类型检查与启动自检，改配置需发版；YAML 可热改但需校验层；C 过重。
- 工作量：A 0.5 人日；B 在 A 基础上 +0.5 人日。

**A3. 会话内切换语义**
- 选项：A) 切换时新建会话；B) 同会话粘滞 + 显式切换；C) 每轮重新路由。
- 推荐：**B**。
- 影响：A 历史割裂；C 话题内 Agent 反复横跳；B 最贴近用户直觉。
- 工作量：B 含在 Step 3 内。

**A4. 记忆作用域**
- 选项：A) 保持按用户全局；B) 按 Agent 隔离。
- 推荐：**A** 起步。
- 影响：B 会让"用户偏好"在两个 Agent 间不共享，且现有 `USER.md` 需要迁移；A 风险最低。
- 工作量：A 0；B 约 1–2 人日含迁移。

**A5. 低置信度行为**
- 选项：A) 默认 Agent；B) 反问用户一句；C) 默认 Agent + 前端提示"可切换"。
- 推荐：**A**（前端提示可后置为 C）。
- 影响：B 多一轮交互，办公/编程歧义句较多时会打断；A 最顺滑。
- 工作量：A 0；C +0.5 人日（前端）。

**A6. `switch_agent` 工具是否 v1 上线**
- 选项：A) v1 上线（下一轮生效）；B) 后置到有真实需求时。
- 推荐：**A**，但仅在 Step 5 开启。
- 影响：提前给模型一个受控的转交手段，避免"执行中发现拿错工具"只能硬答。
- 工作量：0.5 人日。

**A7. 工具分组阈值**
- 推荐：**8**。
- 影响：低于 8 时元工具本身也是负担；高于 8 时小模型工具选择开始不稳。接 RAG/接口后按实测微调。

---

## 13. 附录

### 13.1 路由决策伪代码

```python
async def decide(session, requested, message, attachment_kinds) -> RouteDecision:
    if session is None:
        if requested != "auto":
            return RouteDecision(requested, "explicit")
        scores = rule_scores(message, attachment_kinds)
        best = argmax(scores)
        if scores[best] >= 2 and scores[best] - second(scores) >= 1:
            return RouteDecision(best, "rule")
        if routing_mode_uses_llm():
            llm = await llm_route(message)
            if llm and llm.confidence >= min_conf:
                return RouteDecision(llm.agent, "llm")
        return RouteDecision(default_agent(), "default")

    current = session.agent
    if requested != "auto" and requested != current:
        return RouteDecision(requested, "explicit")
    scores = rule_scores(message, attachment_kinds)
    if sticky and scores[current] == 0:
        other = argmax_excluding(scores, current)
        if scores[other] >= 2:
            return RouteDecision(other, "rule", switched_from=current)
    return RouteDecision(current, "sticky")
```

### 13.2 兼容性矩阵

| 场景 | 行为 |
|---|---|
| 旧前端传 `office` / `coding` | 与现在一致 |
| 新前端传 `auto`，无会话 | 规则 → LLM → 默认 |
| 新前端传 `auto`，有会话 | 粘滞，强信号才切 |
| 旧会话 JSON（无 `agent_switches`） | 按空列表读取 |
| 旧 SSE 解析器 | 忽略新增 `agent` / `route` 字段 |
| `AGENT_ROUTING_ENABLED=false` | `auto` 回落默认 Agent，其余不变 |

### 13.3 变更文件清单（预估）

| 文件 | 变更 |
|---|---|
| `app/services/agent_profiles.py` | 新增：Profile 定义与注册表 |
| `app/services/agent_router.py` | 新增：规则 + LLM 兜底路由 |
| `app/schemas/ai.py` | `assistant_type` 支持 `auto`；新增 Agent 列表 schema |
| `app/routers/ai_api.py` | 接入路由；新增 `GET /agents` |
| `app/services/agent_service.py` | 组装改用 profile；会话切换落盘 |
| `app/services/agent_tools/__init__.py` | 按 `tool_groups` 组装 |
| `app/services/agent_memory.py` | 新增 `update_session_agent` / `agent_switches` |
| `app/core/config.py` | 新增第 8 节配置项 |
| `app/core/llm.py` | `complete` 支持 `timeout` / `temperature` |
| `docs/agent_architecture.md` | 落地后同步更新现状 |
