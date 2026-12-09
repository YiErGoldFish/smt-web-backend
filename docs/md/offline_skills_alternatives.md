# 离线环境Skills替代方案

## 背景说明

由于服务器部署在离线内网环境（llm-relay.example.com），无法直接访问云端Skills市场（如千问Skills、QianWen CLI等）。本方案提供完全离线的开源替代方案。

---

## 一、核心架构调整

### 原方案（依赖云端）
```
用户 → Agent → QianwenSkillAdapter (云端API) → DashScope
              ↓
         LocalSkillEngine (本地执行)
```

### 新方案（完全离线）
```
用户 → Agent → OfflineSkillRegistry (本地注册表) → OpenSource Skills
              ↓
         CustomTools (自研工具集)
              ↓
         LM Studio (本地推理)
```

---

## 二、开源Agent框架推荐（可离线使用）

### 2.1 轻量级框架（推荐优先）

#### **Option A: LangChain Core + 自定义封装** ⭐⭐⭐⭐⭐
- **GitHub**: https://github.com/langchain-ai/langchain
- **优势**: 
  - 纯Python库，pip安装后可离线运行
  - 组件化设计，可按需引入Tool/Agent/Chain
  - 社区活跃，文档完善
  - 与FastAPI天然兼容
- **离线部署方式**:
  ```bash
  # 在有网机器上下载所有依赖
  pip download langchain langchain-core langchain-community -d ./packages
  
  # 传输到离线服务器后安装
  pip install --no-index --find-links=./packages langchain
  ```
- **适用场景**: 你的项目已有FastAPI基础，只需Agent编排能力

#### **Option B: LlamaIndex** ⭐⭐⭐⭐
- **GitHub**: https://github.com/run-llama/llama_index
- **优势**:
  - RAG能力强，适合知识库检索
  - 支持本地向量数据库（Chroma/FAISS）
  - 内置多种Document Loader
- **离线部署**: 同LangChain方式
- **适用场景**: 需要大量文档检索和知识问答

#### **Option C: 自研轻量级Agent引擎** ⭐⭐⭐⭐⭐
- **无需外部依赖**，基于现有FastAPI架构扩展
- **核心实现**:
  ```python
  # app/services/agents/base_agent.py
  from abc import ABC, abstractmethod
  from typing import List, Dict, Any
  
  class BaseAgent(ABC):
      """轻量级Agent基类"""
      
      def __init__(self, llm_client, tools: List[callable]):
          self.llm_client = llm_client
          self.tools = {tool.__name__: tool for tool in tools}
      
      @abstractmethod
      def execute(self, task: str, context: Dict = None) -> Dict:
          pass
      
      def _route_to_tool(self, intent: str) -> str:
          """简单的意图识别和工具路由"""
          # 基于关键词匹配或LLM判断
          pass
  ```
- **优势**: 完全可控，无额外依赖，易于维护
- **适用场景**: 任务类型相对固定，不需要复杂的ReAct循环

---

### 2.2 多Agent协作框架（可选）

#### **AutoGen** ⭐⭐⭐
- **GitHub**: https://github.com/microsoft/autogen
- **特点**: 微软出品，支持多Agent对话协作
- **缺点**: 依赖较重，离线部署复杂
- **建议**: Phase 3后再考虑引入

#### **CrewAI** ⭐⭐⭐
- **GitHub**: https://github.com/joaomdmoura/crewAI
- **特点**: 轻量级任务编排，语法简洁
- **缺点**: 生态较小，中文文档少
- **建议**: 如果LangChain太重可考虑此方案

---

## 三、开源Skills替代品清单

### 3.1 办公文档处理（完全替代千问Skills）

