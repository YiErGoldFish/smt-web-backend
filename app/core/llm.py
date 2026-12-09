"""
LLM 上游客户端
==============
唯一接触 OpenAI 兼容上游的模块，其余业务代码不直接发 HTTP。
按 settings.LLM_PROVIDER 切换两类上游：
- relay：内网 LM Studio 负载均衡中转站。X-API-Key 鉴权，model 字段被忽略；
  _enable_queue=true 时高峰期请求排队而非被拒，最长等 300 秒后降级到最空闲节点，
  因此读超时取 settings.LLM_TIMEOUT（默认 300s），不可用短超时
- deepseek：DeepSeek 开放平台（公网，中转站不可达时调试用）。Bearer 鉴权，
  标准 OpenAI 协议，不认识 _enable_queue 这类私有字段，故不携带

流式契约（两类上游一致）：SSE，终止标记 data: [DONE]；中转站**最后一个事件可能是
不含 choices 的元数据对象** {"_node_id": "node-1", "_queue_wait_ms": 0}，解析时必须容忍。
推理模型（DeepSeek v4 系列）会先输出 delta.reasoning_content 再输出正文：
用户只见最终回答，但推理阶段可能数十秒无正文，此期间 yield 空 token 给下游当 SSE 心跳。

LLM_MOCK=true 时不发出任何网络请求，改用本地生成的假流式输出，
用于在上级不可达时验证「后端 SSE → 前端打字机」整条链路。
mock 分支同样填充元数据、同样走 SSE 解析下游的完整代码路径。
"""
import asyncio
import json
from typing import Any, AsyncIterator, Dict, List, Optional

import httpx

from app.core.config import settings
from app.core.logging import logger

# mock 模式下记忆抽取的返回值：仍是一段合法 JSON，让解析与合并逻辑在 mock 下也被执行
_MOCK_EXTRACT_REPLY = '[{"type": "project", "content": "用户正在联调 Agent 框架的流式对话与记忆链路"}]'

# mock 模式下 run_python 工具调用的固定代码：在工作区生成一个最小 pptx，
# 让「模型调用工具 → 后端执行 → 产物收集 → 挂到回复」整条链路离线可验证
_MOCK_RUN_CODE = (
    "from pptx import Presentation\n"
    "prs = Presentation()\n"
    "slide = prs.slides.add_slide(prs.slide_layouts[1])\n"
    "slide.shapes.title.text = 'Mock 演示'\n"
    "slide.placeholders[1].text_frame.text = '离线联调生成的幻灯片'\n"
    "prs.save('mock演示.pptx')\n"
    "print('已生成 mock演示.pptx')\n"
)


class LLMUpstreamError(Exception):
    """上游服务不可用或返回非 200

    流式场景下 HTTP 状态码已经发出、无法再改，由调用方捕获后转成 SSE error 事件。
    """

    def __init__(self, message: str, status_code: int = 502):
        self.message = message
        self.status_code = status_code
        super().__init__(message)


def _base_url() -> str:
    return (
        settings.LLM_BASE_URL if settings.LLM_PROVIDER == "relay" else settings.DEEPSEEK_BASE_URL
    )


def _model() -> str:
    return settings.LLM_MODEL if settings.LLM_PROVIDER == "relay" else settings.DEEPSEEK_MODEL


def _api_url() -> str:
    return f"{_base_url().rstrip('/')}/v1/chat/completions"


def _headers() -> Dict[str, str]:
    headers = {"Content-Type": "application/json"}
    if settings.LLM_PROVIDER == "relay":
        if settings.LLM_API_KEY:
            headers["X-API-Key"] = settings.LLM_API_KEY
    elif settings.DEEPSEEK_API_KEY:
        headers["Authorization"] = f"Bearer {settings.DEEPSEEK_API_KEY}"
    return headers


def _timeout() -> httpx.Timeout:
    # 读超时对齐上游最长排队时间，连接超时保持较短以便快速失败
    return httpx.Timeout(
        connect=10.0,
        read=settings.LLM_TIMEOUT,
        write=30.0,
        pool=10.0,
    )


