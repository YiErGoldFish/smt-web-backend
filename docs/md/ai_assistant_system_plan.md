# AI助手系统架构规划文档

## 1. 项目概述

### 1.1 背景
基于现有SMT_WEB FastAPI后端项目，在llm-relay.example.com服务器上构建AI助手系统，集成千问Skills能力，提供两类专业化AI助手服务。

### 1.2 目标
- **编程助手**：辅助代码开发、调试、重构等编程任务
- **办公助手**：处理Excel、PPT、Word等办公文档的自动化操作

### 1.3 技术栈选择

#### Agent框架选型（FastAPI适配）

| 框架 | 优势 | 适用场景 | 推荐度 |
|------|------|---------|--------|
| **LangChain** | 生态成熟、组件丰富、FastAPI集成简单 | 复杂多步任务、工具调用链 | ⭐⭐⭐⭐⭐ |
| **LlamaIndex** | RAG能力强、数据索引优化 | 知识库检索、文档问答 | ⭐⭐⭐⭐ |
| **AutoGen** | 多Agent协作、对话驱动 | 多角色协同任务 | ⭐⭐⭐ |
| **CrewAI** | 轻量级、任务编排简洁 | 简单工作流 | ⭐⭐⭐ |
| **自研轻量级** | 完全可控、无额外依赖 | 定制化需求强 | ⭐⭐⭐⭐ |

**最终建议**：采用 **LangChain + 自研轻量级封装**
- LangChain提供核心Agent能力和工具调用机制
- 自研封装层对接FastAPI路由和现有业务逻辑
- 避免过度工程化，保持与现有架构的一致性

---

## 2. 系统架构设计

### 2.1 整体架构图

```
┌─────────────────────────────────────────────────────────────┐
│                     前端 (Vue/React)                         │
│  ┌──────────────┐  ┌──────────────┐  ┌──────────────┐      │
│  │  编程助手UI   │  │  办公助手UI   │  │  会话管理     │      │
│  └──────────────┘  └──────────────┘  └──────────────┘      │
└─────────────────────────────────────────────────────────────┘
                            │
                            ▼ HTTP/WebSocket
┌─────────────────────────────────────────────────────────────┐
│              FastAPI 后端 (app/main.py)                      │
│                                                              │
│  ┌──────────────────────────────────────────────────────┐  │
│  │          AI助手路由层 (app/routers/ai_assistants/)    │  │
│  │  - /api/v1/ai/coding-assistant                       │  │
│  │  - /api/v1/ai/office-assistant                       │  │
│  │  - /api/v1/ai/sessions                               │  │
│  └──────────────────────────────────────────────────────┘  │
│                            │                                │
│  ┌──────────────────────────────────────────────────────┐  │
│  │         Agent编排层 (app/services/agents/)           │  │
│  │  ├── CodingAgent                                     │  │
│  │  │   ├── CodeAnalysisTool                           │  │
│  │  │   ├── CodeGenerationTool                         │  │
│  │  │   ├── DebuggingTool                              │  │
│  │  │   └── SkillRouter (qianwen-find-skills)          │  │
│  │  └── OfficeAgent                                     │  │
│  │      ├── ExcelTool (xlsx skill)                     │  │
│  │      ├── PPTTool (pptx skill)                       │  │
│  │      ├── WordTool (docx skill)                      │  │
│  │      └── PDFTool (pdf skill)                        │  │
│  └──────────────────────────────────────────────────────┘  │
│                            │                                │
│  ┌──────────────────────────────────────────────────────┐  │
│  │        Skills集成层 (app/services/skills/)            │  │
│  │  ├── QianwenSkillAdapter                              │  │
│  │  │   ├── qianwen-text (文本生成)                      │  │
│  │  │   ├── qianwen-vision (图像理解)                    │  │
│  │  │   ├── qianwen-image-generation (图像生成)          │  │
│  │  │   └── qianwen-model-selector (模型选择)            │  │
│  │  └── LocalSkillEngine                                 │  │
│  │      ├── xlsx (Excel处理)                             │  │
│  │      ├── pptx (PPT处理)                               │  │
│  │      ├── docx (Word处理)                              │  │
│  │      └── pdf (PDF处理)                                │  │
│  └──────────────────────────────────────────────────────┘  │
│                            │                                │
│  ┌──────────────────────────────────────────────────────┐  │
│  │         LLM推理层 (app/services/llm/)                 │  │
│  │  ├── LMStudioClient (本地模型)                        │  │
│  │  │   └── http://llm-relay.example.com:8000                  │  │
│  │  └── QianwenClient (云端模型)                         │  │
│  │      └── DashScope API                               │  │
│  └──────────────────────────────────────────────────────┘  │
│                            │                                │
│  ┌──────────────────────────────────────────────────────┐  │
│  │         存储层                                         │  │
│  │  ├── 会话历史 (SQLite/MySQL)                          │  │
│  │  ├── 文件存储 (本地磁盘/OSS)                          │  │
│  │  └── 向量索引 (可选：FAISS/Chroma)                    │  │
│  └──────────────────────────────────────────────────────┘  │
└─────────────────────────────────────────────────────────────┘
```

