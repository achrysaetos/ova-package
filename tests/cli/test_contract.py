"""Tests for the `ova contract` and `ova approve` CLI commands.

The LLM gateway is mocked (no real API calls). Template mode is exercised
directly via --template. The ledger is a real SQLite DB created by `ova init`.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from unittest.mock import patch

import pytest
from typer.testing import CliRunner

from ova.cli.app import app
from ova.ledger.schema import get_connection
from ova.models import ContractStatus


@pytest.fixture
def runner() -> CliRunner:
    return CliRunner()


@pytest.fixture
def ova_repo(tmp_git_repo: Path, runner: CliRunner, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A git repo with `ova init` already run in cwd."""
    monkeypatch.chdir(tmp_git_repo)
    runner.invoke(app, ["init"])
    return tmp_git_repo


def _read_conn(repo_path: Path) -> sqlite3.Connection:
    """Open the ledger for reading with Row-based access (sqlite3.Row factory)."""
    conn = get_connection(repo_path / ".ova" / "ledger.db")
    conn.row_factory = sqlite3.Row
    return conn


def _last_contract_id(repo_path: Path) -> str | None:
    conn = _read_conn(repo_path)
    try:
        row = conn.execute(
            "SELECT id FROM contracts ORDER BY created_at DESC LIMIT 1"
        ).fetchone()
        return row["id"] if row is not None else None
    finally:
        conn.close()


def _valid_llm_contract_json() -> str:
    return json.dumps(
        {
            "goal": "Replace IP-based login throttle with per-email throttle.",
            "acceptance_criteria": [
                {
                    "id": "ac-1",
                    "ordinal": 1,
                    "statement": "Throttle key derives from email hash, not client IP",
                    "evidence_type_required": "test",
                    "criticality": "critical",
                },
                {
                    "id": "ac-2",
                    "ordinal": 2,
                    "statement": "IPv6 addresses throttle correctly",
                    "evidence_type_required": "test",
                    "criticality": "critical",
                },
            ],
            "non_goals": ["Do not change password-rate policy"],
            "invariants": [
                {
                    "id": "I-1",
                    "statement": "/admin still requires auth",
                    "scope": "src/admin",
                    "source_uri": "src/admin/middleware.ts:12",
                }
            ],
            "affected_surfaces": ["src/auth/throttle.ts", "src/auth/login.ts"],
            "likely_regressions": [
                {"id": "R-1", "description": "billing path coupling", "source_uri": "PR #123"}
            ],
            "required_evidence": ["typecheck", "build", "test"],
        }
    )


# ── contract: template mode ────────────────────────────────────────────────


def test_contract_template_creates_draft_in_ledger(ova_repo: Path, runner: CliRunner) -> None:
    result = runner.invoke(app, ["contract", "--template", "make login throttle per-email"])
    assert result.exit_code == 0, result.output
    cid = _last_contract_id(ova_repo)
    assert cid is not None
    conn = _read_conn(ova_repo)
    try:
        row = conn.execute(
            "SELECT status, intent_raw FROM contracts WHERE id=?", (cid,)
        ).fetchone()
        assert row["status"] == "draft"
        assert row["intent_raw"] == "make login throttle per-email"
    finally:
        conn.close()


def test_contract_template_creates_contract_with_empty_goal(
    ova_repo: Path, runner: CliRunner
) -> None:
    result = runner.invoke(app, ["contract", "--template", "test intent"])
    assert result.exit_code == 0, result.output
    cid = _last_contract_id(ova_repo)
    conn = _read_conn(ova_repo)
    try:
        row = conn.execute("SELECT goal FROM contracts WHERE id=?", (cid,)).fetchone()
        assert row["goal"] == ""
    finally:
        conn.close()


def test_contract_template_renders_contract(ova_repo: Path, runner: CliRunner) -> None:
    result = runner.invoke(app, ["contract", "--template", "test intent"])
    assert result.exit_code == 0, result.output
    assert "goal" in result.output.lower()
    assert "criteria" in result.output.lower()


def test_contract_template_approve_flag_creates_approved(
    ova_repo: Path, runner: CliRunner
) -> None:
    result = runner.invoke(
        app, ["contract", "--template", "--approve", "test intent"]
    )
    assert result.exit_code == 0, result.output
    cid = _last_contract_id(ova_repo)
    conn = _read_conn(ova_repo)
    try:
        row = conn.execute(
            "SELECT status, human_approved, human_approved_by FROM contracts WHERE id=?",
            (cid,),
        ).fetchone()
        assert row["status"] == "approved"
        assert row["human_approved"] == 1
        assert row["human_approved_by"] == "cli"
    finally:
        conn.close()


