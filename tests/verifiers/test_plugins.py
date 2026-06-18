"""Tests for ova.verifiers built-in plugins — typecheck, build, lint, unit, diff-scope."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from ova.models import (
    Contract,
    EvidenceKind,
    EvidenceResult,
    RepoContext,
    VerifyContext,
)
from ova.verifiers.build import BuildVerifier
from ova.verifiers.diff_scope import DiffScopeVerifier
from ova.verifiers.lint import LintVerifier
from ova.verifiers.typecheck import TypecheckVerifier
from ova.verifiers.unit_test import UnitTestVerifier


# ── helpers ────────────────────────────────────────────────────────────────


def _ctx(
    root: str | Path,
    *,
    language: str = "unknown",
    test_framework: str | None = None,
    diff_ref: str = "HEAD",
    affected_surfaces: list[str] | None = None,
) -> VerifyContext:
    return VerifyContext(
        repo_ctx=RepoContext(
            root=str(root), language=language, test_framework=test_framework
        ),
        contract=Contract(
            id="c",
            intent_raw="i",
            goal="g",
            affected_surfaces=affected_surfaces or [],
        ),
        diff_ref=diff_ref,
    )


def _completed(returncode: int = 0, stdout: str = "", stderr: str = "") -> MagicMock:
    return MagicMock(returncode=returncode, stdout=stdout, stderr=stderr)


# ── TypecheckVerifier ──────────────────────────────────────────────────────


class TestTypecheckVerifier:
    def test_can_run_true_for_tsconfig(self, tmp_path: Path) -> None:
        (tmp_path / "tsconfig.json").write_text("{}")
        assert TypecheckVerifier().can_run(
            RepoContext(root=str(tmp_path), language="typescript")
        )

    def test_can_run_true_for_mypy_ini(self, tmp_path: Path) -> None:
        (tmp_path / "mypy.ini").write_text("[mypy]\n")
        assert TypecheckVerifier().can_run(
            RepoContext(root=str(tmp_path), language="python")
        )

    def test_can_run_true_for_pyproject_mypy(self, tmp_path: Path) -> None:
        (tmp_path / "pyproject.toml").write_text("[tool.mypy]\n")
        assert TypecheckVerifier().can_run(
            RepoContext(root=str(tmp_path), language="python")
        )

    def test_can_run_true_for_pyright(self, tmp_path: Path) -> None:
        (tmp_path / "pyrightconfig.json").write_text("{}")
        assert TypecheckVerifier().can_run(
            RepoContext(root=str(tmp_path), language="python")
        )

    def test_can_run_false_when_no_config(self, tmp_path: Path) -> None:
        assert not TypecheckVerifier().can_run(
            RepoContext(root=str(tmp_path), language="unknown")
        )

    @patch("ova.verifiers.typecheck.subprocess.run")
    def test_run_pass_on_zero_exit(self, mock_run, tmp_path: Path) -> None:
        (tmp_path / "tsconfig.json").write_text("{}")
        mock_run.return_value = _completed(0)
        ev = TypecheckVerifier().run(_ctx(tmp_path, language="typescript"))
        assert len(ev) == 1
        assert ev[0].kind == EvidenceKind.typecheck
        assert ev[0].result == EvidenceResult.pass_
        assert ev[0].source_uri == "command:tsc --noEmit"
        assert ev[0].verifier_id == "typecheck"

    @patch("ova.verifiers.typecheck.subprocess.run")
    def test_run_fail_on_nonzero_exit(self, mock_run, tmp_path: Path) -> None:
        (tmp_path / "tsconfig.json").write_text("{}")
        mock_run.return_value = _completed(2, stderr="type error")
        ev = TypecheckVerifier().run(_ctx(tmp_path, language="typescript"))
        assert ev[0].result == EvidenceResult.fail
        assert ev[0].payload["returncode"] == 2

    @patch("ova.verifiers.typecheck.subprocess.run")
    def test_run_unknown_on_subprocess_exception(self, mock_run, tmp_path: Path) -> None:
        (tmp_path / "tsconfig.json").write_text("{}")
        mock_run.side_effect = FileNotFoundError("npx not found")
        ev = TypecheckVerifier().run(_ctx(tmp_path, language="typescript"))
        assert ev[0].result == EvidenceResult.unknown
        assert "npx not found" in ev[0].payload["error"]

    @patch("ova.verifiers.typecheck.subprocess.run")
    def test_run_unknown_on_timeout(self, mock_run, tmp_path: Path) -> None:
        (tmp_path / "tsconfig.json").write_text("{}")
        mock_run.side_effect = subprocess.TimeoutExpired(cmd=["tsc"], timeout=120)
        ev = TypecheckVerifier().run(_ctx(tmp_path, language="typescript"))
        assert ev[0].result == EvidenceResult.unknown
        assert "timeout after 120s" in ev[0].payload["error"]
        # timeout kwarg must be passed so the subprocess can actually time out.
        _, kwargs = mock_run.call_args
        assert kwargs.get("timeout") == 120

    @patch("ova.verifiers.typecheck.subprocess.run")
    def test_run_python_uses_mypy(self, mock_run, tmp_path: Path) -> None:
        (tmp_path / "mypy.ini").write_text("[mypy]\n")
        mock_run.return_value = _completed(0)
        ev = TypecheckVerifier().run(_ctx(tmp_path, language="python"))
        assert ev[0].source_uri == "command:mypy ."
        assert ev[0].result == EvidenceResult.pass_

    def test_run_returns_empty_when_not_applicable(self, tmp_path: Path) -> None:
        assert TypecheckVerifier().run(_ctx(tmp_path)) == []


# ── BuildVerifier ──────────────────────────────────────────────────────────


class TestBuildVerifier:
    def test_can_run_true_for_package_json_with_build_script(self, tmp_path: Path) -> None:
        (tmp_path / "package.json").write_text(
            json.dumps({"scripts": {"build": "tsc"}})
        )
        assert BuildVerifier().can_run(
            RepoContext(root=str(tmp_path), language="javascript")
        )

    def test_can_run_false_for_package_json_without_build_script(
        self, tmp_path: Path
    ) -> None:
        (tmp_path / "package.json").write_text(
            json.dumps({"scripts": {"test": "jest"}})
        )
        assert not BuildVerifier().can_run(
            RepoContext(root=str(tmp_path), language="javascript")
        )

    def test_can_run_true_for_cargo(self, tmp_path: Path) -> None:
        (tmp_path / "Cargo.toml").write_text("[package]\nname='x'\n")
        assert BuildVerifier().can_run(
            RepoContext(root=str(tmp_path), language="rust")
        )

    def test_can_run_true_for_go_mod(self, tmp_path: Path) -> None:
        (tmp_path / "go.mod").write_text("module x\n\ngo 1.21\n")
        assert BuildVerifier().can_run(RepoContext(root=str(tmp_path), language="go"))

    def test_can_run_false_when_no_config(self, tmp_path: Path) -> None:
        assert not BuildVerifier().can_run(
            RepoContext(root=str(tmp_path), language="unknown")
        )

    @patch("ova.verifiers.build.subprocess.run")
    def test_run_pass(self, mock_run, tmp_path: Path) -> None:
        (tmp_path / "package.json").write_text(
            json.dumps({"scripts": {"build": "tsc"}})
        )
        mock_run.return_value = _completed(0)
        ev = BuildVerifier().run(_ctx(tmp_path, language="javascript"))
        assert ev[0].kind == EvidenceKind.build
        assert ev[0].result == EvidenceResult.pass_
        assert ev[0].source_uri == "command:npm run build"

    @patch("ova.verifiers.build.subprocess.run")
    def test_run_fail(self, mock_run, tmp_path: Path) -> None:
        (tmp_path / "package.json").write_text(
            json.dumps({"scripts": {"build": "tsc"}})
        )
        mock_run.return_value = _completed(1, stderr="build failed")
        ev = BuildVerifier().run(_ctx(tmp_path, language="javascript"))
        assert ev[0].result == EvidenceResult.fail

    @patch("ova.verifiers.build.subprocess.run")
    def test_run_unknown_on_exception(self, mock_run, tmp_path: Path) -> None:
        (tmp_path / "Cargo.toml").write_text("[package]\nname='x'\n")
        mock_run.side_effect = OSError("boom")
        ev = BuildVerifier().run(_ctx(tmp_path, language="rust"))
        assert ev[0].result == EvidenceResult.unknown
        assert "boom" in ev[0].payload["error"]

    @patch("ova.verifiers.build.subprocess.run")
    def test_run_unknown_on_timeout(self, mock_run, tmp_path: Path) -> None:
        (tmp_path / "Cargo.toml").write_text("[package]\nname='x'\n")
        mock_run.side_effect = subprocess.TimeoutExpired(cmd=["cargo"], timeout=120)
        ev = BuildVerifier().run(_ctx(tmp_path, language="rust"))
        assert ev[0].result == EvidenceResult.unknown
        assert "timeout after 120s" in ev[0].payload["error"]
        _, kwargs = mock_run.call_args
        assert kwargs.get("timeout") == 120

    @patch("ova.verifiers.build.subprocess.run")
    def test_run_go(self, mock_run, tmp_path: Path) -> None:
        (tmp_path / "go.mod").write_text("module x\n")
        mock_run.return_value = _completed(0)
        ev = BuildVerifier().run(_ctx(tmp_path, language="go"))
        assert ev[0].source_uri == "command:go build ./..."


# ── LintVerifier ───────────────────────────────────────────────────────────


class TestLintVerifier:
    def test_can_run_true_for_eslintrc(self, tmp_path: Path) -> None:
        (tmp_path / ".eslintrc.json").write_text("{}")
        assert LintVerifier().can_run(
            RepoContext(root=str(tmp_path), language="javascript")
        )

    def test_can_run_true_for_eslint_flat_config(self, tmp_path: Path) -> None:
        (tmp_path / "eslint.config.js").write_text("export default [];\n")
        assert LintVerifier().can_run(
            RepoContext(root=str(tmp_path), language="javascript")
        )

    def test_can_run_true_for_ruff_toml(self, tmp_path: Path) -> None:
        (tmp_path / "ruff.toml").write_text("[lint]\n")
        assert LintVerifier().can_run(RepoContext(root=str(tmp_path), language="python"))

    def test_can_run_true_for_pyproject_ruff(self, tmp_path: Path) -> None:
        (tmp_path / "pyproject.toml").write_text("[tool.ruff]\n")
        assert LintVerifier().can_run(RepoContext(root=str(tmp_path), language="python"))

    def test_can_run_true_for_biome(self, tmp_path: Path) -> None:
        (tmp_path / "biome.json").write_text("{}")
        assert LintVerifier().can_run(
            RepoContext(root=str(tmp_path), language="javascript")
        )

    def test_can_run_false_when_no_config(self, tmp_path: Path) -> None:
        assert not LintVerifier().can_run(
            RepoContext(root=str(tmp_path), language="unknown")
        )

    @patch("ova.verifiers.lint.subprocess.run")
    def test_run_pass(self, mock_run, tmp_path: Path) -> None:
        (tmp_path / ".eslintrc.json").write_text("{}")
        mock_run.return_value = _completed(0)
        ev = LintVerifier().run(_ctx(tmp_path, language="javascript"))
        assert ev[0].kind == EvidenceKind.lint
        assert ev[0].result == EvidenceResult.pass_
        assert ev[0].source_uri == "command:eslint ."

    @patch("ova.verifiers.lint.subprocess.run")
    def test_run_fail(self, mock_run, tmp_path: Path) -> None:
        (tmp_path / ".eslintrc.json").write_text("{}")
        mock_run.return_value = _completed(1, stdout="error: no-unused-vars")
        ev = LintVerifier().run(_ctx(tmp_path, language="javascript"))
        assert ev[0].result == EvidenceResult.fail

    @patch("ova.verifiers.lint.subprocess.run")
    def test_run_python_uses_ruff(self, mock_run, tmp_path: Path) -> None:
        (tmp_path / "ruff.toml").write_text("[lint]\n")
        mock_run.return_value = _completed(0)
        ev = LintVerifier().run(_ctx(tmp_path, language="python"))
        assert ev[0].source_uri == "command:ruff check ."

    @patch("ova.verifiers.lint.subprocess.run")
    def test_run_unknown_on_exception(self, mock_run, tmp_path: Path) -> None:
        (tmp_path / "ruff.toml").write_text("[lint]\n")
        mock_run.side_effect = FileNotFoundError("ruff missing")
        ev = LintVerifier().run(_ctx(tmp_path, language="python"))
        assert ev[0].result == EvidenceResult.unknown
        assert "ruff missing" in ev[0].payload["error"]

    @patch("ova.verifiers.lint.subprocess.run")
    def test_run_unknown_on_timeout(self, mock_run, tmp_path: Path) -> None:
        (tmp_path / "ruff.toml").write_text("[lint]\n")
        mock_run.side_effect = subprocess.TimeoutExpired(cmd=["ruff"], timeout=120)
        ev = LintVerifier().run(_ctx(tmp_path, language="python"))
        assert ev[0].result == EvidenceResult.unknown
        assert "timeout after 120s" in ev[0].payload["error"]
        _, kwargs = mock_run.call_args
        assert kwargs.get("timeout") == 120


# ── UnitTestVerifier ───────────────────────────────────────────────────────


class TestUnitTestVerifier:
    def test_can_run_true_for_pytest(self, tmp_path: Path) -> None:
        assert UnitTestVerifier().can_run(
            RepoContext(root=str(tmp_path), language="python", test_framework="pytest")
        )

    def test_can_run_true_for_jest(self, tmp_path: Path) -> None:
        assert UnitTestVerifier().can_run(
            RepoContext(
                root=str(tmp_path), language="javascript", test_framework="jest"
            )
        )

    def test_can_run_true_for_vitest(self, tmp_path: Path) -> None:
        assert UnitTestVerifier().can_run(
            RepoContext(
                root=str(tmp_path), language="typescript", test_framework="vitest"
            )
        )

    def test_can_run_false_when_no_framework(self, tmp_path: Path) -> None:
        assert not UnitTestVerifier().can_run(
            RepoContext(root=str(tmp_path), language="python", test_framework=None)
        )

    @patch("ova.verifiers.unit_test.subprocess.run")
    def test_run_pytest_pass(self, mock_run, tmp_path: Path) -> None:
        mock_run.return_value = _completed(0, stdout="5 passed in 0.1s")
        ev = UnitTestVerifier().run(_ctx(tmp_path, language="python", test_framework="pytest"))
        assert ev[0].kind == EvidenceKind.test
        assert ev[0].result == EvidenceResult.pass_
        assert ev[0].source_uri == "test:pytest"
        assert ev[0].payload["passed"] == 5
        assert ev[0].payload["failed"] == 0

    @patch("ova.verifiers.unit_test.subprocess.run")
    def test_run_pytest_fail_all(self, mock_run, tmp_path: Path) -> None:
        mock_run.return_value = _completed(1, stdout="3 failed in 0.2s")
        ev = UnitTestVerifier().run(_ctx(tmp_path, language="python", test_framework="pytest"))
        assert ev[0].result == EvidenceResult.fail
        assert ev[0].payload["failed"] == 3
        assert ev[0].payload["passed"] == 0

    @patch("ova.verifiers.unit_test.subprocess.run")
    def test_run_pytest_partial_when_some_pass_some_fail(
        self, mock_run, tmp_path: Path
    ) -> None:
        mock_run.return_value = _completed(1, stdout="2 passed, 3 failed in 0.3s")
        ev = UnitTestVerifier().run(_ctx(tmp_path, language="python", test_framework="pytest"))
        assert ev[0].result == EvidenceResult.partial
        assert ev[0].payload["passed"] == 2
        assert ev[0].payload["failed"] == 3

    @patch("ova.verifiers.unit_test.subprocess.run")
    def test_run_unknown_on_exception(self, mock_run, tmp_path: Path) -> None:
        mock_run.side_effect = OSError("pytest gone")
        ev = UnitTestVerifier().run(_ctx(tmp_path, language="python", test_framework="pytest"))
        assert ev[0].result == EvidenceResult.unknown
        assert "pytest gone" in ev[0].payload["error"]

    @patch("ova.verifiers.unit_test.subprocess.run")
    def test_run_unknown_on_timeout(self, mock_run, tmp_path: Path) -> None:
        mock_run.side_effect = subprocess.TimeoutExpired(cmd=["pytest"], timeout=120)
        ev = UnitTestVerifier().run(_ctx(tmp_path, language="python", test_framework="pytest"))
        assert ev[0].result == EvidenceResult.unknown
        assert "timeout after 120s" in ev[0].payload["error"]
        _, kwargs = mock_run.call_args
        assert kwargs.get("timeout") == 120

    @patch("ova.verifiers.unit_test.subprocess.run")
    def test_run_jest(self, mock_run, tmp_path: Path) -> None:
        mock_run.return_value = _completed(0, stdout="Tests: 5 passed, 5 total")
        ev = UnitTestVerifier().run(
            _ctx(tmp_path, language="javascript", test_framework="jest")
        )
        assert ev[0].source_uri == "test:jest"
        assert ev[0].result == EvidenceResult.pass_
        assert ev[0].payload["passed"] == 5

    @patch("ova.verifiers.unit_test.subprocess.run")
    def test_run_vitest(self, mock_run, tmp_path: Path) -> None:
        mock_run.return_value = _completed(0, stdout="Tests  5 passed")
        ev = UnitTestVerifier().run(
            _ctx(tmp_path, language="typescript", test_framework="vitest")
        )
        assert ev[0].source_uri == "test:vitest"
        assert ev[0].result == EvidenceResult.pass_

    def test_run_returns_empty_when_no_framework(self, tmp_path: Path) -> None:
        assert (
            UnitTestVerifier().run(
                _ctx(tmp_path, language="python", test_framework=None)
            )
            == []
        )


# ── DiffScopeVerifier ──────────────────────────────────────────────────────


class TestDiffScopeVerifier:
    def test_can_run_always_true(self, tmp_path: Path) -> None:
        assert DiffScopeVerifier().can_run(
            RepoContext(root=str(tmp_path), language="unknown")
        )

    def test_run_pass_when_all_changed_in_surfaces(self, tmp_git_repo: Path) -> None:
        (tmp_git_repo / "src" / "app.ts").write_text("// changed\n")
        contract = Contract(
            id="c", intent_raw="i", goal="g", affected_surfaces=["src/app.ts"]
        )
        ctx = VerifyContext(
            repo_ctx=RepoContext(root=str(tmp_git_repo), language="typescript"),
            contract=contract,
            diff_ref="HEAD",
        )
        ev = DiffScopeVerifier().run(ctx)
        assert len(ev) == 1
        assert ev[0].kind == EvidenceKind.coderef
        assert ev[0].result == EvidenceResult.pass_
        assert ev[0].source_uri == "git:diff --name-only"
        assert ev[0].payload["changed_files"] == ["src/app.ts"]
        assert ev[0].payload["drifted"] == []

    def test_run_fail_on_scope_drift(self, tmp_git_repo: Path) -> None:
        (tmp_git_repo / "README.md").write_text("# changed\n")
        (tmp_git_repo / "src" / "app.ts").write_text("// changed\n")
        contract = Contract(
            id="c", intent_raw="i", goal="g", affected_surfaces=["src/app.ts"]
        )
        ctx = VerifyContext(
            repo_ctx=RepoContext(root=str(tmp_git_repo), language="typescript"),
            contract=contract,
            diff_ref="HEAD",
        )
        ev = DiffScopeVerifier().run(ctx)
        assert ev[0].result == EvidenceResult.fail
        assert "README.md" in ev[0].payload["drifted"]
        assert "src/app.ts" not in ev[0].payload["drifted"]

    def test_run_pass_when_no_changes(self, tmp_git_repo: Path) -> None:
        contract = Contract(
            id="c", intent_raw="i", goal="g", affected_surfaces=["src/app.ts"]
        )
        ctx = VerifyContext(
            repo_ctx=RepoContext(root=str(tmp_git_repo), language="typescript"),
            contract=contract,
            diff_ref="HEAD",
        )
        ev = DiffScopeVerifier().run(ctx)
        assert ev[0].result == EvidenceResult.pass_
        assert ev[0].payload["changed_files"] == []

    @patch("ova.verifiers.diff_scope.subprocess.run")
    def test_run_unknown_on_git_failure(self, mock_run, tmp_path: Path) -> None:
        mock_run.return_value = _completed(128, stderr="not a git repo")
        contract = Contract(
            id="c", intent_raw="i", goal="g", affected_surfaces=["src/app.ts"]
        )
        ctx = VerifyContext(
            repo_ctx=RepoContext(root=str(tmp_path), language="unknown"),
            contract=contract,
            diff_ref="HEAD",
        )
        ev = DiffScopeVerifier().run(ctx)
        assert ev[0].result == EvidenceResult.unknown

    @patch("ova.verifiers.diff_scope.subprocess.run")
    def test_run_unknown_on_subprocess_exception(self, mock_run, tmp_path: Path) -> None:
        mock_run.side_effect = FileNotFoundError("git missing")
        contract = Contract(id="c", intent_raw="i", goal="g", affected_surfaces=[])
        ctx = VerifyContext(
            repo_ctx=RepoContext(root=str(tmp_path), language="unknown"),
            contract=contract,
            diff_ref="HEAD",
        )
        ev = DiffScopeVerifier().run(ctx)
        assert ev[0].result == EvidenceResult.unknown
        assert "git missing" in ev[0].payload["error"]

    def test_run_uses_diff_ref(self, tmp_git_repo: Path) -> None:
        contract = Contract(
            id="c", intent_raw="i", goal="g", affected_surfaces=["src/app.ts"]
        )
        ctx = VerifyContext(
            repo_ctx=RepoContext(root=str(tmp_git_repo), language="typescript"),
            contract=contract,
            diff_ref="HEAD~1",
        )
        ev = DiffScopeVerifier().run(ctx)
        assert ev[0].payload["changed_files"] == ["src/app.ts"]
