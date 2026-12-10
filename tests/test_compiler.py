"""Tests for the rule compiler: the prompt, the validation, the cache and the
failure handling. The LLM itself is mocked: these tests check the contract
between Night Watch and the provider.
"""

from __future__ import annotations

import asyncio

import httpx
import pytest

from app import compiler as compiler_module
from app.compiler import CompilationError, RuleCompiler, validate_compiled_rule
from app.keywords import FEATURE_KEYWORDS, keyword_table_markdown


class TestSystemPrompt:
    def test_the_prompt_carries_the_full_keyword_table(self):
        prompt = compiler_module.SYSTEM_PROMPT
        for keyword in FEATURE_KEYWORDS:
            assert keyword in prompt, f"{keyword} is missing from the prompt"

    def test_the_prompt_carries_the_compiled_rule_schema(self):
        prompt = compiler_module.SYSTEM_PROMPT
        assert '"fact"' in prompt
        assert '"op"' in prompt
        assert '"value"' in prompt
        assert '"all"' in prompt
        assert '"any"' in prompt
        assert '"not"' in prompt
        assert '"then"' in prompt
        assert '"stop"' in prompt

    def test_the_prompt_carries_the_desks_conventions(self):
        prompt = compiler_module.SYSTEM_PROMPT
        for phrase in (
            "X or more",
            "at least X",
            "X or less",
            "no more than X",
            "more than X",
            "less than X",
            "is not equal to",
            "is something other than",
            "is one of",
            "is none of",
            "contains any of these, ignoring case",
            "is missing or null",
            "it is not the case that",
            "the number 1",
            "the string",
            "sent by RTGS",
            "elderly customers",
            "aged 60 or more",
            "outgoing payments",
            "the current event also counts",
        ):
            assert phrase in prompt, f"{phrase!r} is missing from the prompt"

    def test_the_prompt_carries_the_outcome_words(self):
        prompt = compiler_module.SYSTEM_PROMPT
        for phrase in (
            "approve",
            "hold",
            "decline",
            "account takeover",
            "mule activity",
            "social engineering scam",
            "card testing",
            "dormant reactivation",
            "no fraud reason",
            "freeze the account",
            "don't check any further rules",
            "keep checking the rest",
        ):
            assert phrase in prompt, f"{phrase!r} is missing from the prompt"

    def test_the_prompt_carries_the_two_p03_examples(self):
        prompt = compiler_module.SYSTEM_PROMPT
        # Both wordings of the P-03 rule, with their compiled JSON.
        assert prompt.count('"f.mins_since_sim_swap"') >= 2
        assert prompt.count('"counterparty.is_new"') >= 2
        assert '"f.failed_logins_45m"' in prompt
        assert '"f.out_count_10m"' in prompt

    def test_the_keyword_table_markdown_lists_every_keyword(self):
        table = keyword_table_markdown()
        for keyword in FEATURE_KEYWORDS:
            assert keyword in table


class TestCompiledRuleValidation:
    def test_a_valid_rule_is_accepted(self):
        rule = {
            "id": "R-1",
            "when": {"fact": "event.amount", "op": "gte", "value": 50000},
            "then": {"decision": "DECLINE", "reason": "ACCOUNT_TAKEOVER", "freeze": True},
            "stop": True,
        }
        assert validate_compiled_rule(rule) == rule

    def test_an_unknown_fact_is_rejected(self):
        rule = {
            "id": "R-1",
            "when": {"fact": "f.not_a_feature", "op": "gte", "value": 1},
            "then": {"decision": "HOLD", "reason": "NONE", "freeze": False},
            "stop": False,
        }
        with pytest.raises(CompilationError):
            validate_compiled_rule(rule)

    def test_an_unknown_operator_is_rejected(self):
        rule = {
            "id": "R-1",
            "when": {"fact": "event.amount", "op": "greater", "value": 1},
            "then": {"decision": "HOLD", "reason": "NONE", "freeze": False},
            "stop": False,
        }
        with pytest.raises(CompilationError):
            validate_compiled_rule(rule)

    def test_an_unknown_decision_is_rejected(self):
        rule = {
            "id": "R-1",
            "when": {"fact": "event.amount", "op": "gte", "value": 1},
            "then": {"decision": "REJECT", "reason": "NONE", "freeze": False},
            "stop": False,
        }
        with pytest.raises(CompilationError):
            validate_compiled_rule(rule)

    def test_an_unknown_reason_is_rejected(self):
        rule = {
            "id": "R-1",
            "when": {"fact": "event.amount", "op": "gte", "value": 1},
            "then": {"decision": "HOLD", "reason": "SOMETHING_ELSE", "freeze": False},
            "stop": False,
        }
        with pytest.raises(CompilationError):
            validate_compiled_rule(rule)

    def test_an_unknown_fact_name_is_allowed_as_an_unknown_slug(self):
        rule = {
            "id": "R-1",
            "when": {"fact": "unknown.risk_score", "op": "gte", "value": 1},
            "then": {"decision": "HOLD", "reason": "NONE", "freeze": False},
            "stop": False,
        }
        assert validate_compiled_rule(rule) == rule

    def test_the_freeze_flag_defaults_to_false(self):
        rule = {
            "id": "R-1",
            "when": {"fact": "event.amount", "op": "gte", "value": 1},
            "then": {"decision": "HOLD", "reason": "NONE"},
            "stop": False,
        }
        assert validate_compiled_rule(rule)["then"]["freeze"] is False


