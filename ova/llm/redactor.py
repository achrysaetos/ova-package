"""Redactor — scrubs payloads before they go to any LLM.

Enforces the exfiltration policy from `.ova/policy.toml`. Runs BEFORE every
LLM call (invoked by `ova.llm.gateway.LLMGateway`). This is the security
chokepoint that prevents secrets and blocked-file contents from leaving the
machine in `redacted` mode, and that prevents hallucinated citations from
reaching the receipt.
"""

from __future__ import annotations

import fnmatch
import os
import re

from ova.config import PolicyConfig


def _label_for_pattern(pattern: str) -> str:
    """Infer a redaction label from a secret-pattern's text.

    The patterns in `DEFAULT_SECRET_PATTERNS` are regex strings whose leading
    literal prefix identifies the secret type. We map that prefix to a stable
    label so the redacted output is self-describing
    (`[REDACTED:anthropic_key]`, etc.). Patterns we don't recognise get the
    generic `[REDACTED:secret]` label.
    """
    if pattern.startswith("sk-ant-"):
        return "anthropic_key"
    if pattern.startswith("sk-"):
        return "openai_key"
    if pattern.startswith("ghp_") or pattern.startswith("gho_"):
        return "github_token"
    if pattern.startswith("AKIA"):
        return "aws_key"
    if pattern.startswith("xox"):
        return "slack_token"
    if "PRIVATE KEY" in pattern:
        return "private_key"
    return "secret"


class Redactor:
    """Scrubs secrets and blocked-file content from LLM payloads."""

    def __init__(self, policy: PolicyConfig) -> None:
        self.policy = policy
        # Pre-compile patterns once; (compiled_regex, label) pairs applied in
        # policy order so that more-specific patterns (e.g. sk-ant-) run before
        # less-specific ones (e.g. sk-).
        self._compiled: list[tuple[re.Pattern[str], str]] = [
            (re.compile(p), _label_for_pattern(p)) for p in policy.secret_patterns
        ]

    def redact_text(self, text: str) -> str:
        """Scrub secrets from a text string.

        - `local_only` mode: everything is replaced with a single marker —
          nothing should ever reach an LLM, but this guards against callers
          that redact-then-print.
        - `full` mode: the user opted out of scrubbing; return text unchanged.
        - `redacted` mode (default): replace each secret match with
          `[REDACTED:<type>]`, where `<type>` is inferred from the pattern.
        """
        if self.policy.exfiltration_mode == "local_only":
            return "[REDACTED: local_only mode]"
        if self.policy.exfiltration_mode == "full":
            return text

        out = text
        for regex, label in self._compiled:
            out = regex.sub(f"[REDACTED:{label}]", out)
        return out

    def redact_payload(self, payload: dict) -> dict:
        """Recursively redact all string values in a dict.

        Walks nested dicts and lists. Returns a new structure; the input is
        never mutated.
        """
        return self._redact_value(payload)  # type: ignore[return-value]

    def _redact_value(self, value):
        if isinstance(value, str):
            return self.redact_text(value)
        if isinstance(value, dict):
            return {k: self._redact_value(v) for k, v in value.items()}
        if isinstance(value, list):
            return [self._redact_value(v) for v in value]
        return value

    def should_send_file(self, path: str) -> bool:
        """Check if a file path may be included in LLM context.

        Returns False if the path (or its basename) matches any glob in
        `policy.file_blocklist`. Matching on the basename too means a nested
        `.env` like `config/.env` is still blocked.
        """
        basename = os.path.basename(path)
        for pattern in self.policy.file_blocklist:
            if fnmatch.fnmatch(path, pattern) or fnmatch.fnmatch(basename, pattern):
                return False
        return True

    def redact_file_content(self, path: str, content: str) -> str:
        """Redact file contents for LLM context.

        Blocked files (per `should_send_file`) are replaced wholesale with
        `[REDACTED: blocked file]` — their contents never leave the machine,
        even if they also happen to contain non-secret text. Allowed files are
        passed through `redact_text` so any embedded secrets are still scrubbed.
        """
        if not self.should_send_file(path):
            return "[REDACTED: blocked file]"
        return self.redact_text(content)

    def validate_source_uris(
        self, uris: list[str], known_uris: set[str]
    ) -> list[str]:
        """Drop any URI not in `known_uris`.

        Guards against hallucinated citations: the LLM (or a memory adapter)
        may invent `file:line` refs; only URIs we can resolve against the
        index are kept. Input order is preserved; the input list is not mutated.
        """
        return [u for u in uris if u in known_uris]