### 2.2 核心模块说明

#### 2.2.1 Agent编排层
- **CodingAgent**：专注于编程任务的智能体
  - 代码分析与审查
  - 代码生成与补全
  - Bug诊断与修复建议
  - 技能路由（自动匹配千问Skills）

- **OfficeAgent**：专注于办公文档的智能体
  - Excel数据分析与报表生成
  - PPT模板填充与设计
  - Word文档生成与格式化
  - PDF内容提取与转换

#### 2.2.2 Skills集成层
- **QianwenSkillAdapter**：对接千问云端Skills
  - `qianwen-text`：通用文本生成与对话
  - `qianwen-vision`：截图/图表理解
  - `qianwen-image-generation`：生成示意图/流程图
  - `qianwen-model-selector`：根据任务自动选择最优模型

- **LocalSkillEngine**：本地Skills执行引擎
  - 复用现有的xlsx/pptx/docx/pdf skills
  - 通过subprocess或API调用skills功能
  - 支持skill热插拔

#### 2.2.3 LLM推理层
- **LMStudioClient**：本地模型推理
  - 连接到llm-relay.example.com的LM Studio负载均衡代理
  - 支持多GPU节点负载均衡
  - 适用于代码生成、常规对话等低延迟场景

- **QianwenClient**：云端模型推理
  - 调用DashScope API（通义千问）
  - 适用于复杂推理、多模态任务
  - 按量付费，弹性扩展

---

## 3. 技术实现方案

### 3.1 目录结构

```
app/
├── routers/
│   └── ai_assistants/
│       ├── __init__.py
│       ├── coding_assistant.py      # 编程助手路由
│       ├── office_assistant.py      # 办公助手路由
│       └── sessions.py              # 会话管理路由
├── services/
│   ├── agents/
│   │   ├── __init__.py
│   │   ├── base_agent.py            # Agent基类
│   │   ├── coding_agent.py          # 编程助手Agent
│   │   └── office_agent.py          # 办公助手Agent
│   ├── skills/
│   │   ├── __init__.py
│   │   ├── qianwen_adapter.py       # 千问Skills适配器
│   │   └── local_engine.py          # 本地Skills引擎
│   ├── llm/
│   │   ├── __init__.py
│   │   ├── lmstudio_client.py       # LM Studio客户端
│   │   └── qianwen_client.py        # 千问客户端
│   └── storage/
│       ├── __init__.py
│       ├── session_store.py         # 会话存储
│       └── file_manager.py          # 文件管理
├── schemas/
│   └── ai_assistant.py              # AI助手相关Pydantic模型
└── core/
    └── config.py                    # 配置项扩展（新增AI相关配置）
```

### 3.2 核心接口设计

#### 3.2.1 编程助手API

```python
POST /api/v1/ai/coding-assistant/chat
- 请求体：
  {
    "session_id": "uuid",
    "message": "帮我优化这段Python代码的性能",
    "code_context": "def func(): ...",
    "language": "python",
    "task_type": "optimization"  # optimization/debug/generate/review
  }
- 响应：
  {
    "reply": "优化建议...",
    "code_suggestion": "优化后的代码",
    "skills_used": ["qianwen-text"],
    "node_id": "node-1"
  }

POST /api/v1/ai/coding-assistant/analyze-file
- 上传代码文件进行批量分析

GET /api/v1/ai/coding-assistant/skills
- 获取可用的编程相关Skills列表
```

#### 3.2.2 办公助手API

```python
POST /api/v1/ai/office-assistant/excel/analyze
- 上传Excel文件，返回数据分析报告

POST /api/v1/ai/office-assistant/excel/generate-chart
- 根据数据生成图表并导出

POST /api/v1/ai/office-assistant/ppt/create
- 根据大纲自动生成PPT

POST /api/v1/ai/office-assistant/word/generate
- 根据模板生成Word文档

POST /api/v1/ai/office-assistant/pdf/extract
- 从PDF提取结构化数据
```

#### 3.2.3 会话管理API

```python
POST /api/v1/ai/sessions
- 创建新会话

GET /api/v1/ai/sessions/{session_id}/history
- 获取会话历史

DELETE /api/v1/ai/sessions/{session_id}
- 删除会话
```

### 3.3 数据模型设计

