"""Tests for ova.llm.redactor.Redactor — the exfiltration-policy chokepoint."""

from __future__ import annotations

import copy

import pytest

from ova.config import DEFAULT_FILE_BLOCKLIST, DEFAULT_SECRET_PATTERNS, PolicyConfig
from ova.llm.redactor import Redactor


@pytest.fixture
def redacted_policy() -> PolicyConfig:
    return PolicyConfig(
        exfiltration_mode="redacted",
        secret_patterns=list(DEFAULT_SECRET_PATTERNS),
        file_blocklist=list(DEFAULT_FILE_BLOCKLIST),
    )


@pytest.fixture
def redactor(redacted_policy: PolicyConfig) -> Redactor:
    return Redactor(redacted_policy)


# ── redact_text: secret scrubbing ───────────────────────────────────────────


class TestRedactText:
    def test_scrubs_anthropic_key(self, redactor: Redactor) -> None:
        text = "my key is sk-ant-api03-abcdef123456 and that's it"
        out = redactor.redact_text(text)
        assert "sk-ant-api03-abcdef123456" not in out
        assert "[REDACTED:anthropic_key]" in out

    def test_scrubs_openai_key(self, redactor: Redactor) -> None:
        text = "openai key sk-abcdef123456XYZxyz here"
        out = redactor.redact_text(text)
        assert "sk-abcdef123456XYZxyz" not in out
        assert "[REDACTED:openai_key]" in out

    def test_scrubs_github_pat(self, redactor: Redactor) -> None:
        text = "ghp_abcdefghijklmnopqrstuvwxyz1234"
        out = redactor.redact_text(text)
        assert "ghp_abcdefghijklmnopqrstuvwxyz1234" not in out
        assert "[REDACTED:github_token]" in out

    def test_scrubs_github_oauth_token(self, redactor: Redactor) -> None:
        text = "gho_abcdefghijklmnopqrstuvwxyz1234"
        out = redactor.redact_text(text)
        assert "gho_abcdefghijklmnopqrstuvwxyz1234" not in out
        assert "[REDACTED:github_token]" in out

    def test_scrubs_aws_key(self, redactor: Redactor) -> None:
        text = "aws AKIAIOSFODNN7EXAMPLE here"
        out = redactor.redact_text(text)
        assert "AKIAIOSFODNN7EXAMPLE" not in out
        assert "[REDACTED:aws_key]" in out

    def test_scrubs_slack_token(self, redactor: Redactor) -> None:
        text = "slack xoxb-1234567890-abcdef"
        out = redactor.redact_text(text)
        assert "xoxb-1234567890-abcdef" not in out
        assert "[REDACTED:slack_token]" in out

    def test_scrubs_pem_private_key_block(self, redactor: Redactor) -> None:
        text = (
            "-----BEGIN RSA PRIVATE KEY-----\n"
            "MIIEpAIBAAKCAQEA...\n"
            "-----END RSA PRIVATE KEY-----\n"
        )
        out = redactor.redact_text(text)
        assert "BEGIN RSA PRIVATE KEY" not in out
        assert "[REDACTED:private_key]" in out

    def test_keeps_non_secret_text(self, redactor: Redactor) -> None:
        text = "the throttle window is 60s and the key is email-hash"
        out = redactor.redact_text(text)
        assert out == text

    def test_scrubs_multiple_secrets_in_one_string(self, redactor: Redactor) -> None:
        text = "pat=ghp_abcdefghijklmnopqrstuvwxyz1234 aws=AKIAIOSFODNN7EXAMPLE"
        out = redactor.redact_text(text)
        assert "ghp_abcdefghijklmnopqrstuvwxyz1234" not in out
        assert "AKIAIOSFODNN7EXAMPLE" not in out
        assert "[REDACTED:github_token]" in out
        assert "[REDACTED:aws_key]" in out

    def test_full_mode_returns_text_unchanged(self) -> None:
        policy = PolicyConfig(
            exfiltration_mode="full",
            secret_patterns=list(DEFAULT_SECRET_PATTERNS),
            file_blocklist=list(DEFAULT_FILE_BLOCKLIST),
        )
        r = Redactor(policy)
        text = "secret sk-ant-api03-abcdef123456 here"
        assert r.redact_text(text) == text

    def test_local_only_mode_returns_marker_for_everything(self) -> None:
        policy = PolicyConfig(
            exfiltration_mode="local_only",
            secret_patterns=list(DEFAULT_SECRET_PATTERNS),
            file_blocklist=list(DEFAULT_FILE_BLOCKLIST),
        )
        r = Redactor(policy)
        text = "anything at all, even without secrets"
        assert r.redact_text(text) == "[REDACTED: local_only mode]"

    def test_unknown_pattern_gets_generic_secret_label(self) -> None:
        policy = PolicyConfig(
            exfiltration_mode="redacted",
            secret_patterns=[r"CUSTOM_SECRET_[A-Z0-9]+"],
            file_blocklist=[],
        )
        r = Redactor(policy)
        out = r.redact_text("token CUSTOM_SECRET_ABC123 here")
        assert "CUSTOM_SECRET_ABC123" not in out
        assert "[REDACTED:secret]" in out


