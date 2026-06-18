"""Tests for the `ova verify` CLI command.

The verifier runner is mocked so no real typecheck/lint/test subprocesses run.
Contracts are seeded directly into the ledger via the repository.
"""

from __future__ import annotations

import json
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
    Evidence,
    EvidenceKind,
    EvidenceResult,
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


def _seed_approved_contract(
    repo_path: Path, *, contract_id: str, with_criteria: bool
) -> str:
    """Insert an approved contract into the ledger and return its id."""
    db = repo_path / ".ova" / "ledger.db"
    conn = get_connection(db)
    try:
        repo = LedgerRepository(conn)
        contract = Contract(
            id=contract_id,
            intent_raw="test intent",
            goal="Test goal",
            acceptance_criteria=(
                [
                    AcceptanceCriterion(
                        id="ac-1",
                        ordinal=1,
                        statement="criterion one",
                        evidence_type_required=EvidenceKind.test,
                        criticality=Criticality.critical,
                    )
                ]
                if with_criteria
                else []
            ),
            non_goals=[],
            invariants=(
                [InvariantRef(id="I-1", statement="invariant one", source_uri="src/app.ts")]
                if with_criteria
                else []
            ),
            affected_surfaces=["src/app.ts"],
            status=ContractStatus.draft,
        )
        repo.create_contract(contract)
        repo.update_contract_status(contract.id, ContractStatus.approved, approved_by="test")
        return contract_id
    finally:
        conn.close()


def _passing_test_evidence() -> list[Evidence]:
    """Mock evidence that passes — maps to criteria with evidence_type_required=test."""
    return [
        Evidence(
            id="ev-pass-1",
            kind=EvidenceKind.test,
            result=EvidenceResult.pass_,
            source_uri="test://passing",
            content_hash="h1",
            verifier_id="unit-test",
        ),
    ]


# ── exit codes ─────────────────────────────────────────────────────────────


def test_verify_contract_not_found_exit_1(ova_repo: Path, runner: CliRunner) -> None:
    result = runner.invoke(app, ["verify", "--contract", "oc-missing"])
    assert result.exit_code == 1, result.output
    assert "not found" in result.output.lower()


def test_verify_ship_exit_0(ova_repo: Path, runner: CliRunner) -> None:
    cid = _seed_approved_contract(ova_repo, contract_id="oc-ship", with_criteria=True)
    with patch("ova.services.verify.VerifierRunner.run_all", return_value=_passing_test_evidence()):
        result = runner.invoke(app, ["verify", "--contract", cid])
    assert result.exit_code == 0, result.output


def test_verify_block_exit_1(ova_repo: Path, runner: CliRunner) -> None:
    cid = _seed_approved_contract(ova_repo, contract_id="oc-block", with_criteria=True)
    with patch("ova.services.verify.VerifierRunner.run_all", return_value=[]):
        result = runner.invoke(app, ["verify", "--contract", cid])
    assert result.exit_code == 1, result.output
    assert "block" in result.output.lower()


def test_verify_renders_receipt(ova_repo: Path, runner: CliRunner) -> None:
    cid = _seed_approved_contract(ova_repo, contract_id="oc-render", with_criteria=True)
    with patch("ova.services.verify.VerifierRunner.run_all", return_value=[]):
        result = runner.invoke(app, ["verify", "--contract", cid])
    assert result.exit_code == 1, result.output
    assert "verdict" in result.output.lower()
    assert "biggest gap" in result.output.lower()
    assert "criterion one" in result.output.lower()


# ── --json ─────────────────────────────────────────────────────────────────


def test_verify_json_output(ova_repo: Path, runner: CliRunner) -> None:
    cid = _seed_approved_contract(ova_repo, contract_id="oc-json", with_criteria=True)
    with patch("ova.services.verify.VerifierRunner.run_all", return_value=_passing_test_evidence()):
        result = runner.invoke(app, ["verify", "--contract", cid, "--json"])
    assert result.exit_code == 0, result.output
    data = json.loads(result.output)
    assert data["contract_id"] == cid
    assert data["verdict"] in ("ship", "ship_with_assumptions")


def test_verify_json_block_output(ova_repo: Path, runner: CliRunner) -> None:
    cid = _seed_approved_contract(ova_repo, contract_id="oc-json-block", with_criteria=True)
    with patch("ova.services.verify.VerifierRunner.run_all", return_value=[]):
        result = runner.invoke(app, ["verify", "--contract", cid, "--json"])
    assert result.exit_code == 1, result.output
    data = json.loads(result.output)
    assert data["verdict"] == "block"


# ── --quick flag is accepted ───────────────────────────────────────────────


def test_verify_quick_flag_accepted(ova_repo: Path, runner: CliRunner) -> None:
    cid = _seed_approved_contract(ova_repo, contract_id="oc-quick", with_criteria=True)
    with patch("ova.services.verify.VerifierRunner.run_all", return_value=_passing_test_evidence()) as mock_run:
        result = runner.invoke(app, ["verify", "--contract", cid, "--quick"])
    assert result.exit_code == 0, result.output
    mock_run.assert_called_once()
    assert mock_run.call_args.kwargs.get("quick") is True
