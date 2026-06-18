"""Tests for ova.ledger.repository.LedgerRepository — written TDD-first.

These tests exercise the data-access layer against a fresh schema (tmp_ledger).
They cover every method in the repository interface and the critical behaviors:
atomic contract creation, append-only evidence/outcomes, JSON field round-trip,
assumption expiry filtering, and the human-approved flag on contract approval.
"""

from __future__ import annotations

import json
import sqlite3

import pytest

from ova.ledger.repository import LedgerRepository
from ova.models import (
    AcceptanceCriterion,
    Assumption,
    AssumptionStatus,
    Claim,
    ClaimStatus,
    ContractStatus,
    Criticality,
    Evidence,
    EvidenceKind,
    EvidenceResult,
    Invariant,
    InvariantRecordStatus,
    LikelyRegression,
    Verdict,
    VerifiedOutcome,
)

PAST = "2020-01-01T00:00:00.000Z"
FUTURE = "2099-12-31T00:00:00.000Z"


# ── module-scoped fixtures ───────────────────────────────────────────────────


@pytest.fixture
def repo(tmp_ledger: sqlite3.Connection) -> LedgerRepository:
    return LedgerRepository(tmp_ledger)


def _evidence(**overrides) -> Evidence:
    base: dict = dict(
        id="ev-1",
        kind=EvidenceKind.test,
        result=EvidenceResult.pass_,
        payload={"file": "throttle.ts", "tests": 3, "passed": 3},
        source_uri="src/auth/throttle.ts",
        content_hash="sha256:abc",
        verifier_id="test-verifier",
        created_at=None,
    )
    base.update(overrides)
    return Evidence.model_validate(base)


def _outcome(**overrides) -> VerifiedOutcome:
    base: dict = dict(
        id="vo-1",
        contract_id="oc-test-001",
        diff_ref="HEAD",
        verdict=Verdict.ship,
        confidence_low=0.8,
        confidence_high=0.95,
        approver=None,
        approved_at=None,
        created_at=None,
    )
    base.update(overrides)
    return VerifiedOutcome.model_validate(base)


def _assumption(**overrides) -> Assumption:
    base: dict = dict(
        id="as-1",
        statement="Assume the test harness is deterministic",
        criterion_id=None,
        invariant_id=None,
        approved_by="human@ova.dev",
        approved_at=None,
        expires_at=None,
        status=AssumptionStatus.active,
    )
    base.update(overrides)
    return Assumption.model_validate(base)


def _invariant(**overrides) -> Invariant:
    base: dict = dict(
        id="I-1",
        statement="/admin still requires auth",
        scope="src/admin",
        source_uri="src/admin/middleware.ts:12",
        status=InvariantRecordStatus.active,
        last_verified_outcome_id=None,
    )
    base.update(overrides)
    return Invariant.model_validate(base)


def _claim(**overrides) -> Claim:
    base: dict = dict(
        id="cl-1",
        contract_id="oc-test-001",
        outcome_id=None,
        statement="Throttle is per-email",
        status=ClaimStatus.asserted,
        confidence_low=0.7,
        confidence_high=0.9,
        source_uri="src/auth/throttle.ts",
        evidence_ids=[],
    )
    base.update(overrides)
    return Claim.model_validate(base)


# ── constructor / pragma ─────────────────────────────────────────────────────


def test_constructor_enables_foreign_keys(tmp_ova_dir):
    """A repository must turn PRAGMA foreign_keys ON for its connection."""
    db = tmp_ova_dir / "raw.db"
    conn = sqlite3.connect(str(db))
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 0
    LedgerRepository(conn)
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    conn.close()


def test_repository_enforces_foreign_keys_on_given_conn(repo):
    assert repo.conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1


# ── create_contract ──────────────────────────────────────────────────────────


def test_create_contract_persists_with_criteria(repo, sample_contract):
    result = repo.create_contract(sample_contract)
    assert result.id == sample_contract.id
    assert result.created_at is not None
    assert result.updated_at is not None

    persisted = repo.get_contract(sample_contract.id)
    assert persisted is not None
    assert len(persisted.acceptance_criteria) == 2
    assert persisted.acceptance_criteria[0].id == "ac-test-001-1"
    assert persisted.acceptance_criteria[0].ordinal == 1
    assert persisted.acceptance_criteria[1].id == "ac-test-001-2"
    assert persisted.acceptance_criteria[1].ordinal == 2


def test_create_contract_is_atomic_criteria_rolled_back_on_failure(repo, sample_contract):
    # collision on criterion id → second criterion insert fails → whole tx rolls back
    sample_contract.acceptance_criteria[1].id = sample_contract.acceptance_criteria[0].id
    with pytest.raises(sqlite3.IntegrityError):
        repo.create_contract(sample_contract)
    assert repo.get_contract(sample_contract.id) is None


