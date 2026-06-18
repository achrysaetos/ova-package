"""LLM Gateway — the single chokepoint for every LLM call in OVA.

The gateway always runs the Redactor before sending anything to a provider.
No other module is allowed to call an LLM directly. The redacted payload is
the only thing that ever crosses this boundary.

Provider SDKs (`anthropic`, `openai`) are lazy-imported inside the provider
methods so `ova-core` stays lightweight and so `template` / `local_only` mode
never requires the SDK to be installed.
"""

from __future__ import annotations

import json
import os

from ova.config import Config
from ova.llm.redactor import Redactor


class LLMGateway:
    """Single chokepoint for all LLM calls. Redacts before sending."""

    def __init__(self, config: Config) -> None:
        self.config = config
        self.redactor = Redactor(config.policy)

    def call(
        self,
        system_prompt: str,
        user_payload: dict,
        dry_run: bool = False,
    ) -> str | dict:
        """Run the redactor, then either preview or send the payload.

        Raises `ValueError` if the config forbids LLM calls entirely
        (`mode == "template"` or `exfiltration_mode == "local_only"`).

        With `dry_run=True`, returns a redaction-preview dict and makes no
        API call — this is the `--dry-run-llm` flag from the privacy policy.
        With `dry_run=False`, calls the configured provider and returns its
        response text.
        """
        if self.config.llm.mode == "template":
            raise ValueError("LLM not available — use --template mode")
        if self.config.policy.exfiltration_mode == "local_only":
            raise ValueError("Local-only mode — no LLM calls allowed")

        redacted_system = self.redactor.redact_text(system_prompt)
        redacted_payload = self.redactor.redact_payload(user_payload)

        if dry_run:
            return {
                "redacted_system": redacted_system,
                "redacted_payload": redacted_payload,
                "provider": self.config.llm.provider,
                "model": self.config.llm.model,
                "estimated_tokens": len(str(redacted_payload)) // 4,
            }

        return self._call_provider(redacted_system, redacted_payload)

    def dry_run(self, system_prompt: str, user_payload: dict) -> dict:
        """Return the redaction preview without making any API call."""
        result = self.call(system_prompt, user_payload, dry_run=True)
        assert isinstance(result, dict), "dry_run must return a dict"
        return result

    def is_available(self) -> bool:
        """True if an LLM call could be made right now.

        Requires: mode != "template", exfiltration_mode != "local_only", and
        either an API key present in the configured env var or the ollama
        provider (which needs no key).
        """
        if self.config.llm.mode == "template":
            return False
        if self.config.policy.exfiltration_mode == "local_only":
            return False
        if self.config.llm.provider == "ollama":
            return True
        return bool(os.environ.get(self.config.llm.api_key_env, ""))

    # ── provider seam ──────────────────────────────────────────────────────

    def _call_provider(self, system_prompt: str, user_payload: dict) -> str:
        """Dispatch to the configured provider. Tests monkeypatch this seam."""
        provider = self.config.llm.provider
        if provider == "anthropic":
            return self._call_anthropic(system_prompt, user_payload)
        if provider == "openai":
            return self._call_openai(system_prompt, user_payload)
        if provider == "ollama":
            return self._call_ollama(system_prompt, user_payload)
        raise ValueError(f"Unknown LLM provider: {provider!r}")

    def _call_anthropic(self, system_prompt: str, user_payload: dict) -> str:
        try:
            import anthropic  # type: ignore[import-not-found]
        except ImportError as e:  # pragma: no cover - exercised only with SDK
            raise RuntimeError(
                "anthropic package not installed — run `pip install ova[llm]`"
            ) from e

        client = anthropic.Anthropic(
            api_key=os.environ.get(self.config.llm.api_key_env),
            base_url=self.config.llm.base_url,
        )
        try:
            message = client.messages.create(
                model=self.config.llm.model,
                max_tokens=4096,
                system=system_prompt,
                messages=[{"role": "user", "content": json.dumps(user_payload)}],
                timeout=60,
            )
        except anthropic.APITimeoutError as e:
            raise TimeoutError(f"Anthropic API call timed out after 60s: {e}") from e
        return message.content[0].text

    def _call_openai(self, system_prompt: str, user_payload: dict) -> str:
        try:
            import openai  # type: ignore[import-not-found]
        except ImportError as e:  # pragma: no cover - exercised only with SDK
            raise RuntimeError(
                "openai package not installed — run `pip install ova[llm]`"
            ) from e

        client = openai.OpenAI(
            api_key=os.environ.get(self.config.llm.api_key_env),
            base_url=self.config.llm.base_url,
        )
        try:
            resp = client.chat.completions.create(
                model=self.config.llm.model,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": json.dumps(user_payload)},
                ],
                timeout=60,
            )
        except openai.APITimeoutError as e:
            raise TimeoutError(f"OpenAI API call timed out after 60s: {e}") from e
        return resp.choices[0].message.content or ""

    def _call_ollama(self, system_prompt: str, user_payload: dict) -> str:
        # Ollama exposes an OpenAI-compatible endpoint.
        base_url = self.config.llm.base_url or "http://localhost:11434/v1"
        try:
            import openai  # type: ignore[import-not-found]
        except ImportError as e:  # pragma: no cover - exercised only with SDK
            raise RuntimeError(
                "openai package not installed — run `pip install ova[llm]`"
            ) from e

        client = openai.OpenAI(api_key="ollama", base_url=base_url)
        try:
            resp = client.chat.completions.create(
                model=self.config.llm.model,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": json.dumps(user_payload)},
                ],
                timeout=60,
            )
        except openai.APITimeoutError as e:
            raise TimeoutError(f"Ollama API call timed out after 60s: {e}") from e
        return resp.choices[0].message.content or ""
