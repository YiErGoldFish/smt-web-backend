# AI助手Agent系统详细设计方案

## 一、系统定位与目标

### 1.1 核心定位
为SMT智慧数据平台构建**两个专业化AI助手**：
- **编程助手**：辅助内部开发人员快速完成代码编写、调试、重构
- **办公助手**：帮助业务人员自动化处理Excel/PPT/Word等办公文档

### 1.2 设计原则
1. **完全离线**：不依赖任何云端API，所有能力本地化
2. **轻量级**：避免重型框架，保持与现有FastAPI架构一致
3. **可扩展**：Skills可插拔，新能力易于添加
4. **安全可控**：内网闭环，文件操作沙箱隔离
5. **实用优先**：先解决80%常见场景，再逐步完善

---

## 二、技术选型深度分析

### 2.1 Agent框架对比

#### 方案A：LangChain Core（推荐⭐⭐⭐⭐⭐）

**优势**：
```python
# 1. 成熟的Tool调用机制
from langchain_core.tools import tool

@tool
def analyze_excel(file_path: str) -> str:
    """分析Excel文件并生成报告"""
    df = pd.read_excel(file_path)
    return f"共{len(df)}行数据，缺失值：{df.isnull().sum().to_dict()}"

# 2. 内置Agent执行器
from langchain.agents import create_react_agent, AgentExecutor
agent = create_react_agent(llm, [analyze_excel], prompt_template)
executor = AgentExecutor(agent=agent, tools=[analyze_excel])

# 3. 丰富的文档和社区支持
```

**劣势**：
- 需要引入额外依赖（约50MB）
- 学习曲线较陡
- 部分功能过于复杂（对你的场景来说）

**适用性评分**：9/10

---

#### 方案B：LlamaIndex（备选⭐⭐⭐⭐）

**优势**：
- RAG能力强（如果你的知识库很大）
- 内置多种Document Loader
- 向量检索优化好

**劣势**：
- 侧重文档问答，不太适合工具调用
- 依赖较重（chromadb/faiss等）

**适用性评分**：7/10

---

#### 方案C：自研轻量级Agent引擎（强烈推荐⭐⭐⭐⭐⭐）

**核心思想**：基于现有架构扩展，实现最简可用的Agent

```python
# app/services/agents/base_agent.py

class SimpleAgent:
    """轻量级Agent引擎"""
    
    def __init__(self, llm_client, skills_registry):
        self.llm = llm_client
        self.skills = skills_registry
    
    async def execute(self, user_message: str, context: dict = None) -> dict:
        """
        执行Agent任务
        
        流程：
        1. LLM理解用户意图
        2. 匹配最合适的Skill
        3. 调用Skill执行
        4. 整合结果返回
        """
        # Step 1: 意图识别
        intent = await self._recognize_intent(user_message)
        
        # Step 2: Skill路由
        skill_name = self._route_to_skill(intent)
        
        # Step 3: 执行Skill
        skill = self.skills.get_skill(skill_name)
        result = skill.execute(**context)
        
        # Step 4: 结果整合
        response = await self._format_response(result, intent)
        
        return response
    
    async def _recognize_intent(self, message: str) -> dict:
        """使用LLM识别用户意图"""
        prompt = f"""
        分析以下用户请求的意图：
        用户消息：{message}
        
        请返回JSON格式：
        {{
            "task_type": "excel_analysis|code_review|ppt_generation|...",
            "parameters": {{...}},
            "confidence": 0.9
        }}
        """
        
        response = await self.llm.chat(prompt)
        return json.loads(response)
    
    def _route_to_skill(self, intent: dict) -> str:
        """根据意图路由到Skill"""
        task_type = intent["task_type"]
        
        # 简单的映射表
        routing_map = {
            "excel_analysis": "excel_analyzer",
            "excel_chart": "chart_builder",
            "code_review": "code_reviewer",
            "ppt_generation": "ppt_generator",
            # ... 更多映射
        }
        
        return routing_map.get(task_type, "general_chat")
```

**优势**：
- ✅ 零额外依赖
- ✅ 完全可控，易调试
- ✅ 与现有架构无缝集成
- ✅ 性能更好（无框架开销）

**劣势**：
- ❌ 需要自己实现ReAct循环（如果需要）
- ❌ 没有现成的Tool调用协议

**适用性评分**：10/10（针对你的场景）

---

### 2.2 最终推荐架构