def test_create_contract_json_fields_round_trip(repo, sample_contract):
    repo.create_contract(sample_contract)
    got = repo.get_contract(sample_contract.id)
    assert got is not None
    assert got.non_goals == ["Do not change password-rate policy"]
    assert got.affected_surfaces == ["src/auth/throttle.ts", "src/auth/login.ts"]
    assert got.likely_regressions == [
        LikelyRegression(
            id="R-1",
            description="billing path coupling (shared util)",
            source_uri="PR #123",
        )
    ]
    assert got.required_evidence == [
        EvidenceKind.typecheck,
        EvidenceKind.build,
        EvidenceKind.test,
    ]
    assert len(got.invariants) == 1
    assert got.invariants[0].id == "I-1"
    assert got.invariants[0].statement == "/admin still requires auth"
    assert got.invariants[0].source_uri == "src/admin/middleware.ts:12"


def test_create_contract_stores_status_and_human_approved_flags(repo, sample_contract):
    sample_contract.status = ContractStatus.draft
    sample_contract.human_approved = False
    repo.create_contract(sample_contract)
    got = repo.get_contract(sample_contract.id)
    assert got is not None
    assert got.status == ContractStatus.draft
    assert got.human_approved is False
    assert got.human_approved_by is None


# ── get_contract ─────────────────────────────────────────────────────────────


def test_get_contract_returns_none_when_not_found(repo):
    assert repo.get_contract("does-not-exist") is None


def test_get_contract_reconstructs_criteria_in_ordinal_order(repo, sample_contract):
    sample_contract.acceptance_criteria = [
        AcceptanceCriterion(
            id="ac-3", ordinal=3, statement="c3",
            evidence_type_required=EvidenceKind.test, criticality=Criticality.important,
        ),
        AcceptanceCriterion(
            id="ac-1", ordinal=1, statement="c1",
            evidence_type_required=None, criticality=Criticality.critical,
        ),
        AcceptanceCriterion(
            id="ac-2", ordinal=2, statement="c2",
            evidence_type_required=EvidenceKind.lint, criticality=Criticality.nice_to_have,
        ),
    ]
    repo.create_contract(sample_contract)
    got = repo.get_contract(sample_contract.id)
    assert [c.ordinal for c in got.acceptance_criteria] == [1, 2, 3]
    assert got.acceptance_criteria[1].evidence_type_required == EvidenceKind.lint
    assert got.acceptance_criteria[2].criticality == Criticality.important


# ── list_criteria ────────────────────────────────────────────────────────────


def test_list_criteria_returns_all_for_contract(repo, sample_contract):
    repo.create_contract(sample_contract)
    crits = repo.list_criteria(sample_contract.id)
    assert len(crits) == 2
    assert {c.id for c in crits} == {"ac-test-001-1", "ac-test-001-2"}


def test_list_criteria_empty_for_unknown_contract(repo):
    assert repo.list_criteria("nope") == []


# ── update_contract_status ───────────────────────────────────────────────────


def test_update_contract_status_sets_human_approved_when_approved(repo, sample_contract):
    repo.create_contract(sample_contract)
    repo.update_contract_status(
        sample_contract.id, ContractStatus.approved, approved_by="alice@ova.dev"
    )
    got = repo.get_contract(sample_contract.id)
    assert got.status == ContractStatus.approved
    assert got.human_approved is True
    assert got.human_approved_by == "alice@ova.dev"
    assert got.human_approved_at is not None


def test_update_contract_status_does_not_touch_human_approved_for_other_statuses(
    repo, sample_contract
):
    repo.create_contract(sample_contract)
    repo.update_contract_status(sample_contract.id, ContractStatus.active)
    got = repo.get_contract(sample_contract.id)
    assert got.status == ContractStatus.active
    assert got.human_approved is False
    assert got.human_approved_by is None
    assert got.human_approved_at is None


def test_update_contract_status_bumps_updated_at(repo, sample_contract):
    repo.create_contract(sample_contract)
    before = repo.get_contract(sample_contract.id).updated_at
    repo.update_contract_status(sample_contract.id, ContractStatus.active)
    after = repo.get_contract(sample_contract.id).updated_at
    assert after >= before


def test_update_contract_status_raises_when_contract_missing(repo):
    with pytest.raises(ValueError):
        repo.update_contract_status("missing", ContractStatus.approved, approved_by="x")


# ── create_evidence (append-only) ────────────────────────────────────────────