# ── redact_payload: recursive dict/list scrubbing ───────────────────────────


class TestRedactPayload:
    def test_redacts_strings_in_flat_dict(self, redactor: Redactor) -> None:
        payload = {"key": "sk-ant-api03-abcdef123456", "safe": "hello"}
        out = redactor.redact_payload(payload)
        assert out["key"] == "[REDACTED:anthropic_key]"
        assert out["safe"] == "hello"

    def test_redacts_nested_dicts(self, redactor: Redactor) -> None:
        payload = {"outer": {"inner": "sk-ant-api03-abcdef123456"}}
        out = redactor.redact_payload(payload)
        assert out["outer"]["inner"] == "[REDACTED:anthropic_key]"

    def test_redacts_strings_in_lists(self, redactor: Redactor) -> None:
        payload = {"keys": ["sk-ant-api03-abcdef123456", "safe"]}
        out = redactor.redact_payload(payload)
        assert out["keys"] == ["[REDACTED:anthropic_key]", "safe"]

    def test_redacts_deeply_nested_structures(self, redactor: Redactor) -> None:
        payload = {"data": [{"items": [{"k": "AKIAIOSFODNN7EXAMPLE"}]}]}
        out = redactor.redact_payload(payload)
        assert out["data"][0]["items"][0]["k"] == "[REDACTED:aws_key]"

    def test_does_not_mutate_input(self, redactor: Redactor) -> None:
        payload = {
            "key": "sk-ant-api03-abcdef123456",
            "nested": {"k": "ghp_abcdefghijklmnopqrstuvwxyz1234"},
        }
        original = copy.deepcopy(payload)
        redactor.redact_payload(payload)
        assert payload == original

    def test_preserves_non_string_values(self, redactor: Redactor) -> None:
        payload = {"count": 42, "flag": True, "none": None, "ratio": 3.14}
        out = redactor.redact_payload(payload)
        assert out == payload


# ── should_send_file: file blocklist ────────────────────────────────────────


class TestShouldSendFile:
    @pytest.mark.parametrize(
        "path",
        [".env", "foo.key", "bar.pem", "secrets.json", ".credentials.yaml", ".gitignore"],
    )
    def test_blocks_denylisted(self, redactor: Redactor, path: str) -> None:
        assert redactor.should_send_file(path) is False

    @pytest.mark.parametrize("path", ["src/app.ts", "lib/utils.py", "README.md"])
    def test_allows_normal_files(self, redactor: Redactor, path: str) -> None:
        assert redactor.should_send_file(path) is True

    def test_blocks_nested_env_by_basename(self, redactor: Redactor) -> None:
        assert redactor.should_send_file("config/.env") is False

    def test_blocks_nested_key_by_basename(self, redactor: Redactor) -> None:
        assert redactor.should_send_file("certs/server.pem") is False


# ── redact_file_content: blocklist + redaction composition ──────────────────


class TestRedactFileContent:
    def test_blocked_file_returns_marker_regardless_of_content(
        self, redactor: Redactor
    ) -> None:
        out = redactor.redact_file_content(
            ".env", "ANTHROPIC_API_KEY=sk-ant-api03-abcdef123456"
        )
        assert out == "[REDACTED: blocked file]"

    def test_blocked_file_does_not_leak_secrets(self, redactor: Redactor) -> None:
        out = redactor.redact_file_content(
            "id_rsa.pem", "-----BEGIN RSA PRIVATE KEY-----\nsecretdata\n"
        )
        assert out == "[REDACTED: blocked file]"
        assert "PRIVATE KEY" not in out

    def test_allowed_file_redacts_secrets_keeps_rest(self, redactor: Redactor) -> None:
        content = "const key = 'sk-ant-api03-abcdef123456';\nconst window = 60;\n"
        out = redactor.redact_file_content("src/auth.ts", content)
        assert "[REDACTED:anthropic_key]" in out
        assert "sk-ant-api03-abcdef123456" not in out
        assert "const window = 60;" in out

    def test_allowed_file_no_secrets_returns_unchanged(self, redactor: Redactor) -> None:
        content = "export function main() { return 42; }"
        assert redactor.redact_file_content("src/app.ts", content) == content


# ── validate_source_uris: hallucinated-citation guard ───────────────────────


class TestValidateSourceUris:
    def test_drops_unknown_uris(self, redactor: Redactor) -> None:
        known = {"src/auth.ts:12", "PR #123", "INC-7"}
        uris = ["src/auth.ts:12", "src/fake.ts:99", "PR #123", "hallucinated/file.go:1"]
        out = redactor.validate_source_uris(uris, known)
        assert out == ["src/auth.ts:12", "PR #123"]

    def test_empty_when_none_known(self, redactor: Redactor) -> None:
        out = redactor.validate_source_uris(["a", "b"], set())
        assert out == []

    def test_preserves_input_order(self, redactor: Redactor) -> None:
        known = {"b", "c"}
        out = redactor.validate_source_uris(["c", "a", "b"], known)
        assert out == ["c", "b"]

    def test_does_not_mutate_input_list(self, redactor: Redactor) -> None:
        known = {"a"}
        uris = ["a", "b", "c"]
        redactor.validate_source_uris(uris, known)
        assert uris == ["a", "b", "c"]
