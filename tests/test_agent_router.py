"""规则路由与 LLM 兜底单元测试（不依赖上游与存储）"""
import asyncio

import pytest

from app.core import llm
from app.core.config import settings
from app.services import agent_router as router


@pytest.fixture(autouse=True)
def _routing_on(monkeypatch):
    monkeypatch.setattr(settings, "AGENT_ROUTING_ENABLED", True)
    monkeypatch.setattr(settings, "AGENT_STICKY_SESSION", True)
    monkeypatch.setattr(settings, "AGENT_ROUTING_DEFAULT_AGENT", "office")
    monkeypatch.setattr(settings, "AGENT_ROUTING_MODE", "rules")
    monkeypatch.setattr(settings, "AGENT_ROUTING_MIN_CONFIDENCE", 0.6)
    monkeypatch.setattr(settings, "AGENT_ROUTING_LLM_TIMEOUT_SECONDS", 8.0)
    monkeypatch.setattr(settings, "AGENT_ROUTING_LLM_MAX_TOKENS", 64)
    # 默认按「真实上游」路径跑路由单测；LLM 调用一律被 fake 替换，不出网
    monkeypatch.setattr(settings, "LLM_MOCK", False)


def _fake_complete(monkeypatch, *, reply="", exc=None, delay=0.0):
    """替换 llm.complete 并记录调用参数"""
    calls = []

    async def fake(messages, **kwargs):
        calls.append({"messages": messages, **kwargs})
        if delay:
            await asyncio.sleep(delay)
        if exc:
            raise exc
        return reply

    monkeypatch.setattr(router.llm, "complete", fake)
    return calls


def test_code_fence_scores_coding():
    scores, _ = router.rule_scores("帮我看下这段代码\n```python\nprint(1)\n```")
    assert scores["coding"] >= 2
    assert scores["office"] == 0


def test_office_keywords_score_office():
    scores, _ = router.rule_scores("写一封通知邮件，提醒明天下午开会")
    assert scores["office"] >= 2
    assert scores["coding"] == 0


def test_doc_keywords_score_office():
    scores, _ = router.rule_scores("把上季度数据做成 PPT 汇报材料")
    assert scores["office"] >= 2


def test_attachment_ext_scores_owner():
    coding_scores, _ = router.rule_scores("看看这个附件", ["agent_service.py"])
    office_scores, _ = router.rule_scores("看看这个附件", ["销售数据.xlsx"])
    assert coding_scores["coding"] == 2
    assert office_scores["office"] == 2


def test_ascii_keyword_uses_word_boundary():
    scores, _ = router.rule_scores("emergency contact list")
    assert scores["coding"] == 0


def test_new_session_routes_to_coding():
    decision = router.decide(None, router.AUTO, "接口报错了，traceback 贴在下面")
    assert decision.agent == "coding"
    assert decision.mode == router.MODE_RULE


def test_new_session_ambiguous_uses_default():
    decision = router.decide(None, router.AUTO, "你好，在吗")
    assert decision.agent == "office"
    assert decision.mode == router.MODE_DEFAULT


def test_new_session_explicit_agent():
    decision = router.decide(None, "coding", "帮我写一封邮件")
    assert decision.agent == "coding"
    assert decision.mode == router.MODE_EXPLICIT


def test_sticky_keeps_current_agent():
    decision = router.decide({"assistant_type": "office"}, router.AUTO, "写一封周报邮件")
    assert decision.agent == "office"
    assert decision.mode == router.MODE_STICKY


def test_strong_signal_switches_agent():
    decision = router.decide(
        {"assistant_type": "office"}, router.AUTO, "这段代码报错，帮我 debug\n```traceback```"
    )
    assert decision.agent == "coding"
    assert decision.mode == router.MODE_RULE
    assert decision.switched_from == "office"


def test_explicit_switch_agent():
    decision = router.decide({"assistant_type": "office"}, "coding", "写周报")
    assert decision.agent == "coding"
    assert decision.mode == router.MODE_EXPLICIT
    assert decision.switched_from == "office"


def test_validate_requested_rejects_unknown():
    assert router.validate_requested("auto") == "auto"
    assert router.validate_requested("office") == "office"
    with pytest.raises(ValueError):
        router.validate_requested("ops")


def test_routing_disabled_auto_falls_back_to_default(monkeypatch):
    monkeypatch.setattr(settings, "AGENT_ROUTING_ENABLED", False)
    decision = router.decide(None, router.AUTO, "接口报错了，traceback 在下面")
    assert decision.agent == "office"
    assert decision.mode == router.MODE_DEFAULT


# ---------- LLM 兜底（Step 5） ----------

def test_parse_llm_reply_tolerates_code_fence():
    parsed = router._parse_llm_reply('```json\n{"agent": "coding", "confidence": 0.9}\n```')
    assert parsed == ("coding", 0.9)
    assert router._parse_llm_reply("不是 JSON") is None


async def test_hybrid_skips_llm_when_rule_confident(monkeypatch):
    monkeypatch.setattr(settings, "AGENT_ROUTING_MODE", "hybrid")
    monkeypatch.setattr(router.llm, "complete", _unreachable)
    decision = await router.decide_async(None, router.AUTO, "写一封通知邮件，明天开会")
    assert decision.agent == "office"
    assert decision.mode == router.MODE_RULE


