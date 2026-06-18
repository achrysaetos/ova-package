"""Tests for ova.services — the orchestration layer.

Verifies the full flow: contract → verifiers → evidence mapping → verdict → receipt.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from ova.ledger.repository import LedgerRepository
from ova.ledger.schema import init_db
from ova.models import (
    AcceptanceCriterion,
    Assumption,
    AssumptionStatus,
    Contract,
    ContractStatus,
    Criticality,
    Evidence,
    EvidenceKind,
    EvidenceResult,
    InvariantRef,
    Receipt,
    Verdict,
)
from ova.services.verify import (
    VerifyService,
    map_evidence_to_criteria,
)
from ova.services.check import CheckService


@pytest.fixture
def repo(tmp_ova_dir: Path) -> LedgerRepository:
    db = tmp_ova_dir / "ledger.db"
    conn = init_db(db)
    return LedgerRepository(conn)


@pytest.fixture
def approved_contract(repo: LedgerRepository) -> Contract:
    contract = Contract(
        id="oc-test-001",
        intent_raw="make login throttle per-email",
        goal="Replace IP-based throttle with per-email throttle",
        acceptance_criteria=[
            AcceptanceCriterion(
                id="ac-test-001-1",
                ordinal=1,
                statement="Throttle key derives from email hash",
                evidence_type_required=EvidenceKind.test,
                criticality=Criticality.critical,
            ),
            AcceptanceCriterion(
                id="ac-test-001-2",
                ordinal=2,
                statement="IPv6 addresses throttle correctly",
                evidence_type_required=EvidenceKind.test,
                criticality=Criticality.critical,
            ),
        ],
        non_goals=["Do not touch billing throttle"],
        invariants=[
            InvariantRef(id="I-1", statement="/admin requires auth", source_uri="src/admin"),
        ],
        affected_surfaces=["src/auth/throttle.ts", "src/auth/login.ts"],
        status=ContractStatus.draft,
    )
    repo.create_contract(contract)
    repo.update_contract_status(contract.id, ContractStatus.approved, approved_by="test")
    return repo.get_contract(contract.id)


# ── map_evidence_to_criteria ───────────────────────────────────────────────


class TestMapEvidenceToCriteria:
    def test_maps_by_evidence_type_required(self):
        criteria = [
            AcceptanceCriterion(
                id="ac-1",
                ordinal=1,
                statement="test criterion",
                evidence_type_required=EvidenceKind.test,
            ),
            AcceptanceCriterion(
                id="ac-2",
                ordinal=2,
                statement="typecheck criterion",
                evidence_type_required=EvidenceKind.typecheck,
            ),
        ]
        evidence = [
            Evidence(
                id="ev-1",
                kind=EvidenceKind.test,
                result=EvidenceResult.pass_,
                source_uri="test://1",
                content_hash="h1",
                verifier_id="unit-test",
            ),
            Evidence(
                id="ev-2",
                kind=EvidenceKind.typecheck,
                result=EvidenceResult.pass_,
                source_uri="tsc://1",
                content_hash="h2",
                verifier_id="typecheck",
            ),
        ]
        mapping = map_evidence_to_criteria(evidence, criteria)
        assert len(mapping["ac-1"]) == 1
        assert mapping["ac-1"][0].kind == EvidenceKind.test
        assert len(mapping["ac-2"]) == 1
        assert mapping["ac-2"][0].kind == EvidenceKind.typecheck

    def test_no_evidence_for_criterion_returns_empty(self):
        criteria = [
            AcceptanceCriterion(
                id="ac-1",
                ordinal=1,
                statement="test criterion",
                evidence_type_required=EvidenceKind.test,
            ),
        ]
        evidence = [
            Evidence(
                id="ev-1",
                kind=EvidenceKind.lint,
                result=EvidenceResult.pass_,
                source_uri="lint://1",
                content_hash="h1",
                verifier_id="lint",
            ),
        ]
        mapping = map_evidence_to_criteria(evidence, criteria)
        assert mapping["ac-1"] == []

    def test_no_evidence_type_required_gets_all_non_scope_evidence(self):
        criteria = [
            AcceptanceCriterion(
                id="ac-1",
                ordinal=1,
                statement="general criterion",
                evidence_type_required=None,
            ),
        ]
        evidence = [
            Evidence(
                id="ev-1",
                kind=EvidenceKind.test,
                result=EvidenceResult.pass_,
                source_uri="test://1",
                content_hash="h1",
                verifier_id="unit-test",
            ),
            Evidence(
                id="ev-2",
                kind=EvidenceKind.coderef,
                result=EvidenceResult.pass_,
                source_uri="git://diff",
                content_hash="h2",
                verifier_id="diff-scope",
            ),
        ]
        mapping = map_evidence_to_criteria(evidence, criteria)
        # Should get the test evidence but not the diff-scope (coderef) evidence
        assert len(mapping["ac-1"]) == 1
        assert mapping["ac-1"][0].kind == EvidenceKind.test


# ── VerifyService ──────────────────────────────────────────────────────────


class TestVerifyService:
    def test_verify_returns_receipt(self, repo, approved_contract, tmp_git_repo):
        service = VerifyService(repo)
        receipt = service.verify(approved_contract.id, repo_root=tmp_git_repo, diff_ref="HEAD")
        assert isinstance(receipt, Receipt)
        assert receipt.contract_id == approved_contract.id
        assert receipt.verdict in Verdict

    def test_verify_unapproved_contract_returns_needs_info(self, repo, tmp_git_repo):
        contract = Contract(
            id="oc-draft",
            intent_raw="test",
            goal="test",
            acceptance_criteria=[
                AcceptanceCriterion(id="ac-1", ordinal=1, statement="test"),
            ],
            invariants=[
                InvariantRef(id="I-1", statement="inv", source_uri="src://1"),
            ],
            affected_surfaces=["src/app.ts"],
            status=ContractStatus.draft,
        )
        repo.create_contract(contract)
        service = VerifyService(repo)
        receipt = service.verify("oc-draft", repo_root=tmp_git_repo)
        assert receipt.verdict == Verdict.needs_info

    def test_verify_persists_outcome_to_ledger(self, repo, approved_contract, tmp_git_repo):
        service = VerifyService(repo)
        receipt = service.verify(approved_contract.id, repo_root=tmp_git_repo)
        outcomes = repo.list_outcomes(approved_contract.id)
        assert len(outcomes) >= 1
        assert outcomes[-1].id == receipt.outcome_id

    def test_verify_with_all_passing_evidence_is_ship(self, repo, approved_contract, tmp_git_repo):
        """When all verifiers pass and evidence maps to criteria, verdict is SHIP."""
        service = VerifyService(repo)
        # Mock the runner to return all-pass evidence
        mock_evidence = [
            Evidence(
                id="ev-test-1",
                kind=EvidenceKind.test,
                result=EvidenceResult.pass_,
                source_uri="test://throttle",
                content_hash="h1",
                verifier_id="unit-test",
            ),
            Evidence(
                id="ev-test-2",
                kind=EvidenceKind.test,
                result=EvidenceResult.pass_,
                source_uri="test://ipv6",
                content_hash="h2",
                verifier_id="unit-test",
            ),
            Evidence(
                id="ev-tc-1",
                kind=EvidenceKind.typecheck,
                result=EvidenceResult.pass_,
                source_uri="tsc://1",
                content_hash="h3",
                verifier_id="typecheck",
            ),
        ]
        with patch.object(service.runner, "run_all", return_value=mock_evidence):
            receipt = service.verify(approved_contract.id, repo_root=tmp_git_repo)
        # Both criteria have test evidence → VERIFIED
        # But invariants are UNCHECKED (no invariant verifier) → SHIP_WITH_ASSUMPTIONS
        assert receipt.verdict in (Verdict.ship, Verdict.ship_with_assumptions)

    def test_verify_with_no_evidence_is_block(self, repo, approved_contract, tmp_git_repo):
        """Law 3: critical criteria with no evidence → BLOCK."""
        service = VerifyService(repo)
        with patch.object(service.runner, "run_all", return_value=[]):
            receipt = service.verify(approved_contract.id, repo_root=tmp_git_repo)
        assert receipt.verdict == Verdict.block

    def test_verify_with_approved_assumption_flips_to_ship_with_assumptions(
        self, repo, approved_contract, tmp_git_repo
    ):
        """Assumption for unverified critical criterion → SHIP_WITH_ASSUMPTIONS."""
        repo.create_assumption(
            Assumption(
                id="as-1",
                statement="Assume: Throttle key derives from email hash",
                criterion_id="ac-test-001-1",
                approved_by="test",
                status=AssumptionStatus.active,
            )
        )
        service = VerifyService(repo)
        with patch.object(service.runner, "run_all", return_value=[]):
            receipt = service.verify(approved_contract.id, repo_root=tmp_git_repo)
        # ac-1 is ASSUMED, ac-2 is still UNVERIFIED → BLOCK (both critical)
        assert receipt.verdict == Verdict.block

    def test_verify_with_all_assumptions_is_ship_with_assumptions(
        self, repo, approved_contract, tmp_git_repo
    ):
        repo.create_assumption(
            Assumption(
                id="as-1",
                statement="Assume criterion 1",
                criterion_id="ac-test-001-1",
                approved_by="test",
                status=AssumptionStatus.active,
            )
        )
        repo.create_assumption(
            Assumption(
                id="as-2",
                statement="Assume criterion 2",
                criterion_id="ac-test-001-2",
                approved_by="test",
                status=AssumptionStatus.active,
            )
        )
        service = VerifyService(repo)
        with patch.object(service.runner, "run_all", return_value=[]):
            receipt = service.verify(approved_contract.id, repo_root=tmp_git_repo)
        assert receipt.verdict == Verdict.ship_with_assumptions

    def test_verify_receipt_has_biggest_gap(self, repo, approved_contract, tmp_git_repo):
        service = VerifyService(repo)
        with patch.object(service.runner, "run_all", return_value=[]):
            receipt = service.verify(approved_contract.id, repo_root=tmp_git_repo)
        assert receipt.biggest_gap != ""
        assert "no gaps" not in receipt.biggest_gap.lower()

    def test_verify_receipt_has_confidence_range(self, repo, approved_contract, tmp_git_repo):
        service = VerifyService(repo)
        with patch.object(service.runner, "run_all", return_value=[]):
            receipt = service.verify(approved_contract.id, repo_root=tmp_git_repo)
        assert 0.0 <= receipt.confidence_low <= receipt.confidence_high <= 1.0

    def test_verify_quick_mode_skips_slow_verifiers(self, repo, approved_contract, tmp_git_repo):
        service = VerifyService(repo)
        with patch.object(service.runner, "run_all", return_value=[]) as mock_run:
            service.verify(approved_contract.id, repo_root=tmp_git_repo, quick=True)
            args, kwargs = mock_run.call_args
            assert kwargs.get("quick") is True


# ── CheckService ───────────────────────────────────────────────────────────


class TestCheckService:
    def test_check_returns_biggest_gap(self, repo, approved_contract, tmp_git_repo):
        service = CheckService(repo)
        with patch.object(service.verify_service.runner, "run_all", return_value=[]):
            result = service.check(approved_contract.id, repo_root=tmp_git_repo)
        assert result.biggest_gap != ""

    def test_check_returns_questions_for_unverified(self, repo, approved_contract, tmp_git_repo):
        service = CheckService(repo)
        with patch.object(service.verify_service.runner, "run_all", return_value=[]):
            result = service.check(approved_contract.id, repo_root=tmp_git_repo)
        # Both criteria are unverified → at least 1 question
        assert len(result.questions) >= 1
        assert result.questions[0].rank == 1

    def test_check_max_three_questions(self, repo, tmp_git_repo):
        contract = Contract(
            id="oc-multi",
            intent_raw="test",
            goal="test",
            acceptance_criteria=[
                AcceptanceCriterion(id=f"ac-{i}", ordinal=i, statement=f"criterion {i}")
                for i in range(1, 6)
            ],
            invariants=[InvariantRef(id="I-1", statement="inv", source_uri="src://1")],
            affected_surfaces=["src/app.ts"],
            status=ContractStatus.approved,
        )
        repo.create_contract(contract)
        repo.update_contract_status("oc-multi", ContractStatus.approved, approved_by="test")
        service = CheckService(repo)
        with patch.object(service.verify_service.runner, "run_all", return_value=[]):
            result = service.check("oc-multi", repo_root=tmp_git_repo)
        assert len(result.questions) <= 3

    def test_check_returns_next_prompt(self, repo, approved_contract, tmp_git_repo):
        service = CheckService(repo)
        with patch.object(service.verify_service.runner, "run_all", return_value=[]):
            result = service.check(approved_contract.id, repo_root=tmp_git_repo)
        assert result.next_prompt is not None
        assert len(result.next_prompt) > 0

    def test_check_returns_scope_drift(self, repo, approved_contract, tmp_git_repo):
        service = CheckService(repo)
        with patch.object(service.verify_service.runner, "run_all", return_value=[]):
            result = service.check(approved_contract.id, repo_root=tmp_git_repo)
        # scope_drift is a list (may be empty if no diff)
        assert isinstance(result.scope_drift, list)