def test_create_evidence_inserts_and_sets_created_at(repo):
    ev = _evidence(created_at=None)
    result = repo.create_evidence(ev)
    assert result.id == "ev-1"
    assert result.created_at is not None
    row = repo.conn.execute(
        "SELECT kind, result, payload, source_uri, content_hash, verifier_id "
        "FROM evidence WHERE id=?",
        ("ev-1",),
    ).fetchone()
    assert row["kind"] == "test"
    assert row["result"] == "pass"
    assert json.loads(row["payload"]) == ev.payload
    assert row["content_hash"] == "sha256:abc"
    assert row["verifier_id"] == "test-verifier"


def test_create_evidence_preserves_provided_created_at(repo):
    ev = _evidence(created_at=PAST)
    result = repo.create_evidence(ev)
    assert result.created_at == PAST


def test_evidence_is_append_only_raises_on_update(repo):
    """Re-creating evidence with an existing id is the only mutation path; it must raise."""
    repo.create_evidence(_evidence(id="ev-1"))
    with pytest.raises(ValueError):
        repo.create_evidence(_evidence(id="ev-1", result=EvidenceResult.fail))


def test_evidence_exposes_no_update_or_delete_method():
    repo = LedgerRepository.__new__(LedgerRepository)
    assert not hasattr(repo, "update_evidence")
    assert not hasattr(repo, "delete_evidence")


# ── append-only enforcement at the DB level (triggers) ───────────────────────


def test_evidence_cannot_be_updated_via_raw_sql(tmp_ledger):
    """The DB-level trigger must block UPDATE on evidence, not just the repository."""
    repo = LedgerRepository(tmp_ledger)
    repo.create_evidence(_evidence(id="ev-1"))
    with pytest.raises(sqlite3.IntegrityError):
        tmp_ledger.execute("UPDATE evidence SET result='fail' WHERE id='ev-1'")


def test_evidence_cannot_be_deleted_via_raw_sql(tmp_ledger):
    """The DB-level trigger must block DELETE on evidence."""
    repo = LedgerRepository(tmp_ledger)
    repo.create_evidence(_evidence(id="ev-1"))
    with pytest.raises(sqlite3.IntegrityError):
        tmp_ledger.execute("DELETE FROM evidence WHERE id='ev-1'")


def test_evidence_insert_still_works_with_triggers(tmp_ledger):
    """Triggers must block only UPDATE/DELETE — INSERT must still succeed."""
    repo = LedgerRepository(tmp_ledger)
    result = repo.create_evidence(_evidence(id="ev-insert"))
    assert result.id == "ev-insert"
    row = tmp_ledger.execute(
        "SELECT result FROM evidence WHERE id=?", ("ev-insert",)
    ).fetchone()
    assert row["result"] == "pass"


# ── create_outcome (append-only) ─────────────────────────────────────────────


def test_create_outcome_inserts_and_sets_created_at(repo, sample_contract):
    repo.create_contract(sample_contract)
    vo = _outcome()
    result = repo.create_outcome(vo)
    assert result.id == "vo-1"
    assert result.created_at is not None
    row = repo.conn.execute(
        "SELECT verdict, confidence_low, confidence_high FROM verified_outcomes WHERE id=?",
        ("vo-1",),
    ).fetchone()
    assert row["verdict"] == "ship"
    assert row["confidence_low"] == 0.8
    assert row["confidence_high"] == 0.95


def test_create_outcome_requires_existing_contract(repo):
    with pytest.raises(sqlite3.IntegrityError):
        repo.create_outcome(_outcome(contract_id="no-such-contract"))


def test_outcome_is_append_only_raises_on_update(repo, sample_contract):
    repo.create_contract(sample_contract)
    repo.create_outcome(_outcome(id="vo-1"))
    with pytest.raises(ValueError):
        repo.create_outcome(_outcome(id="vo-1", verdict=Verdict.block))


def test_outcome_exposes_no_update_or_delete_method():
    repo = LedgerRepository.__new__(LedgerRepository)
    assert not hasattr(repo, "update_outcome")
    assert not hasattr(repo, "delete_outcome")


# ── outcome append-only enforcement at the DB level (triggers) ───────────────


def test_outcome_cannot_be_updated_via_raw_sql(tmp_ledger, sample_contract):
    """The DB-level trigger must block UPDATE on verified_outcomes."""
    repo = LedgerRepository(tmp_ledger)
    repo.create_contract(sample_contract)
    repo.create_outcome(_outcome(id="vo-1"))
    with pytest.raises(sqlite3.IntegrityError):
        tmp_ledger.execute("UPDATE verified_outcomes SET verdict='block' WHERE id='vo-1'")


