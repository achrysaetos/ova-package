"""Tests for the `ova check` CLI command (advisory, exit 0 always)."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest
from typer.testing import CliRunner

from ova.cli.app import app
from ova.ledger.repository import LedgerRepository
from ova.ledger.schema import get_connection
from ova.models import (
    AcceptanceCriterion,
    Contract,
    ContractStatus,
    Criticality,
    EvidenceKind,
    InvariantRef,
)


@pytest.fixture
def runner() -> CliRunner:
    return CliRunner()


@pytest.fixture
def ova_repo(tmp_git_repo: Path, runner: CliRunner, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(tmp_git_repo)
    runner.invoke(app, ["init"])
    return tmp_git_repo


def _seed_approved_contract(repo_path: Path, contract_id: str) -> str:
    db = repo_path / ".ova" / "ledger.db"
    conn = get_connection(db)
    try:
        repo = LedgerRepository(conn)
        contract = Contract(
            id=contract_id,
            intent_raw="test intent",
            goal="Test goal",
            acceptance_criteria=[
                AcceptanceCriterion(
                    id="ac-1",
                    ordinal=1,
                    statement="criterion one",
                    evidence_type_required=EvidenceKind.test,
                    criticality=Criticality.critical,
                ),
            ],
            non_goals=[],
            invariants=[
                InvariantRef(id="I-1", statement="invariant one", source_uri="src/app.ts"),
            ],
            affected_surfaces=["src/app.ts"],
            status=ContractStatus.draft,
        )
        repo.create_contract(contract)
        repo.update_contract_status(contract.id, ContractStatus.approved, approved_by="test")
        return contract_id
    finally:
        conn.close()


def test_check_contract_not_found_exit_0(ova_repo: Path, runner: CliRunner) -> None:
    result = runner.invoke(app, ["check", "--contract", "oc-missing"])
    assert result.exit_code == 0, result.output
    assert "not found" in result.output.lower()


def test_check_prints_biggest_gap_and_questions(
    ova_repo: Path, runner: CliRunner
) -> None:
    cid = _seed_approved_contract(ova_repo, "oc-check-1")
    with patch("ova.services.verify.VerifierRunner.run_all", return_value=[]):
        result = runner.invoke(app, ["check", "--contract", cid])
    assert result.exit_code == 0, result.output
    assert "biggest gap" in result.output.lower()
    assert "question" in result.output.lower()
    # The single unverified critical criterion should appear in the gap.
    assert "criterion one" in result.output.lower() or "ac-1" in result.output.lower()


def test_check_exit_0_always(ova_repo: Path, runner: CliRunner) -> None:
    cid = _seed_approved_contract(ova_repo, "oc-check-2")
    with patch("ova.services.verify.VerifierRunner.run_all", return_value=[]):
        result = runner.invoke(app, ["check", "--contract", cid, "--diff", "HEAD"])
    assert result.exit_code == 0, result.output