```
┌─────────────────────────────────────────────┐
│         FastAPI Router Layer                │
│  /api/v1/ai/coding-assistant/chat           │
│  /api/v1/ai/office-assistant/chat           │
└──────────────────┬──────────────────────────┘
                   │
                   ▼
┌─────────────────────────────────────────────┐
│      Agent Orchestrator (自研)              │
│                                             │
│  ┌──────────────┐   ┌──────────────┐       │
│  │ IntentParser │ → │ SkillRouter  │       │
│  │ (LLM驱动)     │   │ (规则+LLM)   │       │
│  └──────────────┘   └──────┬───────┘       │
│                            │                │
│                    ┌───────▼────────┐       │
│                    │ SkillsRegistry │       │
│                    └───────┬────────┘       │
└────────────────────────────┼────────────────┘
                             │
              ┌──────────────┴──────────────┐
              │                             │
              ▼                             ▼
    ┌─────────────────┐          ┌─────────────────┐
    │ Coding Skills   │          │ Office Skills   │
    │                 │          │                 │
    │ - code_reviewer │          │ - excel_analyzer│
    │ - bug_diagnoser │          │ - ppt_generator │
    │ - test_gen      │          │ - word_formatter│
    │ - docstring     │          │ - pdf_extractor │
    └─────────────────┘          └─────────────────┘
              │                             │
              └──────────────┬──────────────┘
                             │
                             ▼
                  ┌─────────────────────┐
                  │  LLM Inference      │
                  │  (LM Studio Local)  │
                  │  http://llm-relay   │
                  └─────────────────────┘
```

---

## 三、核心模块详细设计

### 3.1 Skills注册中心（核心基础设施）

#### 目录结构
```
app/skills/
├── __init__.py
├── registry.py              # Skills注册中心
├── base_skill.py            # Skill基类
├── decorators.py            # Skill装饰器
│
├── office/                  # 办公助手Skills
│   ├── __init__.py
│   ├── excel_analyzer.py
│   ├── excel_chart_builder.py
│   ├── ppt_generator.py
│   ├── word_formatter.py
│   └── pdf_extractor.py
│
├── coding/                  # 编程助手Skills
│   ├── __init__.py
│   ├── code_reviewer.py
│   ├── bug_diagnoser.py
│   ├── test_case_generator.py
│   ├── docstring_writer.py
│   └── code_optimizer.py
│
└── utils/                   # 通用工具Skills
    ├── __init__.py
    ├── file_converter.py
    ├── data_cleaner.py
    └── text_summarizer.py
```

#### Skill基类设计

```python
# app/skills/base_skill.py

from abc import ABC, abstractmethod
from typing import Dict, Any, List, Optional
from pydantic import BaseModel, Field
import inspect

class SkillInput(BaseModel):
    """Skill输入参数基类"""
    pass

class SkillOutput(BaseModel):
    """Skill输出结果基类"""
    success: bool = True
    result: Any = None
    error: Optional[str] = None
    metadata: Dict = Field(default_factory=dict)

class BaseSkill(ABC):
    """
    Skill基类 - 所有Skills必须继承此类
    
    设计要点：
    1. 声明式元数据（name/description/version）
    2. 类型安全的输入输出（Pydantic模型）
    3. 自动依赖检查
    4. 统一的执行接口
    """
    
    # ========== 元数据（子类必须覆盖）==========
    name: str = ""
    description: str = ""
    version: str = "1.0.0"
    author: str = ""
    category: str = ""  # office/coding/utils
    
    # ========== 依赖声明 ==========
    required_packages: List[str] = []
    required_config: Dict[str, str] = {}  # {配置键: 说明}
    
    # ========== 输入输出Schema ==========
    input_schema: type[SkillInput] = SkillInput
    output_schema: type[SkillOutput] = SkillOutput
    
    def __init__(self):
        self._validate_metadata()
        self._check_dependencies()
    
    def _validate_metadata(self):
        """验证元数据完整性"""
        if not self.name:
            raise ValueError(f"Skill must have a name: {self.__class__.__name__}")
        if not self.description:
            raise ValueError(f"Skill must have a description: {self.name}")
    
    def _check_dependencies(self):
        """检查依赖包是否安装"""
        import importlib
        missing = []
        for pkg in self.required_packages:
            try:
                importlib.import_module(pkg.replace('-', '_'))
            except ImportError:
                missing.append(pkg)
        
        if missing:
            raise ImportError(
                f"Skill '{self.name}' requires: {', '.join(missing)}. "
                f"Install with: pip install {' '.join(missing)}"
            )
    
    @abstractmethod
    async def execute(self, **kwargs) -> SkillOutput:
        """
        执行Skill的核心逻辑（异步）
        
        Args:
            **kwargs: 输入参数（应符合input_schema定义）
        
        Returns:
            SkillOutput: 执行结果
        
        Example:
            >>> skill = ExcelAnalyzerSkill()
            >>> result = await skill.execute(file_path="data.xlsx")
            >>> print(result.result)
        """
        pass
    
    def get_info(self) -> Dict:
        """获取Skill信息（用于自动发现和文档生成）"""
        return {
            "name": self.name,
            "description": self.description,
            "version": self.version,
            "author": self.author,
            "category": self.category,
            "input_params": self._get_input_schema(),
            "output_format": self._get_output_schema(),
        }
    
    def _get_input_schema(self) -> Dict:
        """获取输入参数Schema"""
        if self.input_schema == SkillInput:
            return {}
        return self.input_schema.schema()
    
    def _get_output_schema(self) -> Dict:
        """获取输出格式Schema"""
        return self.output_schema.schema()
    
    def validate_input(self, **kwargs) -> tuple[bool, str]:
        """
        验证输入参数
        
        Returns:
            (is_valid, error_message)
        """
        try:
            if self.input_schema != SkillInput:
                self.input_schema(**kwargs)
            return True, ""
        except Exception as e:
            return False, str(e)
```

