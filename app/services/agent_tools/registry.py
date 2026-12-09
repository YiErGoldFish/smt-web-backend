"""
Agent 工具注册表
================
工具的统一分发层，替代旧的 agent_service._execute_tool if/elif 硬编码：

- 注册：register(tool)，按工具名建索引；
- 定义：definitions() 输出 OpenAI wire 格式（结果缓存，注册完成前不可调用）；
- 分发：execute(name, raw_arguments, workspace) —— 统一收口参数解析、
  JSON Schema 预校验、未知工具名模糊匹配建议、异常兜底与结果截断。

报错文案约定（与旧版逐字一致，模型依赖这些文本自纠）：
- 参数不是合法 JSON / 不是 JSON 对象 → 原样提示并要求重发
- 未知工具 → 列出当前可用工具；名字相近时附带「你是想调用 xxx 吗」
- SkillError 等可预期失败 → 「工具执行失败：...」
- 未预期异常 → 统一兜底文案，绝不把异常抛进对话流

所有工具结果在出口处统一截断（AGENT_TOOL_RESULT_MAX_CHARS），
防止单次工具输出撑爆下一轮请求的上下文预算。
"""
import difflib
import json
from typing import Any, Dict, List, Optional

from app.core.config import settings
from app.core.logging import logger
from app.services.agent_tools.base import Tool, to_wire_format
from app.services.skill_service import SkillError


class ToolRegistry:
    """单个 assistant_type 的工具集合与分发器"""

    def __init__(self, assistant_type: str):
        self.assistant_type = assistant_type
        self._tools: Dict[str, Tool] = {}
        self._wire: Optional[List[Dict[str, Any]]] = None  # definitions 缓存

    # ---------- 注册与定义 ----------

    def register(self, tool: Tool) -> None:
        """注册工具。注册后 definitions 缓存失效；重复注册同名校验为编程错误"""
        if tool.name in self._tools:
            raise ValueError(f"工具 {tool.name} 重复注册（assistant_type={self.assistant_type}）")
        self._tools[tool.name] = tool
        self._wire = None

    def has_tool(self, name: str) -> bool:
        return name in self._tools

    def tool_names(self) -> List[str]:
        return sorted(self._tools)

    def definitions(self) -> List[Dict[str, Any]]:
        """OpenAI tools 定义（wire 格式），注册完成后结果缓存复用"""
        if self._wire is None:
            self._wire = [to_wire_format(tool) for tool in self._tools.values()]
        return self._wire

    # ---------- 执行 ----------

    def _validate(self, tool: Tool, args: Dict[str, Any]) -> Optional[str]:
        """按 JSON Schema 做轻量预校验：必填参数存在 + 顶层类型匹配。

        返回错误文本（None 表示通过）。本地量化模型偶发漏参/类型跑偏，
        提前拦下省一次真实执行；只校验顶层字段，不做递归深检。
        """
        schema = tool.parameters or {}
        for key in schema.get("required") or []:
            if key not in args:
                return f"缺少必填参数：{key}。请重新调用，完整提供所有必填参数。"
        props = schema.get("properties") or {}
        type_map = {"string": str, "number": (int, float), "integer": int, "boolean": bool}
        for key, value in args.items():
            expected = (props.get(key) or {}).get("type")
            py_type = type_map.get(expected)
            if py_type and not isinstance(value, py_type):
                # int 对 number 放行（JSON 里 3 也是合法 number）
                if expected == "number" and isinstance(value, int):
                    continue
                return (
                    f"参数 {key} 的类型应为 {expected}，实际为 "
                    f"{type(value).__name__}。请修正后重新调用。"
                )
        return None

    async def execute(self, name: str, raw_arguments: str, workspace: Optional[Any] = None) -> str:
        """执行一次工具调用，返回回填给模型的 tool 结果文本（绝不抛异常）"""
        try:
            tool = self._tools.get(name)
            if tool is None:
                return self._unknown_tool_text(name)

            try:
                args = json.loads(raw_arguments or "{}")
            except json.JSONDecodeError:
                return f"工具参数不是合法 JSON：{(raw_arguments or '')[:200]}。请重新调用，完整输出参数。"
            if not isinstance(args, dict):
                return f"工具参数必须是 JSON 对象：{(raw_arguments or '')[:200]}"

            invalid = self._validate(tool, args)
            if invalid:
                return invalid

            result = await tool.execute(args, workspace)
        except SkillError as exc:
            # 可预期失败（如技能/路径校验不通过）：文案本身就是给模型看的自纠提示
            logger.info(f"Agent({self.assistant_type}) 工具调用被拒绝: {exc}")
            return f"工具执行失败：{exc}"
        except Exception as exc:
            logger.warning(f"Agent({self.assistant_type}) 工具执行异常: {exc}")
            return "工具执行异常，请基于已有信息直接回答。"

        return _clip_result(result)

    def _unknown_tool_text(self, name: str) -> str:
        """未知工具提示：列出可用工具；名字相近时用 difflib 给出猜测（防模型拼错名）"""
        available = "、".join(self.tool_names()) or "（无）"
        text = f"未知工具：{name}，当前支持 {available}。"
        close = difflib.get_close_matches(name, self._tools.keys(), n=1, cutoff=0.6)
        if close:
            text += f"你是想调用「{close[0]}」吗？请修正工具名后重新调用。"
        return text


def _clip_result(result: str) -> str:
    """工具结果统一出口截断：超长文本附截断提示，让模型知道内容不完整"""
    limit = settings.AGENT_TOOL_RESULT_MAX_CHARS
    if len(result) > limit:
        logger.info(f"工具结果 {len(result)} 字符超出上限 {limit}，已截断回传")
        return (
            result[:limit]
            + f"\n\n（结果过长已截断，原始长度 {len(result)} 字符；"
            "如需完整内容请缩小请求范围或分多次获取）"
        )
    return result