def test_outcome_cannot_be_deleted_via_raw_sql(tmp_ledger, sample_contract):
    """The DB-level trigger must block DELETE on verified_outcomes."""
    repo = LedgerRepository(tmp_ledger)
    repo.create_contract(sample_contract)
    repo.create_outcome(_outcome(id="vo-1"))
    with pytest.raises(sqlite3.IntegrityError):
        tmp_ledger.execute("DELETE FROM verified_outcomes WHERE id='vo-1'")


def test_outcome_insert_still_works_with_triggers(tmp_ledger, sample_contract):
    """Triggers must block only UPDATE/DELETE — INSERT must still succeed."""
    repo = LedgerRepository(tmp_ledger)
    repo.create_contract(sample_contract)
    result = repo.create_outcome(_outcome(id="vo-insert"))
    assert result.id == "vo-insert"
    row = tmp_ledger.execute(
        "SELECT verdict FROM verified_outcomes WHERE id=?", ("vo-insert",)
    ).fetchone()
    assert row["verdict"] == "ship"


# ── list_outcomes ────────────────────────────────────────────────────────────


def test_list_outcomes_returns_all_for_contract(repo, sample_contract):
    repo.create_contract(sample_contract)
    repo.create_outcome(_outcome(id="vo-1"))
    repo.create_outcome(_outcome(id="vo-2"))
    outcomes = repo.list_outcomes(sample_contract.id)
    assert {o.id for o in outcomes} == {"vo-1", "vo-2"}
    assert all(o.contract_id == sample_contract.id for o in outcomes)
    assert all(o.verdict == Verdict.ship for o in outcomes)


def test_list_outcomes_empty_for_contract_with_none(repo, sample_contract):
    repo.create_contract(sample_contract)
    assert repo.list_outcomes(sample_contract.id) == []


def test_list_outcomes_empty_for_unknown_contract(repo):
    assert repo.list_outcomes("nope") == []


# ── create_assumption ────────────────────────────────────────────────────────


def test_create_assumption_inserts_and_sets_approved_at(repo):
    a = _assumption(approved_at=None)
    result = repo.create_assumption(a)
    assert result.id == "as-1"
    assert result.approved_at is not None
    row = repo.conn.execute(
        "SELECT statement, status, approved_by FROM assumptions WHERE id=?", ("as-1",)
    ).fetchone()
    assert row["statement"] == a.statement
    assert row["status"] == "active"
    assert row["approved_by"] == "human@ova.dev"


def test_create_assumption_preserves_provided_approved_at(repo):
    a = _assumption(approved_at=PAST)
    result = repo.create_assumption(a)
    assert result.approved_at == PAST


# ── get_active_assumptions ───────────────────────────────────────────────────


def test_get_active_assumptions_filters_expired_and_revoked(repo):
    repo.create_assumption(_assumption(id="as-1", expires_at=None))                  # kept
    repo.create_assumption(_assumption(id="as-2", expires_at=FUTURE))                # kept
    repo.create_assumption(_assumption(id="as-3", expires_at=PAST))                  # expired
    repo.create_assumption(_assumption(id="as-4", status=AssumptionStatus.revoked))  # revoked
    repo.create_assumption(_assumption(id="as-5", status=AssumptionStatus.expired))  # expired

    active = repo.get_active_assumptions()
    assert {a.id for a in active} == {"as-1", "as-2"}


def test_get_active_assumptions_filters_by_criterion(repo, sample_contract):
    repo.create_contract(sample_contract)
    crit_a = sample_contract.acceptance_criteria[0].id
    crit_b = sample_contract.acceptance_criteria[1].id
    repo.create_assumption(_assumption(id="as-a", criterion_id=crit_a))
    repo.create_assumption(_assumption(id="as-b", criterion_id=crit_b))
    result = repo.get_active_assumptions(criterion_id=crit_a)
    assert {a.id for a in result} == {"as-a"}


def test_get_active_assumptions_filters_by_invariant(repo):
    repo.create_invariant(_invariant(id="I-1"))
    repo.create_invariant(_invariant(id="I-2"))
    repo.create_assumption(_assumption(id="as-1", invariant_id="I-1"))
    repo.create_assumption(_assumption(id="as-2", invariant_id="I-2"))
    result = repo.get_active_assumptions(invariant_id="I-1")
    assert {a.id for a in result} == {"as-1"}


def test_get_active_assumptions_empty_when_none_active(repo):
    repo.create_assumption(_assumption(id="as-1", expires_at=PAST))
    assert repo.get_active_assumptions() == []