#### Skills注册中心实现

```python
# app/skills/registry.py

from typing import Dict, Type, List, Optional
from app.skills.base_skill import BaseSkill
import importlib
import pkgutil
import inspect
from app.core.logging import logger

class SkillsRegistry:
    """
    Skills注册中心
    
    功能：
    1. 自动发现并注册Skills
    2. 按名称/分类/关键词搜索Skills
    3. 获取Skill实例
    4. 提供Skills元数据查询
    """
    
    def __init__(self):
        self._skills: Dict[str, BaseSkill] = {}
        self._skill_classes: Dict[str, Type[BaseSkill]] = {}
        self._initialized = False
    
    def register(self, skill_class: Type[BaseSkill]):
        """注册一个Skill类"""
        if not issubclass(skill_class, BaseSkill):
            raise ValueError(f"{skill_class} must inherit from BaseSkill")
        
        instance = skill_class()
        name = instance.name
        
        if name in self._skills:
            logger.warning(f"Skill '{name}' already registered, overwriting")
        
        self._skills[name] = instance
        self._skill_classes[name] = skill_class
        logger.info(f"Registered skill: {name} ({instance.category})")
    
    def auto_discover(self, package_paths: List[str] = None):
        """
        自动发现并注册指定包下的所有Skills
        
        Args:
            package_paths: 包路径列表，如 ["app.skills.office", "app.skills.coding"]
        """
        if self._initialized:
            logger.warning("Skills already discovered, skipping")
            return
        
        if not package_paths:
            package_paths = [
                "app.skills.office",
                "app.skills.coding",
                "app.skills.utils",
            ]
        
        for package_path in package_paths:
            try:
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
                                hasattr(obj, 'name') and
                                obj.name):  # 确保有name属性
                                
                                self.register(obj)
                    
                    except Exception as e:
                        logger.error(f"Failed to load skill from {modname}: {e}")
            
            except Exception as e:
                logger.error(f"Failed to discover skills from {package_path}: {e}")
        
        self._initialized = True
        logger.info(f"Auto-discovered {len(self._skills)} skills")
    
    def get_skill(self, name: str) -> Optional[BaseSkill]:
        """获取指定名称的Skill实例"""
        return self._skills.get(name)
    
    def list_skills(self, category: str = None) -> List[Dict]:
        """
        列出所有已注册的Skills
        
        Args:
            category: 可选，按分类过滤
        
        Returns:
            Skills信息列表
        """
        skills = []
        for skill in self._skills.values():
            if category and skill.category != category:
                continue
            skills.append(skill.get_info())
        
        return sorted(skills, key=lambda x: x["name"])
    
    def search_skills(self, query: str) -> List[Dict]:
        """
        搜索Skills（基于名称、描述、分类）
        
        Args:
            query: 搜索关键词
        
        Returns:
            匹配的Skills列表（按相关度排序）
        """
        query_lower = query.lower()
        results = []
        
        for skill in self._skills.values():
            score = 0
            
            # 名称匹配（权重最高）
            if query_lower in skill.name.lower():
                score += 10
            
            # 描述匹配
            if query_lower in skill.description.lower():
                score += 5
            
            # 分类匹配
            if query_lower in skill.category.lower():
                score += 3
            
            if score > 0:
                info = skill.get_info()
                info["relevance_score"] = score
                results.append(info)
        
        # 按相关度降序排序
        return sorted(results, key=lambda x: x["relevance_score"], reverse=True)
    
    def get_skills_by_category(self) -> Dict[str, List[Dict]]:
        """按分类组织Skills"""
        categories = {}
        for skill in self._skills.values():
            cat = skill.category
            if cat not in categories:
                categories[cat] = []
            categories[cat].append(skill.get_info())
        
        return categories


# 全局单例
skills_registry = SkillsRegistry()
```

---

### 3.2 示例Skill实现

#### Excel分析Skill