```python
# app/schemas/ai_assistant.py

from pydantic import BaseModel, Field
from typing import List, Optional
from datetime import datetime
from enum import Enum

class AssistantType(str, Enum):
    CODING = "coding"
    OFFICE = "office"

class TaskType(str, Enum):
    # 编程任务类型
    CODE_GENERATION = "code_generation"
    CODE_REVIEW = "code_review"
    DEBUGGING = "debugging"
    OPTIMIZATION = "optimization"
    
    # 办公任务类型
    EXCEL_ANALYSIS = "excel_analysis"
    PPT_CREATION = "ppt_creation"
    WORD_GENERATION = "word_generation"
    PDF_EXTRACTION = "pdf_extraction"

class ChatMessage(BaseModel):
    role: str  # user/assistant/system
    content: str
    timestamp: datetime = Field(default_factory=datetime.now)
    metadata: Optional[dict] = None

class ChatRequest(BaseModel):
    session_id: Optional[str] = None
    assistant_type: AssistantType
    message: str
    context: Optional[dict] = None  # 附加上下文（如代码片段、文件路径）
    task_type: Optional[TaskType] = None
    stream: bool = False

class ChatResponse(BaseModel):
    session_id: str
    reply: str
    code_suggestion: Optional[str] = None
    file_url: Optional[str] = None  # 生成的文件下载链接
    skills_used: List[str] = []
    model_info: Optional[dict] = None
    timestamp: datetime = Field(default_factory=datetime.now)

class SessionCreate(BaseModel):
    assistant_type: AssistantType
    title: Optional[str] = None

class SessionResponse(BaseModel):
    session_id: str
    assistant_type: AssistantType
    title: str
    created_at: datetime
    last_updated: datetime
    message_count: int
```

### 3.4 配置文件扩展

```python
# app/core/config.py 新增配置项

class Settings(BaseSettings):
    # ... 现有配置 ...
    
    # AI助手配置
    AI_LMSTUDIO_BASE_URL: str = "http://llm-relay.example.com:8000/v1"
    AI_LMSTUDIO_API_KEY: str = "sk-lmstudio-001"
    AI_QIANWEN_API_KEY: str = ""  # 从环境变量读取
    AI_DEFAULT_MODEL: str = "qwen3.8-27b"
    AI_MAX_TOKENS: int = 4096
    AI_TEMPERATURE: float = 0.7
    
    # Skills配置
    AI_SKILLS_DIR: str = "./skills"  # 本地skills存放路径
    AI_ENABLE_QIANWEN_SKILLS: bool = True
    
    # 会话存储配置
    AI_SESSION_DB_PATH: str = "./data/ai_sessions.db"
    AI_MAX_SESSION_HISTORY: int = 50  # 每个会话最大保留消息数
    
    # 文件存储配置
    AI_UPLOAD_DIR: str = "./uploads/ai"
    AI_MAX_FILE_SIZE_MB: int = 50
```

---

## 4. Skills集成方案

### 4.1 千问Skills映射表

| Skill名称 | 用途 | 触发条件 | 调用方式 |
|-----------|------|---------|----------|
| `qianwen-text` | 通用文本生成、代码解释 | 所有对话任务 | API调用 |
| `qianwen-vision` | 截图理解、图表识别 | 用户上传截图 | API调用 |
| `qianwen-image-generation` | 生成流程图、架构图 | 用户要求可视化 | API调用 |
| `qianwen-model-selector` | 自动选择最优模型 | 任务复杂度评估后 | 内部调用 |
| `find-skills` | 发现可用Skills | 用户询问能力范围 | 内部调用 |
| `xlsx` | Excel读写、公式计算 | 上传.xlsx文件 | 本地执行 |
| `pptx` | PPT生成、模板填充 | 上传.pptx或请求创建 | 本地执行 |
| `docx` | Word文档生成 | 上传.docx或请求创建 | 本地执行 |
| `pdf` | PDF解析、合并 | 上传.pdf文件 | 本地执行 |

### 4.2 Skills调用流程

```
用户请求 → Agent接收 → 意图识别 → Skills路由决策
                                    ↓
                    ┌───────────────┴───────────────┐
                    ↓                               ↓
            需要云端Skills?                   本地Skills即可?
                    ↓                               ↓
            QianwenSkillAdapter            LocalSkillEngine
                    ↓                               ↓
            DashScope API                    subprocess调用
                    ↓                               ↓
                结果整合 ←─────────────────────←
                    ↓
            返回给用户
```

### 4.3 本地Skills执行示例

```python
# app/services/skills/local_engine.py

import subprocess
import json
from pathlib import Path

class LocalSkillEngine:
    """本地Skills执行引擎"""
    
    def __init__(self, skills_dir: str = "./skills"):
        self.skills_dir = Path(skills_dir)
    
    def execute_xlsx_skill(self, task: str, file_path: str, params: dict) -> dict:
        """执行Excel相关任务"""
        # 调用xlsx skill脚本
        cmd = [
            "python", 
            str(self.skills_dir / "xlsx" / "run.py"),
            "--task", task,
            "--file", file_path,
            "--params", json.dumps(params)
        ]
        
        result = subprocess.run(cmd, capture_output=True, text=True)
        
        if result.returncode != 0:
            raise Exception(f"xlsx skill执行失败: {result.stderr}")
        
        return json.loads(result.stdout)
    
    def execute_pptx_skill(self, template_path: str, output_path: str, content: dict) -> str:
        """执行PPT生成任务"""
        # 类似实现...
        pass
```

