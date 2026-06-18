"""Lint verifier — eslint / biome (JS/TS) / ruff (Python)."""

from __future__ import annotations

import json
import subprocess
import tomllib
from pathlib import Path

from ova.models import (
    Evidence,
    EvidenceKind,
    EvidenceResult,
    RepoContext,
    VerifyContext,
)

from ova.verifiers.base import VerifierPlugin, make_evidence


# ── config detection ───────────────────────────────────────────────────────


_ESLINT_CONFIG_NAMES = (
    ".eslintrc",
    ".eslintrc.js",
    ".eslintrc.cjs",
    ".eslintrc.mjs",
    ".eslintrc.json",
    ".eslintrc.yaml",
    ".eslintrc.yml",
    "eslint.config.js",
    "eslint.config.mjs",
    "eslint.config.cjs",
    "eslint.config.ts",
)

_BIOME_CONFIG_NAMES = ("biome.json", "biome.jsonc")


def _has_eslint_config(root: Path) -> bool:
    if any((root / name).exists() for name in _ESLINT_CONFIG_NAMES):
        return True
    pkg = root / "package.json"
    if pkg.exists():
        try:
            with open(pkg, encoding="utf-8") as f:
                data = json.load(f)
        except (json.JSONDecodeError, OSError):
            return False
        return isinstance(data, dict) and "eslintConfig" in data
    return False


def _has_biome_config(root: Path) -> bool:
    return any((root / name).exists() for name in _BIOME_CONFIG_NAMES)


def _has_ruff_config(root: Path) -> bool:
    if (root / "ruff.toml").exists() or (root / ".ruff.toml").exists():
        return True
    pyproject = root / "pyproject.toml"
    if not pyproject.exists():
        return False
    try:
        with open(pyproject, "rb") as f:
            data = tomllib.load(f)
    except (tomllib.TOMLDecodeError, OSError):
        return False
    tool = data.get("tool", {})
    return isinstance(tool, dict) and "ruff" in tool


# ── plugin ─────────────────────────────────────────────────────────────────


class LintVerifier(VerifierPlugin):
    id = "lint"
    kind = EvidenceKind.lint

    def _config(self, root: Path) -> tuple[str, list[str]] | None:
        if _has_eslint_config(root):
            return "command:eslint .", ["npx", "eslint", "."]
        if _has_biome_config(root):
            return "command:biome check .", ["npx", "biome", "check", "."]
        if _has_ruff_config(root):
            return "command:ruff check .", ["ruff", "check", "."]
        return None

    def can_run(self, repo_ctx: RepoContext) -> bool:
        return self._config(Path(repo_ctx.root)) is not None

    def run(self, ctx: VerifyContext) -> list[Evidence]:
        root = Path(ctx.repo_ctx.root)
        cfg = self._config(root)
        if cfg is None:
            return []
        source_uri, cmd = cfg
        try:
            proc = subprocess.run(
                cmd,
                cwd=root,
                capture_output=True,
                text=True,
                check=False,
                timeout=120,
            )
        except subprocess.TimeoutExpired:
            return [
                make_evidence(
                    self.id,
                    self.kind,
                    EvidenceResult.unknown,
                    source_uri,
                    payload={"error": "timeout after 120s", "command": cmd},
                )
            ]
        except Exception as exc:
            return [
                make_evidence(
                    self.id,
                    self.kind,
                    EvidenceResult.unknown,
                    source_uri,
                    payload={"error": str(exc), "command": cmd},
                )
            ]
        result = EvidenceResult.pass_ if proc.returncode == 0 else EvidenceResult.fail
        return [
            make_evidence(
                self.id,
                self.kind,
                result,
                source_uri,
                payload={
                    "command": cmd,
                    "returncode": proc.returncode,
                    "stdout": proc.stdout,
                    "stderr": proc.stderr,
                },
            )
        ]