```python
# app/skills/office/excel_analyzer.py

import pandas as pd
from pathlib import Path
from typing import Dict, Any
from app.skills.base_skill import BaseSkill, SkillInput, SkillOutput
from pydantic import Field

class ExcelAnalyzerInput(SkillInput):
    """Excel分析器输入"""
    file_path: str = Field(..., description="Excel文件路径")
    analysis_type: str = Field(
        default="full",
        description="分析类型: summary/missing/correlation/full"
    )
    sheet_name: str = Field(
        default=None,
        description="工作表名称（默认第一个）"
    )

class ExcelAnalyzerOutput(SkillOutput):
    """Excel分析器输出"""
    row_count: int = 0
    column_count: int = 0
    column_names: list = []
    summary: Dict = {}
    missing_values: Dict = {}
    correlations: Dict = {}
    visualization_suggestions: list = []

class ExcelAnalyzerSkill(BaseSkill):
    """Excel数据分析Skill"""
    
    name = "excel_analyzer"
    description = "分析Excel文件，生成数据统计、缺失值报告、相关性分析和可视化建议"
    version = "1.0.0"
    author = "SMT Team"
    category = "office"
    
    required_packages = ["pandas", "openpyxl"]
    
    input_schema = ExcelAnalyzerInput
    output_schema = ExcelAnalyzerOutput
    
    async def execute(self, **kwargs) -> ExcelAnalyzerOutput:
        """执行Excel分析"""
        try:
            # 验证输入
            input_data = ExcelAnalyzerInput(**kwargs)
            
            # 读取Excel
            file_path = Path(input_data.file_path)
            if not file_path.exists():
                return ExcelAnalyzerOutput(
                    success=False,
                    error=f"文件不存在: {file_path}"
                )
            
            df = pd.read_excel(
                file_path,
                sheet_name=input_data.sheet_name,
                engine='openpyxl'
            )
            
            output = ExcelAnalyzerOutput(
                row_count=len(df),
                column_count=len(df.columns),
                column_names=list(df.columns)
            )
            
            # 基础统计
            if input_data.analysis_type in ["summary", "full"]:
                numeric_cols = df.select_dtypes(include=['number']).columns
                if len(numeric_cols) > 0:
                    output.summary = df[numeric_cols].describe().to_dict()
            
            # 缺失值分析
            if input_data.analysis_type in ["missing", "full"]:
                missing = df.isnull().sum()
                output.missing_values = {
                    col: int(count) 
                    for col, count in missing.items() 
                    if count > 0
                }
            
            # 相关性分析
            if input_data.analysis_type in ["correlation", "full"]:
                numeric_cols = df.select_dtypes(include=['number']).columns
                if len(numeric_cols) > 1:
                    corr = df[numeric_cols].corr()
                    output.correlations = corr.to_dict()
            
            # 可视化建议
            output.visualization_suggestions = self._suggest_charts(df)
            
            return output
            
        except Exception as e:
            return ExcelAnalyzerOutput(
                success=False,
                error=f"分析失败: {str(e)}"
            )
    
    def _suggest_charts(self, df: pd.DataFrame) -> list:
        """根据数据类型推荐图表"""
        suggestions = []
        numeric_cols = df.select_dtypes(include=['number']).columns
        categorical_cols = df.select_dtypes(include=['object']).columns
        
        if len(numeric_cols) >= 2:
            suggestions.append({
                "type": "scatter",
                "title": "散点图",
                "reason": f"发现{len(numeric_cols)}个数值列，适合分析变量间关系",
                "x_axis": numeric_cols[0],
                "y_axis": numeric_cols[1]
            })
        
        if len(numeric_cols) >= 1:
            suggestions.append({
                "type": "histogram",
                "title": "直方图",
                "reason": "数值列适合查看数据分布",
                "column": numeric_cols[0]
            })
        
        if len(categorical_cols) >= 1:
            suggestions.append({
                "type": "bar",
                "title": "柱状图",
                "reason": f"发现{len(categorical_cols)}个分类列，适合对比各类别数量",
                "column": categorical_cols[0]
            })
        
        if len(numeric_cols) >= 1 and len(categorical_cols) >= 1:
            suggestions.append({
                "type": "boxplot",
                "title": "箱线图",
                "reason": "适合分析不同类别下数值变量的分布",
                "x_column": categorical_cols[0],
                "y_column": numeric_cols[0]
            })
        
        return suggestions
```

#### 代码审查Skill