---

## 5. 部署方案

### 5.1 服务器架构

```
llm-relay.example.com
├── LM Studio负载均衡代理 (端口8000)
│   ├── Node-1: GPU主机A (gpu-node-a.example.com:1234)
│   └── Node-2: GPU主机B (gpu-node-b.example.com:1234)
│
└── SMT_WEB FastAPI应用 (端口8001或其他)
    ├── Uvicorn Worker 1
    ├── Uvicorn Worker 2
    └── Background Tasks (异步任务队列)
```

### 5.2 环境变量配置

```bash
# .env 文件新增
AI_LMSTUDIO_BASE_URL=http://llm-relay.example.com:8000/v1
AI_LMSTUDIO_API_KEY=sk-lmstudio-001
AI_QIANWEN_API_KEY=your-dashscope-api-key
AI_SKILLS_DIR=/app/skills
AI_UPLOAD_DIR=/app/uploads/ai
AI_SESSION_DB_PATH=/app/data/ai_sessions.db
```

### 5.3 Docker部署（可选）

```dockerfile
FROM python:3.11-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# 安装skills依赖
RUN pip install openpyxl python-pptx python-docx PyPDF2

COPY . .

EXPOSE 8001

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8001", "--workers", "4"]
```

---

## 6. 开发路线图

### Phase 1: 基础框架搭建（1-2周）
- [ ] 创建目录结构和基础文件
- [ ] 实现LM Studio客户端封装
- [ ] 实现会话管理API
- [ ] 实现基础的Chat接口（无Skills）
- [ ] 前端简易聊天界面

### Phase 2: Skills集成（2-3周）
- [ ] 实现QianwenSkillAdapter
- [ ] 实现LocalSkillEngine
- [ ] 集成xlsx/pptx/docx/pdf skills
- [ ] 实现文件上传和处理流程
- [ ] 测试Skills调用链路

### Phase 3: Agent智能化（2周）
- [ ] 实现CodingAgent核心逻辑
- [ ] 实现OfficeAgent核心逻辑
- [ ] 添加工具调用和ReAct模式
- [ ] 实现意图识别和Skills路由
- [ ] 优化提示词工程

### Phase 4: 优化与完善（1-2周）
- [ ] 添加流式输出支持
- [ ] 实现会话历史持久化
- [ ] 添加速率限制和配额管理
- [ ] 性能测试和优化
- [ ] 编写使用文档和API文档

### Phase 5: 高级功能（可选）
- [ ] 多Agent协作（AutoGen集成）
- [ ] 向量数据库集成（RAG增强）
- [ ] 自定义Skills市场
- [ ] 用户反馈和学习机制

---

## 7. 风险评估与应对

### 7.1 技术风险

| 风险 | 影响 | 概率 | 应对措施 |
|------|------|------|---------|
| LM Studio不稳定 | 高 | 中 | 降级到Qianwen云端；增加健康检查 |
| Skills兼容性问题 | 中 | 中 | 沙箱隔离；版本锁定；回退机制 |
| 并发性能瓶颈 | 高 | 低 | 异步处理；Worker池；限流 |
| 文件安全风险 | 高 | 低 | 文件扫描；沙箱执行；权限控制 |

### 7.2 成本风险

- **LM Studio本地推理**：硬件成本已投入，边际成本低
- **Qianwen云端API**：按Token计费，需设置预算上限和告警
- **存储成本**：会话历史和文件存储，定期清理策略

**应对措施**：
- 优先使用本地模型，仅在必要时调用云端
- 实现Token用量监控和自动熔断
- 设置会话过期自动清理机制

---

## 8. 后续扩展方向

### 8.1 更多垂直领域助手
- 数据分析助手
- 测试用例生成助手
- 文档翻译助手

### 8.2 多模态能力
- 语音交互（集成qianwen-audio-tts）
- 视频生成（集成qianwen-video-generation）
- 实时屏幕共享协作

### 8.3 企业级特性
- 团队协作空间
- 知识库沉淀
- 审计日志和合规性

---

## 9. 参考资料

- [LM Studio API文档](../API.md)
- [LangChain官方文档](https://python.langchain.com/)
- [千问Skills市场](https://skills.sh/)
- [FastAPI最佳实践](https://fastapi.tiangolo.com/)

---

**文档版本**: v1.0  
**创建时间**: 2026-09-01  
**维护者**: AI助手项目组