| 功能 | 开源库 | GitHub | PyPI包 | 成熟度 |
|------|--------|--------|--------|--------|
| **Excel处理** | openpyxl | https://github.com/scanny/openpyxl | `openpyxl` | ⭐⭐⭐⭐⭐ |
| | pandas | https://github.com/pandas-dev/pandas | `pandas` | ⭐⭐⭐⭐⭐ |
| | xlsxwriter | https://github.com/jmcnamara/XlsxWriter | `XlsxWriter` | ⭐⭐⭐⭐⭐ |
| **PPT处理** | python-pptx | https://github.com/scanny/python-pptx | `python-pptx` | ⭐⭐⭐⭐ |
| **Word处理** | python-docx | https://github.com/python-openxml/python-docx | `python-docx` | ⭐⭐⭐⭐⭐ |
| **PDF处理** | PyPDF2 | https://github.com/py-pdf/PyPDF2 | `PyPDF2` | ⭐⭐⭐⭐ |
| | pdfplumber | https://github.com/jsvine/pdfplumber | `pdfplumber` | ⭐⭐⭐⭐ |
| | reportlab | https://github.com/reportlab/reportlab | `reportlab` | ⭐⭐⭐⭐ |

**你已安装的包**（requirements.txt中已有）：
- ✅ `openpyxl==3.1.2` - Excel读写
- 需补充：`python-pptx`, `python-docx`, `PyPDF2`

### 3.2 代码分析与生成

| 功能 | 开源库 | 说明 |
|------|--------|------|
| **代码解析** | ast (内置) | Python AST分析 |
| | tree-sitter | https://github.com/tree-sitter/tree-sitter - 多语言代码解析 |
| **代码格式化** | black | https://github.com/psf/black |
| | autopep8 | https://github.com/hhatto/autopep8 |
| **静态检查** | pylint | https://github.com/pylint-dev/pylint |
| | flake8 | https://github.com/pycqa/flake8 |
| **代码补全** | jedi | https://github.com/davidhalter/jedi - Python智能补全 |

### 3.3 图像与视觉

| 功能 | 开源库 | 说明 |
|------|--------|------|
| **图像处理** | Pillow | https://github.com/python-pillow/Pillow |
| **OCR识别** | pytesseract | https://github.com/madmaze/pytesseract - 需安装Tesseract引擎 |
| | PaddleOCR | https://github.com/PaddlePaddle/PaddleOCR - 百度出品，中文效果好 |
| **图表生成** | matplotlib | https://github.com/matplotlib/matplotlib |
| | plotly | https://github.com/plotly/plotly.py |
| | pyecharts | https://github.com/pyecharts/pyecharts - 百度ECharts封装 |

### 3.4 数据可视化与分析

| 功能 | 开源库 | 说明 |
|------|--------|------|
| **数据分析** | pandas | 数据处理标准库 |
| | numpy | 数值计算 |
| **统计建模** | scipy | https://github.com/scipy/scipy |
| | statsmodels | https://github.com/statsmodels/statsmodels |
| **机器学习** | scikit-learn | https://github.com/scikit-learn/scikit-learn |

---

## 四、自定义Skills实现方案

### 4.1 Skills目录结构

```
app/
├── skills/                      # 新增：本地Skills仓库
│   ├── __init__.py
│   ├── registry.py             # Skills注册中心
│   ├── base_skill.py           # Skill基类
│   │
│   ├── office/                  # 办公助手Skills
│   │   ├── __init__.py
│   │   ├── excel_analyzer.py   # Excel分析Skill
│   │   ├── ppt_generator.py    # PPT生成Skill
│   │   ├── word_formatter.py   # Word格式化Skill
│   │   └── pdf_extractor.py    # PDF提取Skill
│   │
│   ├── coding/                  # 编程助手Skills
│   │   ├── __init__.py
│   │   ├── code_reviewer.py    # 代码审查Skill
│   │   ├── bug_diagnoser.py    # Bug诊断Skill
│   │   ├── test_generator.py   # 测试用例生成Skill
│   │   └── docstring_writer.py # 文档字符串生成Skill
│   │
│   └── utils/                   # 通用工具Skills
│       ├── __init__.py
│       ├── file_converter.py   # 文件格式转换
│       ├── data_cleaner.py     # 数据清洗
│       └── chart_builder.py    # 图表生成
│
└── services/
    └── agents/
        ├── skill_router.py     # Skills路由（新增）
        └── ...
```

### 4.2 Skill基类设计