class TestCompilerWithAMockedProvider:
    """The LLM call, the cache and the failure handling."""

    def _ruleset(self, *texts):
        return {
            "version": "R-1",
            "default": {"decision": "APPROVE", "reason": "NONE"},
            "rules": [
                {"id": f"R-{i}", "priority": 10 * (i + 1), "enabled": True, "text": text}
                for i, text in enumerate(texts)
            ],
        }

    async def test_a_ruleset_is_compiled_and_cached(self, monkeypatch):
        calls: list[str] = []

        async def fake_call(client, rule_id, text):
            calls.append(rule_id)
            return {
                "id": rule_id,
                "when": {"fact": "event.amount", "op": "gte", "value": 1},
                "then": {"decision": "DECLINE", "reason": "MULE_ACTIVITY", "freeze": False},
                "stop": True,
            }

        monkeypatch.setattr(compiler_module, "_call_llm", fake_call)
        monkeypatch.setattr(compiler_module, "LLM_API_KEY", "test-key")

        compiler = RuleCompiler()
        compiled = await compiler.compile_ruleset(self._ruleset("cache one", "cache two"))
        assert len(compiled) == 2
        assert calls == ["R-0", "R-1"]

        # The second compilation of the same text hits the cache.
        await compiler.compile_ruleset(self._ruleset("cache one", "cache two"))
        assert calls == ["R-0", "R-1"]

    async def test_the_cache_is_shared_across_compilers(self, monkeypatch):
        calls: list[str] = []

        async def fake_call(client, rule_id, text):
            calls.append(rule_id)
            return {
                "id": rule_id,
                "when": {"fact": "event.amount", "op": "gte", "value": 1},
                "then": {"decision": "DECLINE", "reason": "MULE_ACTIVITY", "freeze": False},
                "stop": True,
            }

        monkeypatch.setattr(compiler_module, "_call_llm", fake_call)
        monkeypatch.setattr(compiler_module, "LLM_API_KEY", "test-key")

        await RuleCompiler().compile_ruleset(self._ruleset("shared text"))
        await RuleCompiler().compile_ruleset(self._ruleset("shared text"))
        assert calls == ["R-0"]

    async def test_a_failing_rule_fails_the_ruleset(self, monkeypatch):
        async def fake_call(client, rule_id, text):
            if rule_id == "R-1":
                raise httpx.ConnectError("boom")
            return {
                "id": rule_id,
                "when": {"fact": "event.amount", "op": "gte", "value": 1},
                "then": {"decision": "DECLINE", "reason": "MULE_ACTIVITY", "freeze": False},
                "stop": True,
            }

        monkeypatch.setattr(compiler_module, "_call_llm", fake_call)
        monkeypatch.setattr(compiler_module, "LLM_API_KEY", "test-key")

        with pytest.raises(CompilationError):
            await RuleCompiler().compile_ruleset(self._ruleset("fail one", "fail two"))

    async def test_a_disabled_rule_is_not_compiled(self, monkeypatch):
        calls: list[str] = []

        async def fake_call(client, rule_id, text):
            calls.append(rule_id)
            return {
                "id": rule_id,
                "when": {"fact": "event.amount", "op": "gte", "value": 1},
                "then": {"decision": "DECLINE", "reason": "MULE_ACTIVITY", "freeze": False},
                "stop": True,
            }

        monkeypatch.setattr(compiler_module, "_call_llm", fake_call)
        monkeypatch.setattr(compiler_module, "LLM_API_KEY", "test-key")

        ruleset = self._ruleset("one")
        ruleset["rules"][0]["enabled"] = False
        compiled = await RuleCompiler().compile_ruleset(ruleset)
        assert compiled == []
        assert calls == []

    async def test_one_retry_is_made(self, monkeypatch):
        attempts = {"n": 0}

        async def fake_call(client, rule_id, text):
            attempts["n"] += 1
            if attempts["n"] == 1:
                raise httpx.ReadTimeout("slow")
            return {
                "id": rule_id,
                "when": {"fact": "event.amount", "op": "gte", "value": 1},
                "then": {"decision": "DECLINE", "reason": "MULE_ACTIVITY", "freeze": False},
                "stop": True,
            }

        monkeypatch.setattr(compiler_module, "_call_llm", fake_call)
        monkeypatch.setattr(compiler_module, "LLM_API_KEY", "test-key")
        monkeypatch.setattr(compiler_module, "TOTAL_BUDGET_S", 6.5)
        monkeypatch.setattr(compiler_module, "CALL_TIMEOUT_S", 5.0)

        compiled = await RuleCompiler().compile_ruleset(self._ruleset("retry text"))
        assert len(compiled) == 1
        assert attempts["n"] == 2

    async def test_the_offline_compiler_is_used_when_the_llm_fails(self, monkeypatch):
        """A provider outage must not turn every rule update into a 422."""
        attempts = {"n": 0}

        async def failing_call(client, rule_id, text):
            attempts["n"] += 1
            raise httpx.ReadTimeout("slow")

        monkeypatch.setattr(compiler_module, "_call_llm", failing_call)
        monkeypatch.setattr(compiler_module, "LLM_API_KEY", "test-key")
        monkeypatch.setattr(compiler_module, "TOTAL_BUDGET_S", 6.5)
        monkeypatch.setattr(compiler_module, "CALL_TIMEOUT_S", 5.0)

        # The local compiler knows this text (it is a P-03 rule).
        known_text = (
            "If the customer has failed to log in 2 or more times in the 45 minutes "
            "before this event, and their SIM was swapped 60 minutes ago or less, "
            "hold it for the analysts as an account takeover, and keep checking the "
            "rest."
        )
        ruleset = {
            "version": "R-1",
            "default": {"decision": "APPROVE", "reason": "NONE"},
            "rules": [
                {
                    "id": "R-ATO-03",
                    "priority": 20,
                    "enabled": True,
                    "text": known_text,
                }
            ],
        }

        compiled = await RuleCompiler().compile_ruleset(ruleset)
        assert len(compiled) == 1
        # The LLM was tried twice: the call and its one retry.
        assert attempts["n"] == 2
        # The offline compiler answered, so the ruleset still compiled.
        assert compiled[0]["then"]["decision"] == "HOLD"
        assert compiled[0]["then"]["reason"] == "ACCOUNT_TAKEOVER"

    async def test_a_failed_llm_and_an_unknown_text_still_fail(self, monkeypatch):
        """With no offline answer either, the rule still fails to compile."""

        async def failing_call(client, rule_id, text):
            raise httpx.ReadTimeout("slow")

        monkeypatch.setattr(compiler_module, "_call_llm", failing_call)
        monkeypatch.setattr(compiler_module, "LLM_API_KEY", "test-key")
        monkeypatch.setattr(compiler_module, "TOTAL_BUDGET_S", 6.5)
        monkeypatch.setattr(compiler_module, "CALL_TIMEOUT_S", 5.0)

        ruleset = {
            "version": "R-1",
            "default": {"decision": "APPROVE", "reason": "NONE"},
            "rules": [
                {
                    "id": "R-UNKNOWN",
                    "priority": 10,
                    "enabled": True,
                    "text": "a rule text the offline compiler has never seen",
                }
            ],
        }

        with pytest.raises(CompilationError):
            await RuleCompiler().compile_ruleset(ruleset)