```python
# app/skills/coding/code_reviewer.py

import ast
import subprocess
from pathlib import Path
from typing import List, Dict
from app.skills.base_skill import BaseSkill, SkillInput, SkillOutput
from pydantic import Field

class CodeReviewerInput(SkillInput):
    """代码审查器输入"""
    file_path: str = Field(..., description="Python文件路径")
    check_style: bool = Field(default=True, description="是否检查代码风格")
    check_complexity: bool = Field(default=True, description="是否检查复杂度")
    check_security: bool = Field(default=False, description="是否检查安全问题")

class CodeReviewerOutput(SkillOutput):
    """代码审查器输出"""
    issues: List[Dict] = []
    style_warnings: List[Dict] = []
    complexity_report: Dict = {}
    security_issues: List[Dict] = []
    suggestions: List[str] = []

class CodeReviewerSkill(BaseSkill):
    """Python代码审查Skill"""
    
    name = "code_reviewer"
    description = "审查Python代码质量，检查风格、复杂度、潜在bug和安全问题"
    version = "1.0.0"
    author = "SMT Team"
    category = "coding"
    
    required_packages = ["pylint", "black"]
    
    input_schema = CodeReviewerInput
    output_schema = CodeReviewerOutput
    
    async def execute(self, **kwargs) -> CodeReviewerOutput:
        """执行代码审查"""
        try:
            input_data = CodeReviewerInput(**kwargs)
            file_path = Path(input_data.file_path)
            
            if not file_path.exists():
                return CodeReviewerOutput(
                    success=False,
                    error=f"文件不存在: {file_path}"
                )
            
            if file_path.suffix != '.py':
                return CodeReviewerOutput(
                    success=False,
                    error="仅支持Python文件"
                )
            
            output = CodeReviewerOutput()
            
            # 1. 语法检查
            syntax_issues = self._check_syntax(file_path)
            output.issues.extend(syntax_issues)
            
            # 2. 代码风格检查
            if input_data.check_style:
                style_warnings = self._check_style(file_path)
                output.style_warnings = style_warnings
            
            # 3. 复杂度分析
            if input_data.check_complexity:
                complexity_report = self._analyze_complexity(file_path)
                output.complexity_report = complexity_report
            
            # 4. 安全检查（可选）
            if input_data.check_security:
                security_issues = self._check_security(file_path)
                output.security_issues = security_issues
            
            # 5. 生成改进建议
            output.suggestions = self._generate_suggestions(output)
            
            # 计算总体评分
            total_issues = (
                len(output.issues) + 
                len(output.style_warnings) + 
                len(output.security_issues)
            )
            
            if total_issues == 0:
                output.metadata["quality_score"] = "A"
            elif total_issues < 5:
                output.metadata["quality_score"] = "B"
            elif total_issues < 10:
                output.metadata["quality_score"] = "C"
            else:
                output.metadata["quality_score"] = "D"
            
            return output
            
        except Exception as e:
            return CodeReviewerOutput(
                success=False,
                error=f"代码审查失败: {str(e)}"
            )
    
    def _check_syntax(self, file_path: Path) -> List[Dict]:
        """检查Python语法"""
        issues = []
        try:
            with open(file_path, 'r', encoding='utf-8') as f:
                code = f.read()
            ast.parse(code)
        except SyntaxError as e:
            issues.append({
                "type": "syntax_error",
                "severity": "error",
                "line": e.lineno,
                "message": str(e)
            })
        
        return issues
    
    def _check_style(self, file_path: Path) -> List[Dict]:
        """使用pylint检查代码风格"""
        warnings = []
        try:
            result = subprocess.run(
                ["pylint", str(file_path), "--disable=all", "--enable=C,R,W,E"],
                capture_output=True,
                text=True,
                timeout=30
            )
            
            # 解析pylint输出（简化版）
            for line in result.stdout.split('\n'):
                if ':' in line and any(level in line for level in ['C:', 'R:', 'W:', 'E:']):
                    parts = line.split(':')
                    if len(parts) >= 3:
                        warnings.append({
                            "line": int(parts[1]),
                            "message": ':'.join(parts[2:]).strip(),
                            "raw": line
                        })
        
        except Exception as e:
            warnings.append({
                "message": f"pylint检查失败: {str(e)}"
            })
        
        return warnings
    
    def _analyze_complexity(self, file_path: Path) -> Dict:
        """分析代码复杂度"""
        report = {
            "functions": [],
            "avg_complexity": 0,
            "max_complexity": 0
        }
        
        try:
            with open(file_path, 'r', encoding='utf-8') as f:
                code = f.read()
            
            tree = ast.parse(code)
            
            for node in ast.walk(tree):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    complexity = self._calculate_complexity(node)
                    report["functions"].append({
                        "name": node.name,
                        "line": node.lineno,
                        "complexity": complexity
                    })
                    
                    if complexity > report["max_complexity"]:
                        report["max_complexity"] = complexity
            
            if report["functions"]:
                complexities = [f["complexity"] for f in report["functions"]]
                report["avg_complexity"] = sum(complexities) / len(complexities)
        
        except Exception as e:
            report["error"] = str(e)
        
        return report
    
    def _calculate_complexity(self, node: ast.AST) -> int:
        """计算圈复杂度"""
        complexity = 1
        
        for child in ast.walk(node):
            if isinstance(child, (
                ast.If, ast.While, ast.For,
                ast.ExceptHandler, ast.With,
                ast.BoolOp
            )):
                complexity += 1
        
        return complexity
    
    def _check_security(self, file_path: Path) -> List[Dict]:
        """检查常见安全问题"""
        issues = []
        
        with open(file_path, 'r', encoding='utf-8') as f:
            code = f.read()
        
        # 检查硬编码密码
        if 'password' in code.lower() and '=' in code:
            issues.append({
                "type": "hardcoded_password",
                "severity": "warning",
                "message": "可能存在硬编码密码"
            })
        
        # 检查eval/exec使用
        if 'eval(' in code or 'exec(' in code:
            issues.append({
                "type": "dangerous_function",
                "severity": "error",
                "message": "使用了eval/exec，存在代码注入风险"
            })
        
        # 检查SQL拼接
        if 'execute(' in code and '+' in code:
            issues.append({
                "type": "sql_injection",
                "severity": "error",
                "message": "可能存在SQL注入风险，建议使用参数化查询"
            })
        
        return issues
    
    def _generate_suggestions(self, output: CodeReviewerOutput) -> List[str]:
        """生成改进建议"""
        suggestions = []
        
        if output.issues:
            suggestions.append(f"发现{len(output.issues)}个语法错误，需要立即修复")
        
        if len(output.style_warnings) > 5:
            suggestions.append("代码风格问题较多，建议使用black自动格式化")
        
        if output.complexity_report.get("max_complexity", 0) > 10:
            suggestions.append("存在高复杂度函数，建议拆分为更小的函数")
        
        if output.security_issues:
            suggestions.append(f"发现{len(output.security_issues)}个安全问题，需要优先处理")
        
        if not suggestions:
            suggestions.append("代码质量良好，继续保持！")
        
        return suggestions
```