```python
# app/skills/base_skill.py

from abc import ABC, abstractmethod
from typing import Dict, Any, Optional
from pathlib import Path

class BaseSkill(ABC):
    """Skill基类 - 所有Skills必须继承此类"""
    
    # Skill元数据
    name: str = ""
    description: str = ""
    version: str = "1.0.0"
    author: str = ""
    
    # 依赖检查
    required_packages: list = []
    
    def __init__(self):
        self._check_dependencies()
    
    def _check_dependencies(self):
        """检查依赖包是否安装"""
        import importlib
        missing = []
        for pkg in self.required_packages:
            try:
                importlib.import_module(pkg)
            except ImportError:
                missing.append(pkg)
        
        if missing:
            raise ImportError(
                f"Skill '{self.name}' requires: {', '.join(missing)}. "
                f"Install with: pip install {' '.join(missing)}"
            )
    
    @abstractmethod
    def execute(self, **kwargs) -> Dict[str, Any]:
        """执行Skill的核心逻辑
        
        Returns:
            {
                "success": bool,
                "result": Any,
                "error": Optional[str],
                "metadata": Optional[dict]
            }
        """
        pass
    
    def validate_input(self, **kwargs) -> bool:
        """验证输入参数"""
        return True
    
    def get_schema(self) -> Dict:
        """返回Skill的输入输出schema（用于自动路由）"""
        return {
            "name": self.name,
            "description": self.description,
            "input_params": {},
            "output_format": {}
        }
```

### 4.3 Excel分析Skill示例

```python
# app/skills/office/excel_analyzer.py

import pandas as pd
from pathlib import Path
from typing import Dict, Any
from app.skills.base_skill import BaseSkill

class ExcelAnalyzerSkill(BaseSkill):
    """Excel数据分析Skill"""
    
    name = "excel_analyzer"
    description = "分析Excel文件，生成数据统计、缺失值报告、可视化建议"
    version = "1.0.0"
    author = "SMT Team"
    required_packages = ["pandas", "openpyxl"]
    
    def execute(self, file_path: str, analysis_type: str = "full") -> Dict[str, Any]:
        """执行Excel分析
        
        Args:
            file_path: Excel文件路径
            analysis_type: 分析类型 (summary/missing/correlation/full)
        
        Returns:
            分析报告字典
        """
        try:
            # 读取Excel
            df = pd.read_excel(file_path, engine='openpyxl')
            
            result = {
                "success": True,
                "result": {},
                "metadata": {
                    "rows": len(df),
                    "columns": len(df.columns),
                    "column_names": list(df.columns)
                }
            }
            
            if analysis_type in ["summary", "full"]:
                result["result"]["summary"] = {
                    "numeric_stats": df.describe().to_dict(),
                    "data_types": df.dtypes.astype(str).to_dict()
                }
            
            if analysis_type in ["missing", "full"]:
                missing = df.isnull().sum()
                result["result"]["missing_values"] = {
                    col: int(count) for col, count in missing.items() if count > 0
                }
            
            if analysis_type in ["correlation", "full"]:
                numeric_cols = df.select_dtypes(include=['number']).columns
                if len(numeric_cols) > 1:
                    corr = df[numeric_cols].corr()
                    result["result"]["correlations"] = corr.to_dict()
            
            # 生成可视化建议
            result["result"]["visualization_suggestions"] = self._suggest_charts(df)
            
            return result
            
        except Exception as e:
            return {
                "success": False,
                "error": str(e),
                "result": None
            }
    
    def _suggest_charts(self, df: pd.DataFrame) -> list:
        """根据数据类型推荐图表"""
        suggestions = []
        numeric_cols = df.select_dtypes(include=['number']).columns
        
        if len(numeric_cols) >= 2:
            suggestions.append({
                "type": "scatter",
                "reason": f"发现{len(numeric_cols)}个数值列，适合散点图分析相关性"
            })
        
        if len(numeric_cols) >= 1:
            suggestions.append({
                "type": "histogram",
                "reason": "数值列适合直方图查看分布"
            })
        
        categorical_cols = df.select_dtypes(include=['object']).columns
        if len(categorical_cols) >= 1:
            suggestions.append({
                "type": "bar",
                "reason": f"发现{len(categorical_cols)}个分类列，适合柱状图"
            })
        
        return suggestions
```

### 4.4 Skills注册中心

