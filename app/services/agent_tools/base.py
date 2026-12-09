"""
Agent 工具协议
==============
定义工具的统一形态：name / description / parameters（JSON Schema）/ execute。

工具 = 一个不可变的 Tool 实例，execute 是绑定了运行上下文（如 assistant_type）
的异步函数，入参固定为 (args, workspace)：
- args：模型输出的 JSON 参数（调用方已解析为 dict，并做过 schema 预校验）
- workspace：本轮 run_python 的工作区路径；本轮未启用代码执行时为 None

约定：execute 返回「回填给模型的 tool 结果文本」，任何可预期失败都转成中文
提示文本让模型自纠，绝不向调用方抛异常（异常兜底由 registry 统一处理）。
"""
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, Optional

# execute 的签名：(args, workspace) -> tool 结果文本
ToolExecutor = Callable[[Dict[str, Any], Optional[Path]], Awaitable[str]]


@dataclass(frozen=True)
class Tool:
    """单个工具的完整定义与执行入口"""

    name: str
    description: str
    parameters: Dict[str, Any]  # JSON Schema（OpenAI function parameters）
    execute: ToolExecutor


def to_wire_format(tool: Tool) -> Dict[str, Any]:
    """转成 OpenAI tools 的 wire 格式（与旧版各服务暴露的 dict 逐字段一致）"""
    return {
        "type": "function",
        "function": {
            "name": tool.name,
            "description": tool.description,
            "parameters": tool.parameters,
        },
    }