---

### 3.3 Agent核心引擎

```python
# app/services/agents/coding_agent.py

from typing import Dict, Any, Optional
from app.skills.registry import skills_registry
from app.services.llm.lmstudio_client import LMStudioClient
from app.core.logging import logger
import json

class CodingAgent:
    """编程助手Agent"""
    
    def __init__(self, llm_client: LMStudioClient = None):
        self.llm = llm_client or LMStudioClient()
        self.skills = skills_registry
        
        # 初始化时自动发现Skills
        if not self.skills._initialized:
            self.skills.auto_discover(["app.skills.coding", "app.skills.utils"])
    
    async def chat(self, message: str, context: Dict = None) -> Dict:
        """
        处理编程助手的对话请求
        
        Args:
            message: 用户消息
            context: 上下文信息（如当前文件、选中的代码等）
        
        Returns:
            {
                "reply": str,
                "action": str,  # chat/code_suggestion/file_operation
                "data": Any,
                "skill_used": str
            }
        """
        # Step 1: 意图识别
        intent = await self._recognize_intent(message, context)
        logger.info(f"Intent recognized: {intent['task_type']} (confidence: {intent['confidence']})")
        
        # Step 2: Skill路由
        skill_name = self._route_to_skill(intent)
        
        if skill_name == "general_chat":
            # 普通对话，直接用LLM回复
            reply = await self.llm.chat(message)
            return {
                "reply": reply,
                "action": "chat",
                "skill_used": None
            }
        
        # Step 3: 执行Skill
        skill = self.skills.get_skill(skill_name)
        if not skill:
            return {
                "reply": f"抱歉，未找到合适的技能处理您的请求",
                "action": "error",
                "skill_used": None
            }
        
        # 准备Skill输入参数
        skill_input = self._prepare_skill_input(intent, context)
        
        try:
            result = await skill.execute(**skill_input)
            
            # Step 4: 整合结果
            response = await self._format_response(result, intent)
            
            return {
                "reply": response["text"],
                "action": response["action"],
                "data": result.result,
                "skill_used": skill_name,
                "metadata": result.metadata
            }
        
        except Exception as e:
            logger.error(f"Skill execution failed: {e}")
            return {
                "reply": f"执行失败: {str(e)}",
                "action": "error",
                "skill_used": skill_name
            }
    
    async def _recognize_intent(self, message: str, context: Dict = None) -> Dict:
        """使用LLM识别用户意图"""
        
        # 构建提示词
        available_skills = self.skills.list_skills(category="coding")
        skills_desc = "\n".join([
            f"- {s['name']}: {s['description']}"
            for s in available_skills
        ])
        
        context_info = ""
        if context:
            if context.get("file_path"):
                context_info = f"\n当前文件: {context['file_path']}"
            if context.get("selected_code"):
                context_info += f"\n选中代码:\n{context['selected_code'][:200]}"
        
        prompt = f"""你是一个编程助手，请分析用户的请求并识别其意图。

可用技能：
{skills_desc}

用户请求：{message}
{context_info}

请返回JSON格式（只返回JSON，不要其他文字）：
{{
    "task_type": "从以下选择：code_review|bug_diagnose|test_generation|docstring_write|code_optimize|general_chat",
    "parameters": {{
        // 根据task_type提取的参数
    }},
    "confidence": 0.0-1.0之间的数字,
    "reasoning": "简短说明为什么这样判断"
}}
"""
        
        try:
            response = await self.llm.chat(prompt)
            # 尝试解析JSON
            intent = json.loads(response)
            
            # 验证必要字段
            if "task_type" not in intent:
                intent = {"task_type": "general_chat", "confidence": 0.5}
            
            return intent
        
        except Exception as e:
            logger.warning(f"Intent recognition failed: {e}, fallback to general_chat")
            return {
                "task_type": "general_chat",
                "confidence": 0.0,
                "parameters": {}
            }
    
    def _route_to_skill(self, intent: Dict) -> str:
        """根据意图路由到Skill"""
        task_type = intent.get("task_type", "general_chat")
        
        # 映射表
        routing_map = {
            "code_review": "code_reviewer",
            "bug_diagnose": "bug_diagnoser",
            "test_generation": "test_case_generator",
            "docstring_write": "docstring_writer",
            "code_optimize": "code_optimizer",
        }
        
        return routing_map.get(task_type, "general_chat")
    
    def _prepare_skill_input(self, intent: Dict, context: Dict = None) -> Dict:
        """准备Skill的输入参数"""
        parameters = intent.get("parameters", {})
        
        # 合并上下文信息
        if context:
            parameters.update(context)
        
        return parameters
    
    async def _format_response(self, result: Any, intent: Dict) -> Dict:
        """格式化Skill执行结果为自然语言回复"""
        
        if not result.success:
            return {
                "text": f"执行失败: {result.error}",
                "action": "error"
            }
        
        task_type = intent.get("task_type", "")
        
        # 根据不同任务类型生成不同的回复
        if task_type == "code_review":
            quality_score = result.metadata.get("quality_score", "N/A")
            issue_count = len(result.result.get("issues", []))
            
            text = f"代码审查完成，质量评级：**{quality_score}**\n\n"
            
            if issue_count > 0:
                text += f"发现 {issue_count} 个问题：\n"
                for i, issue in enumerate(result.result["issues"][:5], 1):
                    text += f"{i}. {issue.get('message', '未知问题')}\n"
                
                if issue_count > 5:
                    text += f"... 还有 {issue_count - 5} 个问题\n"
            else:
                text += "未发现明显问题，代码质量良好！\n"
            
            if result.result.get("suggestions"):
                text += "\n改进建议：\n"
                for suggestion in result.result["suggestions"]:
                    text += f"- {suggestion}\n"
            
            return {"text": text, "action": "code_review"}
        
        elif task_type == "test_generation":
            test_count = len(result.result.get("test_cases", []))
            text = f"已生成 {test_count} 个测试用例\n\n"
            text += "测试用例已保存到文件中，可以直接运行测试。"
            return {"text": text, "action": "file_generated"}
        
        else:
            # 通用回复
            return {
                "text": str(result.result),
                "action": "chat"
            }
```