class TestJsonParsing:
    def test_a_plain_json_object_is_parsed(self):
        payload = compiler_module._parse_json_object('{"id": "R-1"}')
        assert payload == {"id": "R-1"}

    def test_a_fenced_json_object_is_parsed(self):
        payload = compiler_module._parse_json_object('```json\n{"id": "R-1"}\n```')
        assert payload == {"id": "R-1"}

    def test_json_around_text_is_parsed(self):
        payload = compiler_module._parse_json_object('Here it is: {"id": "R-1"} done')
        assert payload == {"id": "R-1"}

    def test_a_non_json_answer_is_rejected(self):
        with pytest.raises(CompilationError):
            compiler_module._parse_json_object("I cannot do that")

    def test_a_json_array_is_rejected(self):
        with pytest.raises(CompilationError):
            compiler_module._parse_json_object("[1, 2, 3]")


class TestRequestShape:
    def test_the_anthropic_request_carries_the_system_prompt(self, monkeypatch):
        monkeypatch.setattr(compiler_module, "LLM_API_STYLE", "anthropic")
        request = compiler_module._build_request("R-1", "some text")
        assert request["system"] == compiler_module.SYSTEM_PROMPT
        assert request["temperature"] == 0
        assert request["messages"][0]["role"] == "user"
        assert "some text" in request["messages"][0]["content"]

    def test_the_anthropic_response_is_extracted(self, monkeypatch):
        monkeypatch.setattr(compiler_module, "LLM_API_STYLE", "anthropic")
        payload = {"content": [{"type": "text", "text": '{"id": "R-1"}'}]}
        assert compiler_module._extract_text(payload) == '{"id": "R-1"}'

    def test_the_openai_response_is_extracted(self, monkeypatch):
        monkeypatch.setattr(compiler_module, "LLM_API_STYLE", "openai")
        payload = {"choices": [{"message": {"content": '{"id": "R-1"}'}}]}
        assert compiler_module._extract_text(payload) == '{"id": "R-1"}'

    def test_the_openai_response_accepts_content_parts(self, monkeypatch):
        monkeypatch.setattr(compiler_module, "LLM_API_STYLE", "openai")
        payload = {"choices": [{"message": {"content": [{"type": "text", "text": '{"id": "R-1"}'}]}}]}
        assert compiler_module._extract_text(payload) == '{"id": "R-1"}'

    def test_the_openai_request_carries_the_system_prompt(self, monkeypatch):
        monkeypatch.setattr(compiler_module, "LLM_API_STYLE", "openai")
        request = compiler_module._build_request("R-1", "some text")
        assert request["messages"][0]["role"] == "system"
        assert request["messages"][0]["content"] == compiler_module.SYSTEM_PROMPT
        assert request["temperature"] == 0

    def test_the_url_follows_the_api_style(self, monkeypatch):
        """openai posts to {base}/chat/completions, anthropic to {base}/v1/messages."""
        monkeypatch.setattr(compiler_module, "LLM_API_STYLE", "openai")
        monkeypatch.setattr(compiler_module, "LLM_BASE_URL", "https://example.test/api/v1")
        seen = {}
        async def fake_post(url, **kwargs):
            seen["url"] = url
            seen["headers"] = kwargs.get("headers", {})

            class FakeResponse:
                status_code = 200
                def json(self):
                    if compiler_module.LLM_API_STYLE == "anthropic":
                        return {"content": [{"type": "text", "text": '{"id": "R-1"}'}]}
                    return {"choices": [{"message": {"content": '{"id": "R-1"}'}}]}
            return FakeResponse()
        class FakeClient:
            post = staticmethod(fake_post)
        asyncio.run(compiler_module._call_llm(FakeClient(), "R-1", "text"))
        assert seen["url"] == "https://example.test/api/v1/chat/completions"
        assert seen["headers"]["authorization"] == f"Bearer {compiler_module.LLM_API_KEY}"

        monkeypatch.setattr(compiler_module, "LLM_API_STYLE", "anthropic")
        asyncio.run(compiler_module._call_llm(FakeClient(), "R-1", "text"))
        assert seen["url"] == "https://example.test/api/v1/v1/messages"
        assert seen["headers"]["x-api-key"] == compiler_module.LLM_API_KEY
        assert seen["headers"]["anthropic-version"] == "2023-06-01"
