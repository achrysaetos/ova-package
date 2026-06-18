"""Configuration loading for OVA.

Reads .ova/config.toml and .ova/policy.toml from the repo root.
Falls back to defaults when files are missing.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class LLMConfig:
    mode: str = "llm"  # "llm" | "local" | "template"
    provider: str = "anthropic"  # "anthropic" | "openai" | "ollama"
    model: str = "claude-sonnet-4-20250514"
    base_url: str | None = None
    api_key_env: str = "ANTHROPIC_API_KEY"


@dataclass
class PolicyConfig:
    exfiltration_mode: str = "redacted"  # "local_only" | "redacted" | "full"
    secret_patterns: list[str] = field(default_factory=list)
    file_blocklist: list[str] = field(default_factory=list)


@dataclass
class Config:
    llm: LLMConfig = field(default_factory=LLMConfig)
    policy: PolicyConfig = field(default_factory=PolicyConfig)
    repo_root: Path = Path(".")
    ova_dir: Path = Path(".ova")

    @property
    def ledger_path(self) -> Path:
        return self.ova_dir / "ledger.db"

    @property
    def config_path(self) -> Path:
        return self.ova_dir / "config.toml"

    @property
    def policy_path(self) -> Path:
        return self.ova_dir / "policy.toml"


DEFAULT_SECRET_PATTERNS = [
    r"sk-ant-[a-zA-Z0-9_-]+",
    r"sk-[a-zA-Z0-9_-]+",
    r"ghp_[a-zA-Z0-9]+",
    r"gho_[a-zA-Z0-9]+",
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----",
    r"AKIA[0-9A-Z]{16}",
    r"xox[baprs]-[a-zA-Z0-9-]+",
]

DEFAULT_FILE_BLOCKLIST = [
    ".env",
    "*.key",
    "*.pem",
    "secrets.*",
    ".credentials.*",
    ".gitignore",
]


def load_config(repo_root: Path | str) -> Config:
    repo_root = Path(repo_root)
    ova_dir = repo_root / ".ova"
    config = Config(repo_root=repo_root, ova_dir=ova_dir)

    config_file = ova_dir / "config.toml"
    if config_file.exists():
        with open(config_file, "rb") as f:
            data = tomllib.load(f)
        if "llm" in data:
            llm_data = data["llm"]
            config.llm = LLMConfig(
                mode=llm_data.get("mode", config.llm.mode),
                provider=llm_data.get("provider", config.llm.provider),
                model=llm_data.get("model", config.llm.model),
                base_url=llm_data.get("base_url", config.llm.base_url),
                api_key_env=llm_data.get("api_key_env", config.llm.api_key_env),
            )

    policy_file = ova_dir / "policy.toml"
    if policy_file.exists():
        with open(policy_file, "rb") as f:
            data = tomllib.load(f)
        if "policy" in data:
            pol = data["policy"]
            config.policy = PolicyConfig(
                exfiltration_mode=pol.get("exfiltration_mode", config.policy.exfiltration_mode),
                secret_patterns=pol.get("secret_patterns", DEFAULT_SECRET_PATTERNS),
                file_blocklist=pol.get("file_blocklist", DEFAULT_FILE_BLOCKLIST),
            )
    else:
        config.policy = PolicyConfig(
            exfiltration_mode="redacted",
            secret_patterns=DEFAULT_SECRET_PATTERNS,
            file_blocklist=DEFAULT_FILE_BLOCKLIST,
        )

    return config


def write_default_config(ova_dir: Path) -> None:
    ova_dir.mkdir(parents=True, exist_ok=True)

    config_content = """\
[llm]
mode = "llm"
provider = "anthropic"
model = "claude-sonnet-4-20250514"
base_url = null
"""
    (ova_dir / "config.toml").write_text(config_content)

    policy_content = """\
[policy]
exfiltration_mode = "redacted"
"""
    (ova_dir / "policy.toml").write_text(policy_content)