```python
# app/skills/registry.py

from typing import Dict, Type, List
from app.skills.base_skill import BaseSkill
import importlib
import inspect

class SkillRegistry:
    """Skills注册中心 - 自动发现和注册Skills"""
    
    def __init__(self):
        self._skills: Dict[str, BaseSkill] = {}
        self._skill_classes: Dict[str, Type[BaseSkill]] = {}
    
    def register(self, skill_class: Type[BaseSkill]):
        """注册一个Skill类"""
        if not issubclass(skill_class, BaseSkill):
            raise ValueError(f"{skill_class} must inherit from BaseSkill")
        
        instance = skill_class()
        self._skills[instance.name] = instance
        self._skill_classes[instance.name] = skill_class
    
    def auto_discover(self, package_path: str = "app.skills"):
        """自动发现并注册指定包下的所有Skills"""
        import pkgutil
        
        package = importlib.import_module(package_path)
        for importer, modname, ispkg in pkgutil.walk_packages(
            package.__path__, 
            package.__name__ + ".",
            lambda x: not x.name.startswith('_')
        ):
            try:
                module = importlib.import_module(modname)
                # 查找模块中继承BaseSkill的类
                for name, obj in inspect.getmembers(module, inspect.isclass):
                    if (issubclass(obj, BaseSkill) and 
                        obj is not BaseSkill and
                        hasattr(obj, 'name')):
                        self.register(obj)
            except Exception as e:
                print(f"Warning: Failed to load skill from {modname}: {e}")
    
    def get_skill(self, name: str) -> BaseSkill:
        """获取指定名称的Skill实例"""
        if name not in self._skills:
            raise KeyError(f"Skill '{name}' not found. Available: {list(self._skills.keys())}")
        return self._skills[name]
    
    def list_skills(self) -> List[Dict]:
        """列出所有已注册的Skills"""
        return [
            {
                "name": skill.name,
                "description": skill.description,
                "version": skill.version,
                "author": skill.author
            }
            for skill in self._skills.values()
        ]
    
    def search_skills(self, query: str) -> List[Dict]:
        """搜索Skills（基于名称和描述）"""
        query_lower = query.lower()
        results = []
        for skill in self._skills.values():
            if (query_lower in skill.name.lower() or 
                query_lower in skill.description.lower()):
                results.append({
                    "name": skill.name,
                    "description": skill.description,
                    "version": skill.version
                })
        return results

# 全局单例
skill_registry = SkillRegistry()
```

### 4.5 Skills路由集成到Agent

```python
# app/services/agents/skill_router.py

from app.skills.registry import skill_registry
from typing import Dict, Any, List

class SkillRouter:
    """Skills路由器 - 根据用户意图自动选择合适的Skill"""
    
    def __init__(self):
        self.registry = skill_registry
        # 初始化时自动发现所有Skills
        self.registry.auto_discover("app.skills.office")
        self.registry.auto_discover("app.skills.coding")
    
    def route(self, user_intent: str, context: Dict = None) -> Dict[str, Any]:
        """根据用户意图路由到合适的Skill
        
        Args:
            user_intent: 用户意图描述（可由LLM提取）
            context: 上下文信息（如文件路径、参数等）
        
        Returns:
            Skill执行结果
        """
        # 1. 搜索匹配的Skills
        matched_skills = self.registry.search_skills(user_intent)
        
        if not matched_skills:
            return {
                "success": False,
                "error": f"No skill found for intent: {user_intent}",
                "suggestion": "请尝试更具体的描述，或使用以下可用Skills：" + 
                             str([s['name'] for s in self.registry.list_skills()])
            }
        
        # 2. 选择最匹配的Skill（简单策略：取第一个）
        # TODO: 可以用LLM做更智能的选择
        best_skill_name = matched_skills[0]['name']
        skill = self.registry.get_skill(best_skill_name)
        
        # 3. 执行Skill
        try:
            result = skill.execute(**context)
            return {
                "skill_used": best_skill_name,
                **result
            }
        except Exception as e:
            return {
                "success": False,
                "error": f"Skill execution failed: {str(e)}",
                "skill_used": best_skill_name
            }
```

---

## 五、完整的技术栈清单（离线版）

### 5.1 必需依赖包