def test_contract_template_json_outputs_valid_json(
    ova_repo: Path, runner: CliRunner
) -> None:
    result = runner.invoke(
        app, ["contract", "--template", "--json", "test intent"]
    )
    assert result.exit_code == 0, result.output
    data = json.loads(result.output)
    assert data["intent_raw"] == "test intent"
    assert data["status"] == "draft"
    assert data["goal"] == ""


# ── contract: LLM mode (mocked gateway) ────────────────────────────────────


def test_contract_llm_mode_with_mocked_gateway(ova_repo: Path, runner: CliRunner) -> None:
    with patch("ova.cli.commands.contract.LLMGateway") as MockGW:
        MockGW.return_value.call.return_value = _valid_llm_contract_json()
        result = runner.invoke(app, ["contract", "make login throttle per-email"])
    assert result.exit_code == 0, result.output
    cid = _last_contract_id(ova_repo)
    conn = _read_conn(ova_repo)
    try:
        row = conn.execute("SELECT goal FROM contracts WHERE id=?", (cid,)).fetchone()
        assert "Replace IP-based login throttle" in row["goal"]
    finally:
        conn.close()
    assert "Replace IP-based login throttle" in result.output


def test_contract_llm_mode_json_output(ova_repo: Path, runner: CliRunner) -> None:
    with patch("ova.cli.commands.contract.LLMGateway") as MockGW:
        MockGW.return_value.call.return_value = _valid_llm_contract_json()
        result = runner.invoke(
            app, ["contract", "--json", "make login throttle per-email"]
        )
    assert result.exit_code == 0, result.output
    data = json.loads(result.output)
    assert data["goal"].startswith("Replace IP-based")
    assert len(data["acceptance_criteria"]) == 2


def test_contract_llm_failure_suggests_template(ova_repo: Path, runner: CliRunner) -> None:
    with patch("ova.cli.commands.contract.LLMGateway") as MockGW:
        MockGW.return_value.call.return_value = "not valid json {{{"
        result = runner.invoke(app, ["contract", "broken intent"])
    assert result.exit_code == 1, result.output
    assert "template" in result.output.lower()


# ── contract: --dry-run-llm ─────────────────────────────────────────────────


def test_contract_dry_run_llm_in_template_mode_proceeds_normally(
    ova_repo: Path, runner: CliRunner
) -> None:
    result = runner.invoke(
        app, ["contract", "--template", "--dry-run-llm", "test intent"]
    )
    assert result.exit_code == 0, result.output
    # Template mode announces no LLM call is made.
    assert "No LLM call in template mode" in result.output
    # And it still creates the contract (proceeds normally).
    cid = _last_contract_id(ova_repo)
    assert cid is not None


def test_contract_dry_run_llm_in_llm_mode_previews_without_creating(
    ova_repo: Path, runner: CliRunner
) -> None:
    with patch("ova.cli.commands.contract.LLMGateway") as MockGW:
        MockGW.return_value.is_available.return_value = True
        MockGW.return_value.dry_run.return_value = {
            "redacted_system": "system prompt redacted",
            "redacted_payload": {"intent": "make login throttle per-email"},
            "provider": "anthropic",
            "model": "claude-sonnet-4-20250514",
            "estimated_tokens": 42,
        }
        result = runner.invoke(
            app, ["contract", "--dry-run-llm", "make login throttle per-email"]
        )
    assert result.exit_code == 0, result.output
    # The preview is printed.
    assert "anthropic" in result.output
    assert "42" in result.output
    # dry_run was called, call was NOT.
    MockGW.return_value.dry_run.assert_called_once()
    MockGW.return_value.call.assert_not_called()
    # No contract is created.
    assert _last_contract_id(ova_repo) is None


# ── contract: local_only falls back to template ─────────────────────────────


def test_contract_local_only_falls_back_to_template(ova_repo: Path, runner: CliRunner) -> None:
    # Rewrite the policy to local_only after `ova init`.
    (ova_repo / ".ova" / "policy.toml").write_text(
        "[policy]\nexfiltration_mode = \"local_only\"\n"
    )
    # No --template flag, but local_only must force template mode.
    result = runner.invoke(app, ["contract", "test intent"])
    assert result.exit_code == 0, result.output
    assert "local_only" in result.output.lower() or "template" in result.output.lower()
    cid = _last_contract_id(ova_repo)
    assert cid is not None
    # The fallback path must not construct a gateway at all.
    conn = _read_conn(ova_repo)
    try:
        row = conn.execute("SELECT goal FROM contracts WHERE id=?", (cid,)).fetchone()
        # Template mode → empty goal.
        assert row["goal"] == ""
    finally:
        conn.close()


