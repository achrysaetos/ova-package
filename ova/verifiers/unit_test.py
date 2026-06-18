"""Unit test verifier — pytest / jest / vitest.

Parses runner output to count passed/failed tests and emits `partial`
when some tests pass and some fail.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

from ova.models import (
    Evidence,
    EvidenceKind,
    EvidenceResult,
    RepoContext,
    VerifyContext,
)

from ova.verifiers.base import VerifierPlugin, make_evidence


# ── output parsing ─────────────────────────────────────────────────────────

_PYTEST_RE = re.compile(
    r"(\d+)\s+passed?(?:,\s*(\d+)\s+failed)?(?:,\s*(\d+)\s+skipped)?",
    re.IGNORECASE,
)
_PYTEST_FAILED_RE = re.compile(r"(\d+)\s+failed", re.IGNORECASE)
_JEST_RE = re.compile(
    r"Tests:\s*(?:(\d+)\s+failed,?\s*)?(?:(\d+)\s+passed,?)?\s*(\d+)\s+total",
    re.IGNORECASE,
)
_VITEST_RE = re.compile(
    r"Tests\s+(?:(\d+)\s+failed)?\s+(?:(\d+)\s+passed)?", re.IGNORECASE
)


def _parse_pytest(stdout: str) -> tuple[int, int]:
    """Return (passed, failed) parsed from pytest output."""
    passed = failed = 0
    m = _PYTEST_RE.search(stdout)
    if m:
        passed = int(m.group(1) or 0)
        failed = int(m.group(2) or 0)
    else:
        fm = _PYTEST_FAILED_RE.search(stdout)
        if fm:
            failed = int(fm.group(1))
    return passed, failed


def _parse_jest(stdout: str) -> tuple[int, int]:
    m = _JEST_RE.search(stdout)
    if not m:
        return 0, 0
    failed = int(m.group(1) or 0)
    passed = int(m.group(2) or 0)
    return passed, failed


def _parse_vitest(stdout: str) -> tuple[int, int]:
    m = _VITEST_RE.search(stdout)
    if not m:
        return 0, 0
    failed = int(m.group(1) or 0)
    passed = int(m.group(2) or 0)
    return passed, failed


# ── plugin ─────────────────────────────────────────────────────────────────


class UnitTestVerifier(VerifierPlugin):
    id = "unit-test"
    kind = EvidenceKind.test

    def _config(
        self, test_framework: str | None
    ) -> tuple[str, list[str], str] | None:
        """Return (source_uri, command, framework) or None."""
        if test_framework == "pytest":
            return "test:pytest", ["pytest", "--tb=short", "-q"], "pytest"
        if test_framework == "jest":
            return "test:jest", ["npx", "jest", "--passWithNoTests"], "jest"
        if test_framework == "vitest":
            return "test:vitest", ["npx", "vitest", "run"], "vitest"
        return None

    def can_run(self, repo_ctx: RepoContext) -> bool:
        return self._config(repo_ctx.test_framework) is not None

    def run(self, ctx: VerifyContext) -> list[Evidence]:
        cfg = self._config(ctx.repo_ctx.test_framework)
        if cfg is None:
            return []
        source_uri, cmd, framework = cfg
        root = Path(ctx.repo_ctx.root)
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
                    payload={
                        "error": "timeout after 120s",
                        "command": cmd,
                        "framework": framework,
                    },
                )
            ]
        except Exception as exc:
            return [
                make_evidence(
                    self.id,
                    self.kind,
                    EvidenceResult.unknown,
                    source_uri,
                    payload={"error": str(exc), "command": cmd, "framework": framework},
                )
            ]

        if framework == "pytest":
            passed, failed = _parse_pytest(proc.stdout)
        elif framework == "jest":
            passed, failed = _parse_jest(proc.stdout)
        else:
            passed, failed = _parse_vitest(proc.stdout)

        if proc.returncode == 0:
            result = EvidenceResult.pass_
        elif passed > 0 and failed > 0:
            result = EvidenceResult.partial
        else:
            result = EvidenceResult.fail

        return [
            make_evidence(
                self.id,
                self.kind,
                result,
                source_uri,
                payload={
                    "command": cmd,
                    "framework": framework,
                    "returncode": proc.returncode,
                    "passed": passed,
                    "failed": failed,
                    "stdout": proc.stdout,
                    "stderr": proc.stderr,
                },
            )
        ]
