"""Tests for ova.llm.gateway.LLMGateway — the single chokepoint for LLM calls."""

from __future__ import annotations

import sys
from unittest.mock import MagicMock

import pytest

from ova.config import (
    DEFAULT_FILE_BLOCKLIST,
    DEFAULT_SECRET_PATTERNS,
    Config,
    LLMConfig,
    PolicyConfig,
)
from ova.llm.gateway import LLMGateway


@pytest.fixture
def llm_config() -> LLMConfig:
    return LLMConfig(
        mode="llm",
        provider="anthropic",
        model="claude-sonnet-4-20250514",
        api_key_env="ANTHROPIC_API_KEY",
    )


@pytest.fixture
def redacted_policy() -> PolicyConfig:
    return PolicyConfig(
        exfiltration_mode="redacted",
        secret_patterns=list(DEFAULT_SECRET_PATTERNS),
        file_blocklist=list(DEFAULT_FILE_BLOCKLIST),
    )


@pytest.fixture
def local_only_policy() -> PolicyConfig:
    return PolicyConfig(
        exfiltration_mode="local_only",
        secret_patterns=list(DEFAULT_SECRET_PATTERNS),
        file_blocklist=list(DEFAULT_FILE_BLOCKLIST),
    )


@pytest.fixture
def gateway(llm_config: LLMConfig, redacted_policy: PolicyConfig) -> LLMGateway:
    return LLMGateway(Config(llm=llm_config, policy=redacted_policy))


@pytest.fixture
def openai_gateway(redacted_policy: PolicyConfig) -> LLMGateway:
    return LLMGateway(
        Config(
            llm=LLMConfig(
                mode="llm",
                provider="openai",
                model="gpt-4o",
                api_key_env="OPENAI_API_KEY",
            ),
            policy=redacted_policy,
        )
    )


@pytest.fixture
def ollama_gateway(redacted_policy: PolicyConfig) -> LLMGateway:
    return LLMGateway(
        Config(
            llm=LLMConfig(
                mode="local",
                provider="ollama",
                model="llama3",
                api_key_env="OLLAMA_API_KEY",
            ),
            policy=redacted_policy,
        )
    )


def _local_only(config: Config) -> LLMGateway:
    """A gateway whose policy is local_only — never allowed to call out."""
    return LLMGateway(config)


# ── dry_run ─────────────────────────────────────────────────────────────────