def test_contract_local_only_with_dry_run_llm_announces_template(
    ova_repo: Path, runner: CliRunner
) -> None:
    (ova_repo / ".ova" / "policy.toml").write_text(
        "[policy]\nexfiltration_mode = \"local_only\"\n"
    )
    result = runner.invoke(
        app, ["contract", "--dry-run-llm", "test intent"]
    )
    assert result.exit_code == 0, result.output
    # Forced into template mode → no LLM call to preview.
    assert "No LLM call in template mode" in result.output


# ── approve command ────────────────────────────────────────────────────────


def test_approve_sets_status_approved(ova_repo: Path, runner: CliRunner) -> None:
    runner.invoke(app, ["contract", "--template", "intent to approve"])
    cid = _last_contract_id(ova_repo)
    result = runner.invoke(app, ["approve", cid])
    assert result.exit_code == 0, result.output
    conn = _read_conn(ova_repo)
    try:
        row = conn.execute(
            "SELECT status, human_approved_by FROM contracts WHERE id=?", (cid,)
        ).fetchone()
        assert row["status"] == "approved"
        assert row["human_approved_by"] == "cli"
    finally:
        conn.close()


def test_approve_not_found_exit_1(ova_repo: Path, runner: CliRunner) -> None:
    result = runner.invoke(app, ["approve", "oc-does-not-exist"])
    assert result.exit_code == 1, result.output
    assert "not found" in result.output.lower()


# ── `ova contract approve <id>` subcommand (PRD §11) ───────────────────────


def test_contract_approve_subcommand_sets_status_approved(
    ova_repo: Path, runner: CliRunner
) -> None:
    """`ova contract approve <id>` is the PRD-specified form (Fix 7a)."""
    runner.invoke(app, ["contract", "--template", "intent to approve via subcommand"])
    cid = _last_contract_id(ova_repo)
    result = runner.invoke(app, ["contract", "approve", cid])
    assert result.exit_code == 0, result.output
    conn = _read_conn(ova_repo)
    try:
        row = conn.execute(
            "SELECT status, human_approved, human_approved_by FROM contracts WHERE id=?",
            (cid,),
        ).fetchone()
        assert row["status"] == "approved"
        assert row["human_approved"] == 1
        assert row["human_approved_by"] == "cli"
    finally:
        conn.close()
    assert "Approved" in result.output


def test_contract_approve_subcommand_not_found_exit_1(
    ova_repo: Path, runner: CliRunner
) -> None:
    result = runner.invoke(app, ["contract", "approve", "oc-does-not-exist"])
    assert result.exit_code == 1, result.output
    assert "not found" in result.output.lower()


def test_contract_approve_subcommand_missing_id_exit_1(
    ova_repo: Path, runner: CliRunner
) -> None:
    """`ova contract approve` with no id exits 1 with a usage hint."""
    result = runner.invoke(app, ["contract", "approve"])
    assert result.exit_code == 1, result.output
    assert "contract id" in result.output.lower() or "required" in result.output.lower()


def test_contract_approve_subcommand_does_not_compile(
    ova_repo: Path, runner: CliRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`ova contract approve <id>` must not run the contract compiler."""
    runner.invoke(app, ["contract", "--template", "intent to approve"])
    cid = _last_contract_id(ova_repo)
    # If the approve path tried to compile, this would raise / change behavior.
    from ova.cli.commands import contract as contract_mod

    compiled = {"called": False}

    def _fail_if_called(*args, **kwargs):
        compiled["called"] = True
        raise AssertionError("compiler must not run for `ova contract approve`")

    monkeypatch.setattr(contract_mod, "_run_compile", _fail_if_called)
    result = runner.invoke(app, ["contract", "approve", cid])
    assert result.exit_code == 0, result.output
    assert compiled["called"] is False


def test_contract_approve_subcommand_works_alongside_top_level_approve(
    ova_repo: Path, runner: CliRunner
) -> None:
    """Both `ova contract approve <id>` and `ova approve <id>` (alias) work."""
    runner.invoke(app, ["contract", "--template", "intent one"])
    cid1 = _last_contract_id(ova_repo)
    runner.invoke(app, ["contract", "--template", "intent two"])
    cid2 = _last_contract_id(ova_repo)

    r1 = runner.invoke(app, ["contract", "approve", cid1])
    r2 = runner.invoke(app, ["approve", cid2])
    assert r1.exit_code == 0, r1.output
    assert r2.exit_code == 0, r2.output

    conn = _read_conn(ova_repo)
    try:
        for cid in (cid1, cid2):
            row = conn.execute(
                "SELECT status FROM contracts WHERE id=?", (cid,)
            ).fetchone()
            assert row["status"] == "approved"
    finally:
        conn.close()