---

## 四、API接口设计

### 4.1 编程助手API

```python
# app/routers/ai_coding_api.py

from fastapi import APIRouter, Depends, UploadFile, File
from app.services.agents.coding_agent import CodingAgent
from app.core.auth import get_current_user

router = APIRouter(prefix="/api/v1/ai/coding-assistant", tags=["AI Coding Assistant"])

@router.post("/chat")
async def coding_chat(
    req: CodingChatRequest,
    current_user: dict = Depends(get_current_user),
    agent: CodingAgent = Depends()
):
    """编程助手对话"""
    result = await agent.chat(req.message, req.context)
    return success(data=result)

@router.post("/review-file")
async def review_file(
    file: UploadFile = File(...),
    current_user: dict = Depends(get_current_user),
    agent: CodingAgent = Depends()
):
    """上传文件进行代码审查"""
    # 保存临时文件
    temp_path = save_upload_file(file)
    
    result = await agent.chat(
        f"请审查这个文件: {file.filename}",
        context={"file_path": temp_path}
    )
    
    return success(data=result)
```

### 4.2 办公助手API

```python
# app/routers/ai_office_api.py

from fastapi import APIRouter, Depends, UploadFile, File

router = APIRouter(prefix="/api/v1/ai/office-assistant", tags=["AI Office Assistant"])

@router.post("/excel/analyze")
async def analyze_excel(
    file: UploadFile = File(...),
    analysis_type: str = "full",
    current_user: dict = Depends(get_current_user),
    agent: OfficeAgent = Depends()
):
    """分析Excel文件"""
    temp_path = save_upload_file(file)
    
    result = await agent.chat(
        f"分析这个Excel文件",
        context={
            "file_path": temp_path,
            "analysis_type": analysis_type
        }
    )
    
    return success(data=result)

@router.post("/ppt/generate")
async def generate_ppt(
    req: PPTGenerationRequest,
    current_user: dict = Depends(get_current_user),
    agent: OfficeAgent = Depends()
):
    """根据大纲生成PPT"""
    result = await agent.chat(
        f"生成PPT: {req.title}",
        context={
            "outline": req.outline,
            "template": req.template_path
        }
    )
    
    return success(data=result)
```

---

## 五、实施路线图

### Phase 1: 基础框架（1周）
- [ ] 实现`BaseSkill`基类
- [ ] 实现`SkillsRegistry`注册中心
- [ ] 创建Skills目录结构
- [ ] 实现第一个示例Skill（ExcelAnalyzer）
- [ ] 实现LM Studio客户端封装

**验收标准**：能成功注册并手动调用ExcelAnalyzer Skill

---

