"""Integration tests verifying OVA's 7 product laws (PRD section 1).

Focuses on the laws observable through the CLI against a real SQLite ledger
and a real tmp git repo:

  * Law 2 — no evidence means unknown, not pass.
  * Law 3 — critical unverified criteria block by default; an approved
    assumption flips BLOCK to SHIP_WITH_ASSUMPTIONS, never to SHIP.
  * Law 6 — aggregate confidence is secondary to per-criterion evidence.
  * Law 7 — intent is explicit and pre-code, never inferred from the diff.

On the bare tmp git repo only the diff-scope verifier runs, emitting scope
evidence that never maps to per-criterion status; seeded critical criteria
therefore stay UNVERIFIED deterministically without mocking.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest
from typer.testing import CliRunner

from ova.cli.app import app
from ova.ledger.repository import LedgerRepository
from ova.ledger.schema import get_connection
from ova.models import (
    AcceptanceCriterion,
    Assumption,
    AssumptionStatus,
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
def ova_repo(
    tmp_git_repo: Path, runner: CliRunner, monkeypatch: pytest.MonkeyPatch
) -> Path:
    monkeypatch.chdir(tmp_git_repo)
    runner.invoke(app, ["init"])
    return tmp_git_repo


# ── helpers ─────────────────────────────────────────────────────────────────


def _read_conn(repo_path: Path) -> sqlite3.Connection:
    conn = get_connection(repo_path / ".ova" / "ledger.db")
    conn.row_factory = sqlite3.Row
    return conn


def _last_contract_id(repo_path: Path) -> str | None:
    conn = _read_conn(repo_path)
    try:
        row = conn.execute(
            "SELECT id FROM contracts ORDER BY created_at DESC, id DESC LIMIT 1"
        ).fetchone()
        return row["id"] if row is not None else None
    finally:
        conn.close()


def _seed_contract(
    repo_path: Path,
    contract_id: str,
    *,
    criteria: list[AcceptanceCriterion],
    invariants: list[InvariantRef],
    approved: bool = True,
    assumption_for: str | None = None,
) -> str:
    conn = get_connection(repo_path / ".ova" / "ledger.db")
    try:
        repo = LedgerRepository(conn)
        contract = Contract(
            id=contract_id,
            intent_raw="seeded intent",
            goal="Seeded goal",
            acceptance_criteria=criteria,
            non_goals=[],
            invariants=invariants,
            affected_surfaces=["src/app.ts"],
            status=ContractStatus.draft,
        )
        repo.create_contract(contract)
        if approved:
            repo.update_contract_status(
                contract.id, ContractStatus.approved, approved_by="test"
            )
        if assumption_for is not None:
            repo.create_assumption(
                Assumption(
                    id=f"as-{contract_id}",
                    statement="Assume this criterion holds.",
                    criterion_id=assumption_for,
                    approved_by="test-human",
                    status=AssumptionStatus.active,
                )
            )
        return contract_id
    finally:
        conn.close()


_CRITICAL_CRITERIA = [
    AcceptanceCriterion(
        id="ac-law-1",
        ordinal=1,
        statement="Throttle key derives from email hash, not client IP",
        evidence_type_required=EvidenceKind.test,
        criticality=Criticality.critical,
    )
]

_INVARIANTS = [
    InvariantRef(
        id="I-1",
        statement="/admin still requires auth",
        source_uri="src/admin/middleware.ts:12",
    )
]


# ── Law 2: no evidence means unknown, not pass ──────────────────────────────


def test_law2_no_evidence_means_unknown_not_pass(
    ova_repo: Path, runner: CliRunner
) -> None:
    cid = _seed_contract(
        ova_repo, "oc-law2", criteria=_CRITICAL_CRITERIA, invariants=_INVARIANTS
    )
    result = runner.invoke(app, ["verify", "--contract", cid, "--json"])
    assert result.exit_code == 1, result.output

    data = json.loads(result.output)
    assert data["verdict"] == "block"
    assert data["verdict"] != "ship"

    crit = data["criteria_results"][0]
    assert crit["status"] == "unverified"
    assert crit["status"] != "verified"
    assert crit["evidence"] == []


# ── Law 3: critical unverified criteria block by default ────────────────────


def test_law3_critical_unverified_blocks_by_default(
    ova_repo: Path, runner: CliRunner
) -> None:
    cid = _seed_contract(
        ova_repo, "oc-law3-block", criteria=_CRITICAL_CRITERIA, invariants=_INVARIANTS
    )
    result = runner.invoke(app, ["verify", "--contract", cid, "--json"])
    assert result.exit_code == 1, result.output
    assert json.loads(result.output)["verdict"] == "block"


def test_law3_assumption_flips_block_to_ship_with_assumptions(
    ova_repo: Path, runner: CliRunner
) -> None:
    cid = _seed_contract(
        ova_repo,
        "oc-law3-assumed",
        criteria=_CRITICAL_CRITERIA,
        invariants=_INVARIANTS,
        assumption_for="ac-law-1",
    )
    result = runner.invoke(app, ["verify", "--contract", cid, "--json"])
    assert result.exit_code == 0, result.output

    data = json.loads(result.output)
    assert data["verdict"] == "ship_with_assumptions"
    assert data["verdict"] != "ship"
    assert data["criteria_results"][0]["status"] == "assumed"


# ── Law 6: per-criterion evidence is primary, aggregate is secondary ────────


def test_law6_per_criterion_evidence_primary_aggregate_secondary(
    ova_repo: Path, runner: CliRunner
) -> None:
    cid = _seed_contract(
        ova_repo, "oc-law6", criteria=_CRITICAL_CRITERIA, invariants=_INVARIANTS
    )
    result = runner.invoke(app, ["verify", "--contract", cid, "--json"])
    assert result.exit_code == 1, result.output

    data = json.loads(result.output)

    assert isinstance(data["criteria_results"], list)
    assert len(data["criteria_results"]) >= 1
    for cr in data["criteria_results"]:
        assert "status" in cr
        assert "evidence" in cr
        assert "criticality" in cr

    assert "confidence_low" in data
    assert "confidence_high" in data
    assert isinstance(data["confidence_low"], (int, float))
    assert isinstance(data["confidence_high"], (int, float))
    assert data["confidence_low"] <= data["confidence_high"]

    statuses = [cr["status"] for cr in data["criteria_results"]]
    assert "unverified" in statuses
    assert data["verdict"] == "block"


# ── Law 7: intent is explicit and pre-code, never inferred from the diff ────


def test_law7_intent_explicit_and_pre_code(
    ova_repo: Path, runner: CliRunner
) -> None:
    intent = "make login throttle per-email not per-IP"
    result = runner.invoke(app, ["contract", "--template", intent])
    assert result.exit_code == 0, result.output

    cid = _last_contract_id(ova_repo)
    assert cid is not None

    conn = _read_conn(ova_repo)
    try:
        row = conn.execute(
            "SELECT intent_raw, status, human_approved FROM contracts WHERE id=?",
            (cid,),
        ).fetchone()
        assert row["intent_raw"] == intent
        assert row["status"] == "draft"
        assert row["human_approved"] == 0
    finally:
        conn.close()

    assert cid in result.output