```txt
# requirements_ai_assistant.txt - AI助手专用依赖

# Agent框架（三选一）
langchain>=0.1.0
langchain-core>=0.1.0
langchain-community>=0.0.10

# 或者使用LlamaIndex
# llama-index>=0.9.0

# 办公文档处理
openpyxl==3.1.2          # 已有
python-pptx>=0.6.21      # 需新增
python-docx>=0.8.11      # 需新增
PyPDF2>=3.0.0            # 需新增
pdfplumber>=0.9.0        # 需新增

# 数据分析与可视化
pandas>=2.0.0
numpy>=1.24.0
matplotlib>=3.7.0
plotly>=5.15.0

# 代码处理
black>=23.0.0
pylint>=2.17.0
jedi>=0.18.0

# OCR（可选，需系统安装Tesseract）
pytesseract>=0.3.10
Pillow>=10.0.0

# 向量数据库（如需RAG）
chromadb>=0.4.0
# 或
faiss-cpu>=1.7.0

# 其他工具
python-multipart>=0.0.5  # 文件上传
aiofiles>=23.0.0         # 异步文件操作
```

### 5.2 系统级依赖（离线预装）

```bash
# Tesseract OCR引擎（如需OCR功能）
# Ubuntu/Debian:
sudo apt-get install tesseract-ocr tesseract-ocr-chi-sim

# CentOS/RHEL:
sudo yum install tesseract

# Windows: 下载安装包 https://github.com/UB-Mannheim/tesseract/wiki
```

---

## 六、迁移路线图

### Phase 1: 基础框架（1周）
- [ ] 实现`BaseSkill`基类
- [ ] 实现`SkillRegistry`注册中心
- [ ] 创建Skills目录结构
- [ ] 编写第一个示例Skill（ExcelAnalyzer）

### Phase 2: 办公助手Skills（2周）
- [ ] Excel分析Skill（数据统计、缺失值、可视化建议）
- [ ] PPT生成Skill（模板填充、图表插入）
- [ ] Word生成Skill（文档格式化、批量生成）
- [ ] PDF提取Skill（文本提取、表格识别）

### Phase 3: 编程助手Skills（2周）
- [ ] 代码审查Skill（风格检查、复杂度分析）
- [ ] Bug诊断Skill（错误日志分析、修复建议）
- [ ] 测试生成Skill（单元测试自动生成）
- [ ] 文档生成Skill（docstring自动补全）

### Phase 4: 智能路由与优化（1周）
- [ ] 实现SkillRouter意图识别
- [ ] 添加Skills组合调用链
- [ ] 性能优化和缓存机制

---

## 七、与原有规划的对比

| 维度 | 原方案（云端Skills） | 新方案（离线开源） |
|------|---------------------|-------------------|
| **依赖** | 千问API、DashScope | 纯开源库，无云端依赖 |
| **成本** | 按Token计费 | 一次性硬件投入 |
| **延迟** | 网络延迟50-200ms | 本地执行<10ms |
| **隐私** | 数据出内网 | 完全内网闭环 |
| **稳定性** | 依赖外网可用性 | 完全自主可控 |
| **扩展性** | 受限于Skills市场 | 自由开发定制Skills |
| **维护成本** | 低（官方维护） | 中（需自行维护） |
| **功能丰富度** | 高（官方持续更新） | 中（需逐步积累） |

**结论**: 离线方案虽然初期开发成本略高，但长期来看更适合内网环境，且完全自主可控。

---

## 八、推荐的最终技术选型

### 核心架构
- **Agent框架**: LangChain Core（轻量级引入）+ 自研封装
- **LLM推理**: LM Studio本地模型（主）+ 备用方案
- **Skills体系**: 自研Skills注册中心 + 开源库封装

### 关键开源库
- **办公处理**: openpyxl, python-pptx, python-docx, PyPDF2
- **数据分析**: pandas, numpy, matplotlib
- **代码处理**: ast, black, pylint, jedi
- **向量检索**: ChromaDB（如需RAG）

### 为什么不选重型框架？
- AutoGen/CrewAI对于你的场景过于复杂
- 你的任务类型相对固定（编程+办公），不需要通用的多Agent协作
- 自研轻量级方案更易维护和调试

---

**下一步行动**:
1. 确认是否需要我帮你搭建基础的Skills框架代码
2. 确定Phase 1要实现的第一个Skill（建议从ExcelAnalyzer开始）
3. 补充requirements.txt中的新依赖包