### Phase 2: 办公助手Skills（2周）
- [ ] Excel分析Skill（数据统计、缺失值、可视化建议）
- [ ] Excel图表生成Skill
- [ ] PPT生成Skill（模板填充）
- [ ] Word格式化Skill
- [ ] PDF提取Skill
- [ ] 实现OfficeAgent核心逻辑

**验收标准**：能上传Excel文件并获得分析报告

---

### Phase 3: 编程助手Skills（2周）
- [ ] 代码审查Skill（风格、复杂度、安全）
- [ ] Bug诊断Skill
- [ ] 测试用例生成Skill
- [ ] 文档字符串生成Skill
- [ ] 实现CodingAgent核心逻辑
- [ ] 实现意图识别和Skill路由

**验收标准**：能上传Python文件并获得审查报告

---

### Phase 4: API集成与前端（1.5周）
- [ ] 实现编程助手API路由
- [ ] 实现办公助手API路由
- [ ] 文件上传和临时文件管理
- [ ] 会话历史记录
- [ ] 前端聊天界面（简易版）

**验收标准**：前端能调用API并获得AI回复

---

### Phase 5: 优化与测试（1周）
- [ ] 性能优化（缓存、异步）
- [ ] 错误处理和降级策略
- [ ] 单元测试（Skills、Agent）
- [ ] 集成测试（完整流程）
- [ ] 编写使用文档

**验收标准**：所有测试通过，文档齐全

---

## 六、关键技术决策

### 6.1 为什么不选LangChain？

| 维度 | LangChain | 自研方案 |
|------|-----------|---------|
| 依赖大小 | ~50MB | 0MB |
| 学习成本 | 高 | 低 |
| 灵活性 | 中（受框架限制） | 高（完全可控） |
| 调试难度 | 高（黑盒） | 低（透明） |
| 性能开销 | 中 | 低 |
| 社区支持 | 强 | 弱 |

**结论**：对于你的场景（任务类型固定、离线环境、追求轻量），自研更合适。

---

### 6.2 文件处理策略

**问题**：用户上传的文件如何处理？

**方案**：
1. 保存到临时目录（`/tmp/ai_uploads/{session_id}/`）
2. Skill执行完毕后自动清理
3. 大文件流式处理（避免内存溢出）

```python
# app/core/file_manager.py

import tempfile
import shutil
from pathlib import Path

class FileManager:
    """文件管理器"""
    
    UPLOAD_DIR = Path("/tmp/ai_uploads")
    
    @classmethod
    def create_session_dir(cls, session_id: str) -> Path:
        """为会话创建临时目录"""
        session_dir = cls.UPLOAD_DIR / session_id
        session_dir.mkdir(parents=True, exist_ok=True)
        return session_dir
    
    @classmethod
    def save_upload(cls, file, session_id: str) -> Path:
        """保存上传文件"""
        session_dir = cls.create_session_dir(session_id)
        file_path = session_dir / file.filename
        with open(file_path, "wb") as f:
            f.write(file.file.read())
        return file_path
    
    @classmethod
    def cleanup_session(cls, session_id: str):
        """清理会话临时文件"""
        session_dir = cls.UPLOAD_DIR / session_id
        if session_dir.exists():
            shutil.rmtree(session_dir)
```

---

### 6.3 并发与性能

**挑战**：多个用户同时调用AI助手怎么办？

**方案**：
1. **异步执行**：所有Skill都是async的
2. **限流**：每个用户每分钟最多10次请求
3. **超时控制**：Skill执行超过60秒自动终止
4. **队列机制**：高峰期请求排队等待

```python
# 限流中间件
from app.core.rate_limit import RateLimitMiddleware

app.add_middleware(RateLimitMiddleware, max_requests=10, window=60)
```

---

## 七、监控与日志

### 7.1 关键指标

- Skill调用次数（按类型统计）
- 平均响应时间
- 错误率
- 用户满意度（可选，前端收集）

### 7.2 日志记录

```python
logger.info(f"Skill executed: {skill_name}, duration: {duration_ms}ms, success: {result.success}")
```

### 7.3 异常告警

- Skill执行失败率 > 10% 时告警
- 平均响应时间 > 5s 时告警
- 磁盘空间不足时告警

---

## 八、总结与建议

### 8.1 核心优势

1. **完全离线**：不依赖任何云端服务
2. **轻量高效**：无重型框架，启动快，资源占用少
3. **易于扩展**：新增Skill只需继承BaseSkill并注册
4. **安全可控**：内网闭环，文件操作沙箱隔离

### 8.2 风险提示

1. **初期Skills较少**：需要逐步积累
2. **意图识别准确率**：依赖LLM能力，可能需要调优提示词
3. **维护成本**：自研方案需要自己维护

### 8.3 下一步行动

1. **确认技术选型**：是否采用自研方案？
2. **搭建基础框架**：实现BaseSkill和SkillsRegistry
3. **开发第一个Skill**：ExcelAnalyzer作为示例
4. **验证可行性**：端到端测试整个流程

需要我帮你生成具体的代码文件吗？比如先实现`BaseSkill`和`ExcelAnalyzerSkill`？