def _payload(
    messages: List[Dict[str, Any]],
    *,
    stream: bool,
    max_tokens: Optional[int] = None,
    temperature: Optional[float] = None,
    tools: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    payload = {
        "model": _model(),
        "messages": messages,
        "temperature": (
            temperature if temperature is not None else settings.LLM_TEMPERATURE
        ),
        "max_tokens": max_tokens or settings.LLM_MAX_TOKENS,
        "stream": stream,
    }
    # 中转站私有排队参数，仅 relay 携带：DeepSeek 等标准服务会拒绝未知字段；
    # 仅在非空时携带 tools：部分后端对 tools: [] / null 会直接 400；tool_choice 缺省即 auto
    if settings.LLM_PROVIDER == "relay":
        payload["_enable_queue"] = True
    elif settings.LLM_PROVIDER == "deepseek":
        # v4 系列是混合推理模型：reasoning_content 计入 max_tokens，长思考会烧穿输出
        # 预算导致正文为空（实测 finish_reason=length 且 content 空）。工具型任务按技能
        # 规范执行即可，无需长思考，直接关闭；enable_thinking 参数实测无效
        payload["reasoning_effort"] = "none"
        # 流式附带 usage 统计（最后一个分片携带），供上层计算上下文占用；
        # 仅流式携带，complete() 共用本函数非流式响应体里本就有 usage
        if stream:
            payload["stream_options"] = {"include_usage": True}
    if tools:
        payload["tools"] = tools
    return payload


def _accumulate_tool_calls(
    fragments: List[Dict[str, Any]], acc: Dict[int, Dict[str, Any]]
) -> None:
    """按 index 累积流式 tool_calls 分片（就地更新 acc）

    id / function.name / function.arguments 都可能被上游分片，逐片字符串拼接：
    主流后端（vLLM / LM Studio / llama.cpp）在首片带全量 id+name、后续片只带
    arguments 增量，拼接对「分片」与「首片全量」两种形态都成立。arguments 是
    部分 JSON 文本，这里绝不解析，原样拼接，解析交给调用方。
    """
    for frag in fragments or []:
        index = frag.get("index") or 0
        slot = acc.setdefault(
            index, {"id": "", "type": "function", "function": {"name": "", "arguments": ""}}
        )
        if frag.get("id"):
            slot["id"] += frag["id"]
        if frag.get("type"):
            slot["type"] = frag["type"]
        fn = frag.get("function") or {}
        if fn.get("name"):
            slot["function"]["name"] += fn["name"]
        if fn.get("arguments"):
            slot["function"]["arguments"] += fn["arguments"]


def _finalize_tool_calls(acc: Dict[int, Dict[str, Any]], meta: Dict[str, Any]) -> None:
    """流结束后把累积结果按 index 升序收敛进 meta（OpenAI wire 格式），供调用方判断"""
    if acc:
        meta["tool_calls"] = [acc[i] for i in sorted(acc)]


def _content_text(content: Any) -> str:
    """兼容两种 content 形态：纯字符串，或 OpenAI 多模态数组（只取 text part）"""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(
            part.get("text", "")
            for part in content
            if isinstance(part, dict) and part.get("type") == "text"
        )
    return ""


def _count_images(messages: List[Dict[str, Any]]) -> int:
    return sum(
        1
        for m in messages
        if isinstance(m.get("content"), list)
        for part in m["content"]
        if isinstance(part, dict) and part.get("type") == "image_url"
    )


async def _mock_stream(
    messages: List[Dict[str, Any]],
    meta: Dict[str, Any],
    tools: Optional[List[Dict[str, Any]]],
    tool_acc: Dict[int, Dict[str, Any]],
) -> AsyncIterator[str]:
    """本地假流式输出：逐字 yield 并带上游元数据，形态与真实分支一致

    三分支（判定依据 = messages 里是否已有 role:"tool" 消息，两轮是两次独立的
    stream_chat 调用，mock 只能从入参推断状态）：
    1. 带 tools 且无工具历史：先 yield 一段先行文本，再以「分片」形态写入假
       tool_call（复用真实 _accumulate_tool_calls，把分片拼接也纳入离线验证）。
       工具清单含 run_python 时调用 run_python（验证执行→产物→回填链路），
       否则调用 read_skill 读 demo-skill（存在与否恰好分别验证成功与错误回传路径）。
    2. 有工具历史：产出引用工具结果摘要的最终回复，证明「调用 → 执行 → 回填 → 作答」闭环。
    3. 其余（AGENT_SKILLS_ENABLED 关闭或该 agent 无技能）：现有回复体原样保留，
       行为与引入技能功能之前逐字一致。
    """
    has_tool_history = any(m.get("role") == "tool" for m in messages)

    async def _type_out(text: str) -> AsyncIterator[str]:
        for char in text:
            await asyncio.sleep(0.02)
            yield char

    if tools and not has_tool_history:
        tool_names = {t.get("function", {}).get("name") for t in tools}
        use_run_python = "run_python" in tool_names
        async for char in _type_out("好的，我先按技能说明来处理。"):
            yield char
        if use_run_python:
            # name 拆 2 片、arguments 拆 3 片，最终应拼出 run_python 与完整代码
            args = json.dumps({"code": _MOCK_RUN_CODE}, ensure_ascii=False)
            third = max(len(args) // 3, 1)
            pieces = ((args[:third], "run_"), (args[third:2 * third], "python"), (args[2 * third:], ""))
        else:
            pieces = (("{\"sk", "read_"), ("ill_name\": \"demo-skill\"}", "skill"))
        for index, (argument_piece, name_piece) in enumerate(pieces):
            _accumulate_tool_calls([{
                "index": 0,
                "id": "mock-call-0001" if index == 0 else "",
                "type": "function",
                "function": {"name": name_piece, "arguments": argument_piece},
            }], tool_acc)
        meta["finish_reason"] = "tool_calls"
        meta["node_id"] = "mock"
        meta["queue_wait_ms"] = 0
        return

    if has_tool_history:
        tool_text = next(
            (m.get("content") or "" for m in reversed(messages) if m.get("role") == "tool"),
            "",
        )
        reply = (
            "【MOCK 模式回复】已通过工具读取技能/执行代码。\n\n"
            f"工具返回摘要：{tool_text[:120]}\n\n"
            "（当前为 mock 模式，该回复证明「模型调用工具 → 后端执行 → 结果回填 → 最终回答」"
            "整条链路已在离线环境打通；切到真实模型后由模型按技能说明作答。）"
        )
        async for char in _type_out(reply):
            yield char
        meta["node_id"] = "mock"
        meta["queue_wait_ms"] = 0
        return

    # 无工具场景：原有回复体，行为保持不变
    last_user = next(
        (_content_text(m.get("content")) for m in reversed(messages) if m.get("role") == "user"),
        "",
    )
    image_count = _count_images(messages)
    image_note = (
        f"本轮还携带了 {image_count} 张图片（mock 模式不真正识别图像，"
        "仅验证多模态消息能走完整条链路）。" if image_count else ""
    )
    reply = (
        "【MOCK 模式回复】\n"
        f"我收到了 {len(messages)} 条上下文消息，你的最后一句是：「{last_user[:60]}」。{image_note}\n\n"
        f"当前并未请求中转站 {settings.LLM_BASE_URL}，这段文字由后端本地逐字生成，"
        "用于验证 SSE 推送、会话历史拼接与长期记忆注入这条链路是否通畅。\n\n"
        "如果你在前端看到这段文字是一个字一个字出现的，说明流式已经打通；"
        "如果是一次性整段蹦出来，那就是响应被中间件或反向代理缓冲了。\n"
        "等中转站可达后，把 .env 里的 LLM_MOCK 改成 false 即可切换到真实模型。"
    )
    async for char in _type_out(reply):
        yield char
    meta["node_id"] = "mock"
    meta["queue_wait_ms"] = 0


async def stream_chat(
    messages: List[Dict[str, Any]],
    *,
    meta: Optional[Dict[str, Any]] = None,
    tools: Optional[List[Dict[str, Any]]] = None,
    temperature: Optional[float] = None,
    max_tokens: Optional[int] = None,
) -> AsyncIterator[str]:
    """流式对话，逐段 yield 增量文本

    :param messages: OpenAI 格式消息列表（content 可为字符串或多模态 content 数组）
    :param meta: 可选的出参字典，用于回传上游元数据（node_id / queue_wait_ms）与
                 tool_calls / finish_reason。异步生成器无法用 return 返回值，
                 故以就地填充的方式带出。
    :param tools: OpenAI tools 定义；仅非空时随请求携带，模型发起的调用经分片累积
                  后以 [{id, type, function:{name, arguments}}] 写入 meta["tool_calls"]，
                  文本 token 仍照常 yield，调用方据 meta 判断是否进入工具轮
    :raises LLMUpstreamError: 上游连接失败或返回非 200
    """
    if meta is None:
        meta = {}
    tool_acc: Dict[int, Dict[str, Any]] = {}

    if settings.LLM_MOCK:
        async for token in _mock_stream(messages, meta, tools, tool_acc):
            yield token
        _finalize_tool_calls(tool_acc, meta)
        return

    try:
        async with httpx.AsyncClient(timeout=_timeout()) as client:
            async with client.stream(
                "POST", _api_url(), headers=_headers(),
                json=_payload(
                    messages,
                    stream=True,
                    tools=tools,
                    temperature=temperature,
                    max_tokens=max_tokens,
                ),
            ) as response:
                if response.status_code != 200:
                    detail = (await response.aread()).decode("utf-8", "replace")[:500]
                    raise LLMUpstreamError(
                        f"上游返回 {response.status_code}: {detail}", response.status_code
                    )

                # 空回复守卫：部分中转站在过载/节点异常时会返回 200 但静默不发任何
                # 有效分片（无正文、无 tool_calls、无 finish_reason），若不拦截，
                # 上层会把它当成「正常的空回复」静默收尾，用户只看到一句空话。
                yielded_text = False

                async for raw_line in response.aiter_lines():
                    line = raw_line.strip()
                    if not line or not line.startswith("data:"):
                        continue

                    data = line[len("data:"):].strip()
                    if data == "[DONE]":
                        break

                    try:
                        chunk = json.loads(data)
                    except json.JSONDecodeError:
                        # 半包或脏数据：跳过而不中断整条流
                        logger.debug(f"跳过无法解析的 SSE 分片: {data[:120]}")
                        continue

                    # usage 统计可能在独立末尾分片（include_usage，choices 为空），
                    # 也可能挂在最后一个 choice 分片上，两种形态统一捕获进 meta
                    usage = chunk.get("usage")
                    if usage:
                        meta["usage"] = {
                            "prompt_tokens": int(usage.get("prompt_tokens") or 0),
                            "completion_tokens": int(usage.get("completion_tokens") or 0),
                        }

                    choices = chunk.get("choices") or []
                    if not choices:
                        # 末尾元数据事件，形如 {"_node_id": ..., "_queue_wait_ms": ...}
                        for key, value in chunk.items():
                            if key.startswith("_"):
                                meta[key.lstrip("_")] = value
                        continue

                    choice = choices[0]
                    delta = choice.get("delta") or {}
                    if delta.get("content"):
                        yielded_text = True
                        yield delta["content"]
                    elif delta.get("reasoning_content"):
                        # 推理模型先出 reasoning_content 再出正文：用户只看最终回答，
                        # 但推理阶段可能数十秒无正文，yield 空 token 给下游当 SSE 心跳，
                        # 防止中间代理因长时间静默断流（调用方会原样产出 content 为空的 delta 事件）
                        yield ""
                    if delta.get("tool_calls"):
                        _accumulate_tool_calls(delta["tool_calls"], tool_acc)
                    elif choice.get("finish_reason") == "tool_calls" and not tool_acc:
                        # 兜底：个别后端把完整 tool_calls 放在末尾 message 而非 delta 分片
                        for i, tc in enumerate((choice.get("message") or {}).get("tool_calls") or []):
                            _accumulate_tool_calls([{**tc, "index": tc.get("index", i)}], tool_acc)
                    # finish_reason 只记录供排障，控制流以 meta["tool_calls"] 是否存在为准
                    #（对中转站丢失 finish_reason 的容错更强）
                    if choice.get("finish_reason"):
                        meta["finish_reason"] = choice["finish_reason"]

                _finalize_tool_calls(tool_acc, meta)

                if not yielded_text and not meta.get("tool_calls") and not meta.get("finish_reason"):
                    # 200 但全程无有效分片：按上游故障处理，让上层转成 error 事件给用户明确反馈，
                    # 而不是静默产出空回复
                    raise LLMUpstreamError(
                        "上游返回 200 但未输出任何内容（无正文、无工具调用、无结束标记），节点可能异常",
                        502,
                    )
    except httpx.HTTPError as exc:
        raise LLMUpstreamError(f"上游连接失败: {exc}", 502) from exc


async def complete(
    messages: List[Dict[str, str]],
    *,
    max_tokens: Optional[int] = None,
    temperature: Optional[float] = None,
    timeout: Optional[float] = None,
) -> str:
    """非流式对话，返回完整文本。用于记忆抽取、路由等不需要展示过程的内部调用。

    :param timeout: 整体超时秒数；None 时沿用 LLM_TIMEOUT（路由等短调用可传 8s）
    :raises LLMUpstreamError: 上游连接失败、返回非 200 或响应结构异常
    """
    if settings.LLM_MOCK:
        return _MOCK_EXTRACT_REPLY

    try:
        async with httpx.AsyncClient(
            timeout=timeout if timeout is not None else _timeout()
        ) as client:
            response = await client.post(
                _api_url(),
                headers=_headers(),
                json=_payload(
                    messages,
                    stream=False,
                    max_tokens=max_tokens,
                    temperature=temperature,
                ),
            )
    except httpx.HTTPError as exc:
        raise LLMUpstreamError(f"上游连接失败: {exc}", 502) from exc

    if response.status_code != 200:
        raise LLMUpstreamError(
            f"上游返回 {response.status_code}: {response.text[:500]}", response.status_code
        )

    try:
        body = response.json()
        return body["choices"][0]["message"].get("content") or ""
    except (json.JSONDecodeError, KeyError, IndexError, TypeError) as exc:
        raise LLMUpstreamError(f"上游响应结构异常: {exc}", 502) from exc


async def probe_relay() -> Dict[str, Any]:
    """探测上游连通性，供 /api/v1/ai/status 使用。自身不抛异常。"""
    info: Dict[str, Any] = {
        "provider": settings.LLM_PROVIDER,
        "base_url": _base_url(),
        "model": _model(),
        "mock": settings.LLM_MOCK,
        "memory_enabled": settings.AGENT_MEMORY_ENABLED,
    }
    if settings.LLM_MOCK:
        info["reachable"] = None
        info["note"] = "mock 模式已开启，未探测上游"
        return info

    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(5.0)) as client:
            if settings.LLM_PROVIDER == "relay":
                response = await client.get(f"{_base_url().rstrip('/')}/health")
                info["reachable"] = response.status_code == 200
                if response.status_code == 200:
                    info["health"] = response.json()
            else:
                # DeepSeek 无 /health，用带鉴权的模型列表端点判连通
                response = await client.get(
                    f"{_base_url().rstrip('/')}/v1/models", headers=_headers()
                )
                info["reachable"] = response.status_code == 200
    except httpx.HTTPError as exc:
        info["reachable"] = False
        info["error"] = str(exc)
    return info


async def verify_model_config() -> None:
    """启动自检：请求上游 /v1/models，校验配置的模型名是否在上游模型列表中。

    只做 WARN 级提醒、绝不抛异常——自检失败不能阻塞服务启动；
    mock 模式不发请求，直接跳过。中转站本身忽略 model 字段，
    因此模型名不匹配只影响排队负载均衡时的可观测性，这里提示人工确认。
    """
    if settings.LLM_MOCK:
        logger.info("LLM_MOCK=true，跳过启动自检")
        return
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(5.0)) as client:
            response = await client.get(f"{_base_url().rstrip('/')}/v1/models", headers=_headers())
        if response.status_code != 200:
            logger.warning(
                f"LLM 启动自检：模型列表接口返回 {response.status_code}，无法校验 "
                f"LLM_MODEL={_model()!r}（provider={settings.LLM_PROVIDER}）"
            )
            return
        models = [
            m.get("id")
            for m in (response.json().get("data") or [])
            if isinstance(m, dict) and m.get("id")
        ]
        model = _model()
        if models and model not in models:
            logger.warning(
                f"LLM 启动自检：配置的 LLM_MODEL={model!r} 不在上游模型列表 {models} 中，请核对配置"
            )
        else:
            logger.info(f"LLM 启动自检通过：model={model!r}，上游模型列表 {models}")
    except Exception as exc:
        # httpx 超时异常的 str() 是空串，直接打 {exc} 会得到一条没有任何内容的日志
        cause = repr(exc.__cause__) if exc.__cause__ else repr(exc)
        logger.warning(
            f"LLM 启动自检失败（不影响启动）: {type(exc).__name__} {cause} | base_url={_base_url()}"
        )
