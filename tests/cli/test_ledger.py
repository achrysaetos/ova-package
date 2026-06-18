"""Tests for the `ova ledger show` CLI command."""

from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from ova.cli.app import app
from ova.ledger.repository import LedgerRepository
from ova.ledger.schema import get_connection
from ova.models import (
    AcceptanceCriterion,
    Contract,
    ContractStatus,
    InvariantRef,
    Verdict,
    VerifiedOutcome,
)


@pytest.fixture
def runner() -> CliRunner:
    return CliRunner()


@pytest.fixture
def ova_repo(tmp_git_repo: Path, runner: CliRunner, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(tmp_git_repo)
    runner.invoke(app, ["init"])
    return tmp_git_repo


def _seed_contract(repo_path: Path, contract_id: str, *, goal: str = "Ledger test goal") -> str:
    db = repo_path / ".ova" / "ledger.db"
    conn = get_connection(db)
    try:
        repo = LedgerRepository(conn)
        contract = Contract(
            id=contract_id,
            intent_raw="test intent",
            goal=goal,
            acceptance_criteria=[
                AcceptanceCriterion(id=f"{contract_id}-ac-1", ordinal=1, statement="c1"),
            ],
            invariants=[
                InvariantRef(id="I-1", statement="inv one", source_uri="src/x.ts"),
            ],
            affected_surfaces=["src/app.ts"],
            status=ContractStatus.draft,
        )
        repo.create_contract(contract)
        return contract_id
    finally:
        conn.close()


def _seed_outcome(repo_path: Path, contract_id: str, outcome_id: str) -> str:
    db = repo_path / ".ova" / "ledger.db"
    conn = get_connection(db)
    try:
        repo = LedgerRepository(conn)
        repo.create_outcome(
            VerifiedOutcome(
                id=outcome_id,
                contract_id=contract_id,
                diff_ref="HEAD",
                verdict=Verdict.ship,
                confidence_low=0.7,
                confidence_high=0.9,
            )
        )
        return outcome_id
    finally:
        conn.close()


# ── ledger show --contract ─────────────────────────────────────────────────


def test_ledger_show_contract(ova_repo: Path, runner: CliRunner) -> None:
    cid = _seed_contract(ova_repo, "oc-ledger-1", goal="Per-email throttle")
    result = runner.invoke(app, ["ledger", "show", "--contract", cid])
    assert result.exit_code == 0, result.output
    assert cid in result.output
    assert "per-email throttle" in result.output.lower()
    assert "outcome" in result.output.lower()


def test_ledger_show_contract_with_outcome(ova_repo: Path, runner: CliRunner) -> None:
    cid = _seed_contract(ova_repo, "oc-ledger-2")
    oid = _seed_outcome(ova_repo, cid, "vo-2")
    result = runner.invoke(app, ["ledger", "show", "--contract", cid])
    assert result.exit_code == 0, result.output
    assert oid in result.output
    assert "ship" in result.output.lower()


def test_ledger_show_contract_not_found(ova_repo: Path, runner: CliRunner) -> None:
    result = runner.invoke(app, ["ledger", "show", "--contract", "oc-nope"])
    assert result.exit_code == 1, result.output
    assert "not found" in result.output.lower()


# ── ledger show --outcome ──────────────────────────────────────────────────


def test_ledger_show_outcome(ova_repo: Path, runner: CliRunner) -> None:
    cid = _seed_contract(ova_repo, "oc-ledger-3")
    oid = _seed_outcome(ova_repo, cid, "vo-3")
    result = runner.invoke(app, ["ledger", "show", "--outcome", oid])
    assert result.exit_code == 0, result.output
    assert oid in result.output
    assert "ship" in result.output.lower()


def test_ledger_show_outcome_not_found(ova_repo: Path, runner: CliRunner) -> None:
    result = runner.invoke(app, ["ledger", "show", "--outcome", "vo-nope"])
    assert result.exit_code == 1, result.output
    assert "not found" in result.output.lower()


# ── ledger show (list) ─────────────────────────────────────────────────────


def test_ledger_show_lists_recent_contracts(ova_repo: Path, runner: CliRunner) -> None:
    _seed_contract(ova_repo, "oc-a", goal="Goal A")
    _seed_contract(ova_repo, "oc-b", goal="Goal B")
    result = runner.invoke(app, ["ledger", "show"])
    assert result.exit_code == 0, result.output
    assert "oc-a" in result.output
    assert "oc-b" in result.output


def test_ledger_show_empty_lists_no_contracts(ova_repo: Path, runner: CliRunner) -> None:
    result = runner.invoke(app, ["ledger", "show"])
    assert result.exit_code == 0, result.output
    assert "contract" in result.output.lower()
