"""Typecheck verifier — tsc (TypeScript) / mypy / pyright (Python)."""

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


def _has_mypy_config(root: Path) -> bool:
    if (root / "mypy.ini").exists() or (root / ".mypy.ini").exists():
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
    return isinstance(tool, dict) and "mypy" in tool


def _has_pyright_config(root: Path) -> bool:
    if (root / "pyrightconfig.json").exists() or (root / "pyrightconfig.toml").exists():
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
    return isinstance(tool, dict) and "pyright" in tool


def _load_package_json(root: Path) -> dict | None:
    pkg = root / "package.json"
    if not pkg.exists():
        return None
    try:
        with open(pkg, encoding="utf-8") as f:
            data = json.load(f)
    except (json.JSONDecodeError, OSError):
        return None
    return data if isinstance(data, dict) else None


# ── plugin ─────────────────────────────────────────────────────────────────


class TypecheckVerifier(VerifierPlugin):
    id = "typecheck"
    kind = EvidenceKind.typecheck

    def _config(self, root: Path) -> tuple[str, list[str]] | None:
        """Return (source_uri, command) or None if no typecheck config found."""
        if (root / "tsconfig.json").exists():
            return "command:tsc --noEmit", ["npx", "tsc", "--noEmit"]
        if _has_mypy_config(root):
            return "command:mypy .", ["mypy", "."]
        if _has_pyright_config(root):
            return "command:pyright", ["pyright"]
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
