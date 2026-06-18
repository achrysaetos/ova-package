"""End-to-end integration tests for the full OVA workflow.

Exercises the real CLI (init -> contract -> approve -> verify -> receipt ->
ledger) against a real SQLite ledger and a real tmp git repo. Verifiers run
for real where they apply; on the bare tmp git repo only the diff-scope
verifier runs (it emits scope evidence that never maps to per-criterion
status), so seeded critical criteria stay UNVERIFIED and produce deterministic
verdicts without mocking.

Covers PRD Appendix A acceptance criteria AC-1 through AC-5.
"""

from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path
from unittest.mock import patch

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


def _parse_contract_id(output: str) -> str | None:
    m = re.search(r"Contract id:\s+(oc-\S+)", output)
    return m.group(1) if m else None


def _get_outcomes(repo_path: Path, contract_id: str) -> list[sqlite3.Row]:
    conn = _read_conn(repo_path)
    try:
        return conn.execute(
            "SELECT * FROM verified_outcomes WHERE contract_id=? ORDER BY created_at",
            (contract_id,),
        ).fetchall()
    finally:
        conn.close()


def _seed_contract(
    repo_path: Path,
    contract_id: str,
    *,
    goal: str = "Seeded goal",
    approved: bool = True,
    criteria: list[AcceptanceCriterion] | None = None,
    invariants: list[InvariantRef] | None = None,
    assumption_for: str | None = None,
) -> str:
    """Insert a contract (optionally approved, optionally with an assumption)."""
    conn = get_connection(repo_path / ".ova" / "ledger.db")
    try:
        repo = LedgerRepository(conn)
        contract = Contract(
            id=contract_id,
            intent_raw="seeded intent",
            goal=goal,
            acceptance_criteria=criteria or [],
            non_goals=[],
            invariants=invariants or [],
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


# ── Test 1: full happy path ─────────────────────────────────────────────────


def test_full_happy_path(ova_repo: Path, runner: CliRunner) -> None:
    init_result = runner.invoke(app, ["init"])
    assert init_result.exit_code == 0, init_result.output

    # Use a seeded contract with real criteria + an assumption (so it ships)
    cid = _seed_contract(
        ova_repo,
        "oc-e2e-happy",
        goal="Test happy path contract",
        criteria=[
            AcceptanceCriterion(
                id="ac-happy-1",
                ordinal=1,
                statement="Test criterion for happy path",
                evidence_type_required=None,
                criticality=Criticality.critical,
            ),
        ],
        invariants=[
            InvariantRef(id="I-happy-1", statement="test invariant", source_uri="src/app.ts"),
        ],
        assumption_for="ac-happy-1",
    )

    verify_result = runner.invoke(app, ["verify", "--contract", cid])
    assert verify_result.exit_code == 0, verify_result.output
    assert "verdict" in verify_result.output.lower()
    assert "ship" in verify_result.output.lower()
    assert "biggest gap" in verify_result.output.lower()

    outcomes = _get_outcomes(ova_repo, cid)
    assert len(outcomes) >= 1
    assert outcomes[0]["verdict"] in ("ship", "ship_with_assumptions")

    ledger_result = runner.invoke(app, ["ledger", "show", "--contract", cid])
    assert ledger_result.exit_code == 0, ledger_result.output
    assert cid in ledger_result.output
    assert outcomes[0]["id"] in ledger_result.output


# ── Test 2: verify with no per-criterion evidence blocks (law 3) ─────────────


def test_verify_blocks_on_unverified_critical_criteria(
    ova_repo: Path, runner: CliRunner
) -> None:
    cid = _seed_contract(
        ova_repo,
        "oc-e2e-block",
        criteria=[
            AcceptanceCriterion(
                id="ac-block-1",
                ordinal=1,
                statement="Throttle key derives from email hash, not client IP",
                evidence_type_required=EvidenceKind.test,
                criticality=Criticality.critical,
            ),
        ],
        invariants=[
            InvariantRef(
                id="I-1",
                statement="/admin still requires auth",
                source_uri="src/admin/middleware.ts:12",
            ),
        ],
    )
    result = runner.invoke(app, ["verify", "--contract", cid])
    assert result.exit_code == 1, result.output
    assert "block" in result.output.lower()

    outcomes = _get_outcomes(ova_repo, cid)
    assert len(outcomes) == 1
    assert outcomes[0]["verdict"] == "block"


# ── Test 2b: verify persists an auditable evidence ledger (Fix 2) ──────────────


def test_verify_persists_evidence_and_claims_to_ledger(
    ova_repo: Path, runner: CliRunner
) -> None:
    cid = _seed_contract(
        ova_repo,
        "oc-e2e-persist",
        criteria=[
            AcceptanceCriterion(
                id="ac-persist-1",
                ordinal=1,
                statement="Throttle key derives from email hash",
                evidence_type_required=EvidenceKind.test,
                criticality=Criticality.critical,
            ),
            AcceptanceCriterion(
                id="ac-persist-2",
                ordinal=2,
                statement="IPv6 addresses throttle correctly",
                evidence_type_required=EvidenceKind.test,
                criticality=Criticality.critical,
            ),
        ],
        invariants=[
            InvariantRef(id="I-1", statement="inv one", source_uri="src/app.ts:1"),
        ],
    )
    result = runner.invoke(app, ["verify", "--contract", cid, "--json"])
    # block is fine — persistence happens regardless of verdict.
    data = json.loads(result.output)
    outcome_id = data["outcome_id"]

    conn = _read_conn(ova_repo)
    try:
        ev_rows = conn.execute("SELECT id FROM evidence").fetchall()
        claim_rows = conn.execute(
            "SELECT id, outcome_id, contract_id FROM claims ORDER BY id"
        ).fetchall()
        link_rows = conn.execute("SELECT * FROM claim_evidence").fetchall()

        # Evidence is persisted and prefixed with the outcome id.
        assert len(ev_rows) >= 1
        assert all(r["id"].startswith(outcome_id) for r in ev_rows)

        # One claim per criterion, each anchored to the outcome + contract.
        assert len(claim_rows) == 2
        expected_claim_ids = {
            f"cl-ac-persist-1-{outcome_id[:8]}",
            f"cl-ac-persist-2-{outcome_id[:8]}",
        }
        assert {r["id"] for r in claim_rows} == expected_claim_ids
        for r in claim_rows:
            assert r["outcome_id"] == outcome_id
            assert r["contract_id"] == cid

        # The scope (coderef) evidence from the diff-scope verifier never maps
        # to a per-criterion claim, so no claim_evidence links exist here.
        assert len(link_rows) == 0
    finally:
        conn.close()


# ── Test 3: template contract flow ──────────────────────────────────────────


def test_template_contract_has_empty_goal_and_draft_status(
    ova_repo: Path, runner: CliRunner
) -> None:
    result = runner.invoke(app, ["contract", "--template", "test intent"])
    assert result.exit_code == 0, result.output
    cid = _last_contract_id(ova_repo)
    assert cid is not None

    conn = _read_conn(ova_repo)
    try:
        row = conn.execute(
            "SELECT goal, status, intent_raw FROM contracts WHERE id=?", (cid,)
        ).fetchone()
        assert row["goal"] == ""
        assert row["status"] == "draft"
        assert row["intent_raw"] == "test intent"
    finally:
        conn.close()

    assert "empty" in result.output.lower()
    assert "Contract id:" in result.output


# ── Test 4: verify unapproved contract -> NEEDS_INFO ─────────────────────────


def test_verify_unapproved_contract_needs_info(
    ova_repo: Path, runner: CliRunner
) -> None:
    result = runner.invoke(app, ["contract", "--template", "unapproved intent"])
    assert result.exit_code == 0, result.output
    cid = _last_contract_id(ova_repo)
    assert cid is not None

    verify_result = runner.invoke(app, ["verify", "--contract", cid])
    assert verify_result.exit_code == 1, verify_result.output
    assert "needs info" in verify_result.output.lower()
    assert "not approved" in verify_result.output.lower()

    outcomes = _get_outcomes(ova_repo, cid)
    assert len(outcomes) == 0


# ── Test 5: check command (AC-5: prompt-bottleneck detection) ────────────────


def test_check_outputs_biggest_gap_and_ranked_questions(
    ova_repo: Path, runner: CliRunner
) -> None:
    cid = _seed_contract(
        ova_repo,
        "oc-e2e-check",
        criteria=[
            AcceptanceCriterion(
                id=f"ac-check-{i}",
                ordinal=i,
                statement=f"criterion number {i}",
                evidence_type_required=EvidenceKind.test,
                criticality=Criticality.critical,
            )
            for i in range(1, 5)
        ],
        invariants=[
            InvariantRef(id="I-1", statement="invariant one", source_uri="src/app.ts:1"),
        ],
    )

    # `ova check` is advisory and must NOT mutate the ledger.
    assert len(_get_outcomes(ova_repo, cid)) == 0

    result = runner.invoke(app, ["check", "--contract", cid])
    assert result.exit_code == 0, result.output

    assert "biggest gap" in result.output.lower()
    assert "question" in result.output.lower()

    flip_count = result.output.lower().count("flips criterion")
    assert 1 <= flip_count <= 3
    assert "ac-check-1" in result.output

    # Fix 3: no outcome/evidence/claims persisted by an advisory check.
    assert len(_get_outcomes(ova_repo, cid)) == 0
    conn = _read_conn(ova_repo)
    try:
        assert len(conn.execute("SELECT id FROM evidence").fetchall()) == 0
        assert len(conn.execute("SELECT id FROM claims").fetchall()) == 0
    finally:
        conn.close()


# ── Test 6: JSON receipt output (AC-2 + AC-4) ────────────────────────────────


def test_verify_json_output_has_receipt_fields(
    ova_repo: Path, runner: CliRunner
) -> None:
    cid = _seed_contract(
        ova_repo,
        "oc-e2e-json",
        criteria=[
            AcceptanceCriterion(
                id="ac-json-1",
                ordinal=1,
                statement="criterion one",
                evidence_type_required=EvidenceKind.test,
                criticality=Criticality.critical,
            ),
        ],
        invariants=[
            InvariantRef(id="I-1", statement="invariant one", source_uri="src/app.ts:1"),
        ],
    )
    result = runner.invoke(app, ["verify", "--contract", cid, "--json"])
    assert result.exit_code == 1, result.output

    data = json.loads(result.output)
    assert data["contract_id"] == cid
    assert data["verdict"] == "block"

    assert isinstance(data["criteria_results"], list)
    assert len(data["criteria_results"]) == 1
    crit = data["criteria_results"][0]
    assert crit["status"] == "unverified"
    assert crit["criterion_id"] == "ac-json-1"
    assert isinstance(crit["evidence"], list)
    assert crit["evidence"] == []

    assert isinstance(data["invariant_results"], list)
    assert len(data["invariant_results"]) == 1
    assert data["invariant_results"][0]["status"] == "unchecked"

    assert "confidence_low" in data
    assert "confidence_high" in data
    assert isinstance(data["biggest_gap"], str) and data["biggest_gap"]
    assert "next_prompt" in data
    assert "scope_check" in data
    assert "assumptions_needed" in data


# ── Test 7: ledger show ──────────────────────────────────────────────────────


def test_ledger_show_lists_and_shows_contract(
    ova_repo: Path, runner: CliRunner
) -> None:
    result = runner.invoke(app, ["contract", "--template", "ledger flow intent"])
    assert result.exit_code == 0, result.output
    cid = _last_contract_id(ova_repo)
    assert cid is not None

    list_result = runner.invoke(app, ["ledger", "show"])
    assert list_result.exit_code == 0, list_result.output
    assert cid in list_result.output

    detail_result = runner.invoke(app, ["ledger", "show", "--contract", cid])
    assert detail_result.exit_code == 0, detail_result.output
    assert cid in detail_result.output
    assert "ledger flow intent" in detail_result.output.lower()
    assert "outcome" in detail_result.output.lower()


# ── AC-1: contract generation via LLM (mocked gateway) ───────────────────────


def test_ac1_contract_generation_via_llm(ova_repo: Path, runner: CliRunner) -> None:
    intent = "make login throttle per-email not per-IP"
    with patch("ova.cli.commands.contract.LLMGateway") as MockGW:
        MockGW.return_value.call.return_value = _valid_llm_contract_json()
        result = runner.invoke(app, ["contract", intent])
    assert result.exit_code == 0, result.output

    cid = _last_contract_id(ova_repo)
    assert cid is not None

    conn = _read_conn(ova_repo)
    try:
        row = conn.execute("SELECT * FROM contracts WHERE id=?", (cid,)).fetchone()
        assert row["status"] == "draft"
        assert row["human_approved"] == 0
        assert row["goal"]
        assert row["intent_raw"] == intent
        assert row["affected_surfaces"] != "[]"
        assert row["required_evidence"] != "[]"
        assert json.loads(row["invariants"])

        crit_rows = conn.execute(
            "SELECT * FROM acceptance_criteria WHERE contract_id=? ORDER BY ordinal",
            (cid,),
        ).fetchall()
        assert len(crit_rows) >= 1
        assert all(r["criticality"] for r in crit_rows)
        assert all(r["statement"] for r in crit_rows)
    finally:
        conn.close()

    assert "Replace IP-based login throttle" in result.output


# ── AC-2: every criterion + invariant mapped to exactly one status ───────────


def test_ac2_every_criterion_and_invariant_mapped(
    ova_repo: Path, runner: CliRunner
) -> None:
    cid = _seed_contract(
        ova_repo,
        "oc-ac2",
        criteria=[
            AcceptanceCriterion(
                id="ac-a",
                ordinal=1,
                statement="first criterion",
                evidence_type_required=EvidenceKind.test,
                criticality=Criticality.critical,
            ),
            AcceptanceCriterion(
                id="ac-b",
                ordinal=2,
                statement="second criterion",
                evidence_type_required=EvidenceKind.lint,
                criticality=Criticality.important,
            ),
        ],
        invariants=[
            InvariantRef(id="I-1", statement="inv one", source_uri="src/admin.ts:12"),
            InvariantRef(id="I-2", statement="inv two", source_uri="src/billing.ts:7"),
        ],
    )
    result = runner.invoke(app, ["verify", "--contract", cid, "--json"])
    assert result.exit_code == 1, result.output
    data = json.loads(result.output)

    valid_criterion_statuses = {"verified", "partial", "unverified", "failed", "assumed"}
    valid_invariant_statuses = {"held", "violated", "unchecked"}
    seen_criterion_ids = set()
    for cr in data["criteria_results"]:
        assert cr["status"] in valid_criterion_statuses
        assert isinstance(cr["evidence"], list)
        seen_criterion_ids.add(cr["criterion_id"])
    assert seen_criterion_ids == {"ac-a", "ac-b"}

    seen_invariant_ids = set()
    for ir in data["invariant_results"]:
        assert ir["status"] in valid_invariant_statuses
        assert isinstance(ir["evidence"], list)
        seen_invariant_ids.add(ir["invariant_id"])
    assert seen_invariant_ids == {"I-1", "I-2"}


# ── AC-3: assumption flips BLOCK -> SHIP_WITH_ASSUMPTIONS, never SHIP ────────


def test_ac3_assumption_flips_block_to_ship_with_assumptions(
    ova_repo: Path, runner: CliRunner
) -> None:
    cid = _seed_contract(
        ova_repo,
        "oc-ac3",
        criteria=[
            AcceptanceCriterion(
                id="ac-ac3-1",
                ordinal=1,
                statement="critical criterion with no evidence",
                evidence_type_required=EvidenceKind.test,
                criticality=Criticality.critical,
            ),
        ],
        invariants=[
            InvariantRef(id="I-1", statement="inv one", source_uri="src/app.ts:1"),
        ],
        assumption_for="ac-ac3-1",
    )
    result = runner.invoke(app, ["verify", "--contract", cid, "--json"])
    assert result.exit_code == 0, result.output
    data = json.loads(result.output)
    assert data["verdict"] == "ship_with_assumptions"
    assert data["verdict"] != "ship"
    assert data["criteria_results"][0]["status"] == "assumed"