class TestDryRun:
    def test_returns_redacted_preview_without_api_call(
        self, gateway: LLMGateway, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def _boom(*a, **k):
            raise AssertionError("dry_run must not call the provider")

        monkeypatch.setattr(gateway, "_call_provider", _boom)
        system = "You are a contract compiler. sk-ant-api03-abcdef123456"
        payload = {"intent": "do thing", "key": "ghp_abcdefghijklmnopqrstuvwxyz1234"}
        out = gateway.dry_run(system, payload)

        assert isinstance(out, dict)
        for key in ("redacted_system", "redacted_payload", "provider", "model", "estimated_tokens"):
            assert key in out, f"missing key: {key}"

        assert "sk-ant-api03-abcdef123456" not in out["redacted_system"]
        assert "[REDACTED:anthropic_key]" in out["redacted_system"]
        assert "ghp_abcdefghijklmnopqrstuvwxyz1234" not in str(out["redacted_payload"])
        assert "[REDACTED:github_token]" in str(out["redacted_payload"])
        assert out["provider"] == "anthropic"
        assert out["model"] == "claude-sonnet-4-20250514"

    def test_shows_redacted_system_and_payload(self, gateway: LLMGateway) -> None:
        system = "system sk-ant-api03-abcdef123456"
        payload = {"a": {"b": ["sk-abcdef123456XYZxyz"]}}
        out = gateway.dry_run(system, payload)
        assert out["redacted_system"] == "system [REDACTED:anthropic_key]"
        assert out["redacted_payload"] == {"a": {"b": ["[REDACTED:openai_key]"]}}

    def test_estimated_tokens_tracks_redacted_payload_size(
        self, gateway: LLMGateway
    ) -> None:
        out = gateway.dry_run("system", {"intent": "x" * 100})
        assert isinstance(out["estimated_tokens"], int)
        assert out["estimated_tokens"] == len(str(out["redacted_payload"])) // 4


# ── call ────────────────────────────────────────────────────────────────────


class TestCall:
    def test_template_mode_raises(
        self, redacted_policy: PolicyConfig
    ) -> None:
        gw = LLMGateway(
            Config(
                llm=LLMConfig(
                    mode="template",
                    provider="anthropic",
                    api_key_env="ANTHROPIC_API_KEY",
                ),
                policy=redacted_policy,
            )
        )
        with pytest.raises(ValueError, match="template mode"):
            gw.call("system", {"intent": "x"})

    def test_local_only_mode_raises(
        self, redacted_policy: PolicyConfig, local_only_policy: PolicyConfig
    ) -> None:
        gw = LLMGateway(
            Config(
                llm=LLMConfig(
                    mode="llm",
                    provider="anthropic",
                    api_key_env="ANTHROPIC_API_KEY",
                ),
                policy=local_only_policy,
            )
        )
        with pytest.raises(ValueError, match="Local-only"):
            gw.call("system", {"intent": "x"})

    def test_dry_run_true_returns_dict(self, gateway: LLMGateway) -> None:
        out = gateway.call(
            "system sk-ant-api03-abcdef123456",
            {"k": "sk-ant-api03-abcdef123456"},
            dry_run=True,
        )
        assert isinstance(out, dict)
        assert out["redacted_system"] == "system [REDACTED:anthropic_key]"
        assert out["redacted_payload"] == {"k": "[REDACTED:anthropic_key]"}

    def test_call_redacts_before_calling_provider(
        self, gateway: LLMGateway, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        captured: dict = {}

        def fake_provider(system: str, payload: dict) -> str:
            captured["system"] = system
            captured["payload"] = payload
            return "LLM RESPONSE"

        monkeypatch.setattr(gateway, "_call_provider", fake_provider)
        resp = gateway.call(
            "system sk-ant-api03-abcdef123456",
            {"k": "sk-ant-api03-abcdef123456"},
        )
        assert resp == "LLM RESPONSE"
        # The provider only ever sees redacted input.
        assert "sk-ant-api03-abcdef123456" not in captured["system"]
        assert captured["payload"] == {"k": "[REDACTED:anthropic_key]"}

    def test_call_returns_provider_response_string(
        self, gateway: LLMGateway, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(gateway, "_call_provider", lambda *a, **k: "raw llm text")
        out = gateway.call("system", {"intent": "x"})
        assert out == "raw llm text"
        assert isinstance(out, str)


# ── is_available ────────────────────────────────────────────────────────────


class TestIsAvailable:
    def test_false_for_template_mode(
        self, redacted_policy: PolicyConfig, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
        gw = LLMGateway(
            Config(
                llm=LLMConfig(
                    mode="template",
                    provider="anthropic",
                    api_key_env="ANTHROPIC_API_KEY",
                ),
                policy=redacted_policy,
            )
        )
        assert gw.is_available() is False

    def test_false_for_local_only(
        self, local_only_policy: PolicyConfig, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
        gw = LLMGateway(
            Config(
                llm=LLMConfig(
                    mode="llm",
                    provider="anthropic",
                    api_key_env="ANTHROPIC_API_KEY",
                ),
                policy=local_only_policy,
            )
        )
        assert gw.is_available() is False

    def test_false_when_no_api_key_in_env(
        self, gateway: LLMGateway, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
        assert gateway.is_available() is False

    def test_true_when_api_key_set(
        self, gateway: LLMGateway, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
        assert gateway.is_available() is True

    def test_true_for_ollama_without_api_key(
        self, redacted_policy: PolicyConfig, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv("OLLAMA_API_KEY", raising=False)
        gw = LLMGateway(
            Config(
                llm=LLMConfig(
                    mode="local",
                    provider="ollama",
                    model="llama3",
                    api_key_env="OLLAMA_API_KEY",
                ),
                policy=redacted_policy,
            )
        )
        assert gw.is_available() is True


# ── provider timeouts ────────────────────────────────────────────────────────


def _fake_anthropic_module() -> MagicMock:
    """A fake `anthropic` module capturing the create() kwargs."""
    fake = MagicMock()

    class APITimeoutError(Exception):
        pass

    fake.APITimeoutError = APITimeoutError

    def _create(**kwargs):
        msg = MagicMock()
        msg.content = [MagicMock(text="llm response")]
        return msg

    fake.Anthropic.return_value.messages.create.side_effect = _create
    return fake


def _fake_openai_module() -> MagicMock:
    """A fake `openai` module capturing the create() kwargs."""
    fake = MagicMock()

    class APITimeoutError(Exception):
        pass

    fake.APITimeoutError = APITimeoutError

    def _create(**kwargs):
        resp = MagicMock()
        resp.choices = [MagicMock()]
        resp.choices[0].message.content = "llm response"
        return resp

    fake.OpenAI.return_value.chat.completions.create.side_effect = _create
    return fake


class TestProviderTimeouts:
    def test_anthropic_create_passes_timeout_60(
        self, gateway: LLMGateway, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fake = _fake_anthropic_module()
        monkeypatch.setitem(sys.modules, "anthropic", fake)
        out = gateway._call_anthropic("system", {"intent": "x"})
        assert out == "llm response"
        _, kwargs = fake.Anthropic.return_value.messages.create.call_args
        assert kwargs.get("timeout") == 60

    def test_anthropic_raises_timeout_error_on_api_timeout(
        self, gateway: LLMGateway, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fake = _fake_anthropic_module()
        fake.Anthropic.return_value.messages.create.side_effect = fake.APITimeoutError(
            "timed out"
        )
        monkeypatch.setitem(sys.modules, "anthropic", fake)
        with pytest.raises(TimeoutError, match="timed out"):
            gateway._call_anthropic("system", {"intent": "x"})

    def test_openai_create_passes_timeout_60(
        self, openai_gateway: LLMGateway, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fake = _fake_openai_module()
        monkeypatch.setitem(sys.modules, "openai", fake)
        out = openai_gateway._call_openai("system", {"intent": "x"})
        assert out == "llm response"
        _, kwargs = fake.OpenAI.return_value.chat.completions.create.call_args
        assert kwargs.get("timeout") == 60

    def test_openai_raises_timeout_error_on_api_timeout(
        self, openai_gateway: LLMGateway, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fake = _fake_openai_module()
        fake.OpenAI.return_value.chat.completions.create.side_effect = fake.APITimeoutError(
            "timed out"
        )
        monkeypatch.setitem(sys.modules, "openai", fake)
        with pytest.raises(TimeoutError, match="timed out"):
            openai_gateway._call_openai("system", {"intent": "x"})

    def test_ollama_create_passes_timeout_60(
        self, ollama_gateway: LLMGateway, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fake = _fake_openai_module()
        monkeypatch.setitem(sys.modules, "openai", fake)
        out = ollama_gateway._call_ollama("system", {"intent": "x"})
        assert out == "llm response"
        _, kwargs = fake.OpenAI.return_value.chat.completions.create.call_args
        assert kwargs.get("timeout") == 60