async def test_hybrid_llm_fallback_on_ambiguous(monkeypatch):
    monkeypatch.setattr(settings, "AGENT_ROUTING_MODE", "hybrid")
    calls = _fake_complete(monkeypatch, reply='{"agent":"coding","confidence":0.92}')
    decision = await router.decide_async(None, router.AUTO, "帮我看看这个怎么处理")
    assert decision.agent == "coding"
    assert decision.mode == router.MODE_LLM
    assert calls and calls[0]["temperature"] == 0.0
    assert calls[0]["max_tokens"] == 64
    assert calls[0]["timeout"] == 8.0


async def test_hybrid_low_confidence_falls_back_to_default(monkeypatch):
    monkeypatch.setattr(settings, "AGENT_ROUTING_MODE", "hybrid")
    _fake_complete(monkeypatch, reply='{"agent":"coding","confidence":0.3}')
    decision = await router.decide_async(None, router.AUTO, "帮我看看这个怎么处理")
    assert decision.agent == "office"
    assert decision.mode == router.MODE_DEFAULT


async def test_hybrid_invalid_output_falls_back_to_default(monkeypatch):
    monkeypatch.setattr(settings, "AGENT_ROUTING_MODE", "hybrid")
    _fake_complete(monkeypatch, reply="我觉得应该用编程助手")
    decision = await router.decide_async(None, router.AUTO, "帮我看看这个怎么处理")
    assert decision.agent == "office"
    assert decision.mode == router.MODE_DEFAULT


async def test_hybrid_unknown_agent_falls_back_to_default(monkeypatch):
    monkeypatch.setattr(settings, "AGENT_ROUTING_MODE", "hybrid")
    _fake_complete(monkeypatch, reply='{"agent":"ops","confidence":0.99}')
    decision = await router.decide_async(None, router.AUTO, "帮我看看这个怎么处理")
    assert decision.agent == "office"
    assert decision.mode == router.MODE_DEFAULT


async def test_hybrid_upstream_error_falls_back_to_default(monkeypatch):
    monkeypatch.setattr(settings, "AGENT_ROUTING_MODE", "hybrid")
    _fake_complete(monkeypatch, exc=llm.LLMUpstreamError("中转站不可达"))
    decision = await router.decide_async(None, router.AUTO, "帮我看看这个怎么处理")
    assert decision.agent == "office"
    assert decision.mode == router.MODE_DEFAULT


async def test_llm_timeout_falls_back_within_budget(monkeypatch):
    monkeypatch.setattr(settings, "AGENT_ROUTING_MODE", "hybrid")
    monkeypatch.setattr(settings, "AGENT_ROUTING_LLM_TIMEOUT_SECONDS", 0.05)
    _fake_complete(monkeypatch, reply='{"agent":"coding","confidence":0.9}', delay=1.0)
    started = asyncio.get_running_loop().time()
    decision = await router.decide_async(None, router.AUTO, "帮我看看这个怎么处理")
    elapsed = asyncio.get_running_loop().time() - started
    assert decision.agent == "office"
    assert decision.mode == router.MODE_DEFAULT
    assert elapsed < 0.5


async def test_mock_mode_skips_llm(monkeypatch):
    monkeypatch.setattr(settings, "AGENT_ROUTING_MODE", "hybrid")
    monkeypatch.setattr(settings, "LLM_MOCK", True)
    monkeypatch.setattr(router.llm, "complete", _unreachable)
    decision = await router.decide_async(None, router.AUTO, "帮我看看这个怎么处理")
    assert decision.agent == "office"
    assert decision.mode == router.MODE_DEFAULT


async def test_llm_mode_ignores_rule_signal(monkeypatch):
    monkeypatch.setattr(settings, "AGENT_ROUTING_MODE", "llm")
    _fake_complete(monkeypatch, reply='{"agent":"coding","confidence":0.8}')
    decision = await router.decide_async(None, router.AUTO, "写一封通知邮件，明天开会")
    assert decision.agent == "coding"
    assert decision.mode == router.MODE_LLM


async def test_llm_mode_failure_uses_default_not_rule(monkeypatch):
    monkeypatch.setattr(settings, "AGENT_ROUTING_MODE", "llm")
    _fake_complete(monkeypatch, exc=llm.LLMUpstreamError("中转站不可达"))
    decision = await router.decide_async(None, router.AUTO, "写一封通知邮件，明天开会")
    assert decision.agent == "office"
    assert decision.mode == router.MODE_DEFAULT


async def test_existing_session_never_calls_llm(monkeypatch):
    monkeypatch.setattr(settings, "AGENT_ROUTING_MODE", "hybrid")
    monkeypatch.setattr(router.llm, "complete", _unreachable)
    session = {"assistant_type": "office", "messages": [{"role": "user", "content": "在吗"}]}
    decision = await router.decide_async(session, router.AUTO, "帮我看看这个怎么处理")
    assert decision.agent == "office"
    assert decision.mode == router.MODE_STICKY


async def test_empty_session_first_turn_uses_rules(monkeypatch):
    monkeypatch.setattr(settings, "AGENT_ROUTING_MODE", "hybrid")
    monkeypatch.setattr(router.llm, "complete", _unreachable)
    session = {"assistant_type": "office", "messages": []}
    decision = await router.decide_async(
        session, router.AUTO, "接口报错了，traceback 贴在下面"
    )
    assert decision.agent == "coding"
    assert decision.mode == router.MODE_RULE
    assert decision.switched_from == "office"


async def _unreachable(*args, **kwargs):
    raise AssertionError("不应调用 LLM")