# ── create_invariant (upsert) ────────────────────────────────────────────────


def test_create_invariant_inserts_new(repo):
    inv = _invariant(id="I-1")
    result = repo.create_invariant(inv)
    assert result.id == "I-1"
    assert result.created_at is not None
    got = repo.get_invariant("I-1")
    assert got is not None
    assert got.statement == inv.statement
    assert got.scope == "src/admin"
    assert got.status == InvariantRecordStatus.active


def test_create_invariant_upserts_existing(repo):
    repo.create_invariant(
        _invariant(id="I-1", statement="original", scope="src/a", status=InvariantRecordStatus.active)
    )
    orig = repo.get_invariant("I-1")
    repo.create_invariant(
        _invariant(id="I-1", statement="updated", scope="src/b", status=InvariantRecordStatus.violated)
    )
    got = repo.get_invariant("I-1")
    assert got.statement == "updated"
    assert got.scope == "src/b"
    assert got.status == InvariantRecordStatus.violated
    # created_at preserved across upsert
    assert got.created_at == orig.created_at
    # updated_at bumped
    assert got.updated_at >= orig.updated_at


def test_create_invariant_can_link_to_outcome(repo, sample_contract):
    repo.create_contract(sample_contract)
    repo.create_outcome(_outcome(id="vo-1"))
    repo.create_invariant(_invariant(id="I-1", last_verified_outcome_id="vo-1"))
    got = repo.get_invariant("I-1")
    assert got.last_verified_outcome_id == "vo-1"


# ── get_invariant / list_invariants ──────────────────────────────────────────


def test_get_invariant_returns_none_when_not_found(repo):
    assert repo.get_invariant("nope") is None


def test_list_invariants_returns_all(repo):
    repo.create_invariant(_invariant(id="I-1", scope="src/a"))
    repo.create_invariant(_invariant(id="I-2", scope="src/b"))
    assert {i.id for i in repo.list_invariants()} == {"I-1", "I-2"}


def test_list_invariants_filters_by_scope(repo):
    repo.create_invariant(_invariant(id="I-1", scope="src/a"))
    repo.create_invariant(_invariant(id="I-2", scope="src/b"))
    repo.create_invariant(_invariant(id="I-3", scope="src/a"))
    assert {i.id for i in repo.list_invariants(scope="src/a")} == {"I-1", "I-3"}


def test_list_invariants_includes_null_scope(repo):
    repo.create_invariant(_invariant(id="I-1", scope=None))
    result = repo.list_invariants()
    assert len(result) == 1
    assert result[0].scope is None


# ── create_claim / link_claim_evidence ───────────────────────────────────────


def test_create_claim_inserts_row(repo, sample_contract):
    repo.create_contract(sample_contract)
    claim = _claim(contract_id=sample_contract.id)
    result = repo.create_claim(claim)
    assert result.id == "cl-1"
    assert result.created_at is not None
    row = repo.conn.execute(
        "SELECT statement, status, confidence_low FROM claims WHERE id=?", ("cl-1",)
    ).fetchone()
    assert row["statement"] == claim.statement
    assert row["status"] == "asserted"
    assert row["confidence_low"] == 0.7


def test_link_claim_evidence_creates_link(repo, sample_contract):
    repo.create_contract(sample_contract)
    repo.create_evidence(_evidence(id="ev-1"))
    repo.create_claim(_claim(id="cl-1", contract_id=sample_contract.id))
    repo.link_claim_evidence("cl-1", "ev-1")
    row = repo.conn.execute(
        "SELECT 1 FROM claim_evidence WHERE claim_id=? AND evidence_id=?",
        ("cl-1", "ev-1"),
    ).fetchone()
    assert row is not None


def test_link_claim_evidence_requires_existing_claim_and_evidence(repo):
    with pytest.raises(sqlite3.IntegrityError):
        repo.link_claim_evidence("no-claim", "no-evidence")


# ── get_contract_with_outcomes ───────────────────────────────────────────────


def test_get_contract_with_outcomes_returns_contract_and_outcomes(repo, sample_contract):
    repo.create_contract(sample_contract)
    repo.create_outcome(_outcome(id="vo-1"))
    repo.create_outcome(_outcome(id="vo-2"))
    result = repo.get_contract_with_outcomes(sample_contract.id)
    assert result["contract"] is not None
    assert result["contract"].id == sample_contract.id
    assert {o.id for o in result["outcomes"]} == {"vo-1", "vo-2"}


def test_get_contract_with_outcomes_returns_none_contract_when_missing(repo):
    result = repo.get_contract_with_outcomes("nope")
    assert result["contract"] is None
    assert result["outcomes"] == []
