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
    CriterionStatus,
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


# ── Direct evidence (Fix 4) ────────────────────────────────────────────────


class TestDirectEvidenceMapping:
    """Evidence must directly target a criterion to count toward it.

    When multiple criteria share the same ``evidence_type_required``, a single
    piece of generic evidence of that kind does NOT prove every criterion — it
    must mention the criterion (by id or a keyword from its statement).
    """

    def test_unambiguous_kind_evidence_is_direct(self):
        """A single criterion requiring `test` gets any test evidence (no ambiguity)."""
        criteria = [
            AcceptanceCriterion(
                id="ac-1",
                ordinal=1,
                statement="criterion one",
                evidence_type_required=EvidenceKind.test,
            ),
        ]
        evidence = [
            Evidence(
                id="ev-1",
                kind=EvidenceKind.test,
                result=EvidenceResult.pass_,
                source_uri="test://generic",
                content_hash="h1",
                verifier_id="unit-test",
            ),
        ]
        mapping = map_evidence_to_criteria(evidence, criteria)
        assert len(mapping["ac-1"]) == 1
        assert mapping["ac-1"][0].kind == EvidenceKind.test

    def test_shared_kind_indirect_evidence_not_mapped(self):
        """Two criteria share `test`; generic evidence mentions neither → not mapped."""
        criteria = [
            AcceptanceCriterion(
                id="ac-1",
                ordinal=1,
                statement="alpha criterion about throttle",
                evidence_type_required=EvidenceKind.test,
            ),
            AcceptanceCriterion(
                id="ac-2",
                ordinal=2,
                statement="beta criterion about logging",
                evidence_type_required=EvidenceKind.test,
            ),
        ]
        evidence = [
            Evidence(
                id="ev-1",
                kind=EvidenceKind.test,
                result=EvidenceResult.pass_,
                source_uri="test://generic-suite",
                content_hash="h1",
                verifier_id="unit-test",
            ),
        ]
        mapping = map_evidence_to_criteria(evidence, criteria)
        # Generic evidence doesn't target either criterion → not mapped.
        assert mapping["ac-1"] == []
        assert mapping["ac-2"] == []

    def test_shared_kind_direct_evidence_mapped_by_keyword(self):
        """Two criteria share `test`; evidence mentions criterion 1's keyword."""
        criteria = [
            AcceptanceCriterion(
                id="ac-1",
                ordinal=1,
                statement="Throttle key derives from email hash",
                evidence_type_required=EvidenceKind.test,
            ),
            AcceptanceCriterion(
                id="ac-2",
                ordinal=2,
                statement="Audit log records every login",
                evidence_type_required=EvidenceKind.test,
            ),
        ]
        evidence = [
            Evidence(
                id="ev-1",
                kind=EvidenceKind.test,
                result=EvidenceResult.pass_,
                source_uri="test://throttle",
                content_hash="h1",
                verifier_id="unit-test",
            ),
        ]
        mapping = map_evidence_to_criteria(evidence, criteria)
        assert len(mapping["ac-1"]) == 1  # direct (mentions "throttle")
        assert mapping["ac-2"] == []       # indirect (doesn't mention audit/log)

    def test_direct_evidence_matched_by_criterion_id_in_payload(self):
        """Evidence payload contains the criterion id → direct for that criterion."""
        criteria = [
            AcceptanceCriterion(
                id="ac-special-1",
                ordinal=1,
                statement="obscure unrelated wording here",
                evidence_type_required=EvidenceKind.test,
            ),
            AcceptanceCriterion(
                id="ac-special-2",
                ordinal=2,
                statement="other unrelated wording entirely",
                evidence_type_required=EvidenceKind.test,
            ),
        ]
        evidence = [
            Evidence(
                id="ev-1",
                kind=EvidenceKind.test,
                result=EvidenceResult.pass_,
                source_uri="test://suite",
                payload={"target_criterion": "ac-special-1", "tests": 3, "failures": 0},
                content_hash="h1",
                verifier_id="unit-test",
            ),
        ]
        mapping = map_evidence_to_criteria(evidence, criteria)
        assert len(mapping["ac-special-1"]) == 1  # payload mentions criterion id
        assert mapping["ac-special-2"] == []

    def test_direct_evidence_matched_by_criterion_id_in_source_uri(self):
        """Evidence source_uri contains the criterion id → direct."""
        criteria = [
            AcceptanceCriterion(
                id="ac-uri-1",
                ordinal=1,
                statement="unrelated wording foo bar",
                evidence_type_required=EvidenceKind.test,
            ),
            AcceptanceCriterion(
                id="ac-uri-2",
                ordinal=2,
                statement="more unrelated wording baz qux",
                evidence_type_required=EvidenceKind.test,
            ),
        ]
        evidence = [
            Evidence(
                id="ev-1",
                kind=EvidenceKind.test,
                result=EvidenceResult.pass_,
                source_uri="test://ac-uri-2/throttle-test",
                content_hash="h1",
                verifier_id="unit-test",
            ),
        ]
        mapping = map_evidence_to_criteria(evidence, criteria)
        assert mapping["ac-uri-1"] == []
        assert len(mapping["ac-uri-2"]) == 1  # source_uri mentions criterion id

    def test_multiple_none_criteria_apply_heuristic(self):
        """Two criteria with evidence_type_required=None: apply directness heuristic."""
        criteria = [
            AcceptanceCriterion(
                id="ac-none-1",
                ordinal=1,
                statement="throttle behavior general check",
                evidence_type_required=None,
            ),
            AcceptanceCriterion(
                id="ac-none-2",
                ordinal=2,
                statement="logging behavior general check",
                evidence_type_required=None,
            ),
        ]
        evidence = [
            Evidence(
                id="ev-1",
                kind=EvidenceKind.test,
                result=EvidenceResult.pass_,
                source_uri="test://throttle",
                content_hash="h1",
                verifier_id="unit-test",
            ),
        ]
        mapping = map_evidence_to_criteria(evidence, criteria)
        assert len(mapping["ac-none-1"]) == 1  # mentions "throttle"
        assert mapping["ac-none-2"] == []

    def test_indirect_evidence_leaves_criterion_unverified_end_to_end(
        self, repo, tmp_git_repo
    ):
        """Shared-kind passing evidence that doesn't mention a criterion → UNVERIFIED."""
        contract = Contract(
            id="oc-direct-indirect",
            intent_raw="test",
            goal="test",
            acceptance_criteria=[
                AcceptanceCriterion(
                    id="ac-di-1",
                    ordinal=1,
                    statement="alpha about throttle behavior",
                    evidence_type_required=EvidenceKind.test,
                    criticality=Criticality.critical,
                ),
                AcceptanceCriterion(
                    id="ac-di-2",
                    ordinal=2,
                    statement="beta about logging behavior",
                    evidence_type_required=EvidenceKind.test,
                    criticality=Criticality.critical,
                ),
            ],
            invariants=[InvariantRef(id="I-1", statement="inv", source_uri="src://1")],
            affected_surfaces=["src/app.ts"],
            status=ContractStatus.draft,
        )
        repo.create_contract(contract)
        repo.update_contract_status(contract.id, ContractStatus.approved, approved_by="test")
        service = VerifyService(repo)
        # Generic passing test evidence — mentions neither criterion.
        mock_evidence = [
            Evidence(
                id="ev-1",
                kind=EvidenceKind.test,
                result=EvidenceResult.pass_,
                source_uri="test://generic-suite",
                content_hash="h1",
                verifier_id="unit-test",
            ),
        ]
        with patch.object(service.runner, "run_all", return_value=mock_evidence):
            receipt = service.verify(contract.id, repo_root=tmp_git_repo)
        statuses = {cr.criterion_id: cr.status for cr in receipt.criteria_results}
        assert statuses["ac-di-1"] == CriterionStatus.unverified
        assert statuses["ac-di-2"] == CriterionStatus.unverified
        # Both critical unverified → BLOCK (the bug from issue 4 is fixed).
        assert receipt.verdict == Verdict.block

    def test_direct_evidence_verifies_only_targeted_criterion_end_to_end(
        self, repo, tmp_git_repo
    ):
        """Shared-kind evidence mentioning one criterion verifies ONLY it."""
        contract = Contract(
            id="oc-direct-targeted",
            intent_raw="test",
            goal="test",
            acceptance_criteria=[
                AcceptanceCriterion(
                    id="ac-dt-1",
                    ordinal=1,
                    statement="Throttle key derives from email hash",
                    evidence_type_required=EvidenceKind.test,
                    criticality=Criticality.critical,
                ),
                AcceptanceCriterion(
                    id="ac-dt-2",
                    ordinal=2,
                    statement="Audit log records every login",
                    evidence_type_required=EvidenceKind.test,
                    criticality=Criticality.critical,
                ),
            ],
            invariants=[InvariantRef(id="I-1", statement="inv", source_uri="src://1")],
            affected_surfaces=["src/app.ts"],
            status=ContractStatus.draft,
        )
        repo.create_contract(contract)
        repo.update_contract_status(contract.id, ContractStatus.approved, approved_by="test")
        service = VerifyService(repo)
        mock_evidence = [
            Evidence(
                id="ev-1",
                kind=EvidenceKind.test,
                result=EvidenceResult.pass_,
                source_uri="test://throttle",
                content_hash="h1",
                verifier_id="unit-test",
            ),
        ]
        with patch.object(service.runner, "run_all", return_value=mock_evidence):
            receipt = service.verify(contract.id, repo_root=tmp_git_repo)
        statuses = {cr.criterion_id: cr.status for cr in receipt.criteria_results}
        assert statuses["ac-dt-1"] == CriterionStatus.verified   # direct
        assert statuses["ac-dt-2"] == CriterionStatus.unverified  # indirect
        # One critical unverified → BLOCK.
        assert receipt.verdict == Verdict.block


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

    # ── Fix 7c: receipt next_prompt ──────────────────────────────────────

    def test_verify_receipt_has_next_prompt_when_there_is_a_gap(
        self, repo, approved_contract, tmp_git_repo
    ):
        """When the receipt has a real gap, next_prompt is non-null and references it."""
        service = VerifyService(repo)
        with patch.object(service.runner, "run_all", return_value=[]):
            receipt = service.verify(approved_contract.id, repo_root=tmp_git_repo)
        assert receipt.biggest_gap
        assert "no gaps" not in receipt.biggest_gap.lower()
        assert receipt.next_prompt is not None
        assert receipt.biggest_gap in receipt.next_prompt

    def test_verify_receipt_next_prompt_none_when_no_gaps(
        self, repo, tmp_git_repo
    ):
        """All criteria verified + all invariants held → no gap → next_prompt is None."""
        contract = Contract(
            id="oc-nogap",
            intent_raw="test",
            goal="test",
            acceptance_criteria=[
                AcceptanceCriterion(
                    id="ac-ng-1",
                    ordinal=1,
                    statement="Throttle key derives from email hash",
                    evidence_type_required=EvidenceKind.test,
                    criticality=Criticality.critical,
                ),
                AcceptanceCriterion(
                    id="ac-ng-2",
                    ordinal=2,
                    statement="No lint errors anywhere in the diff",
                    evidence_type_required=EvidenceKind.lint,
                    criticality=Criticality.critical,
                ),
            ],
            invariants=[
                InvariantRef(id="I-1", statement="admin auth", source_uri="src/admin"),
            ],
            affected_surfaces=["src/app.ts"],
            status=ContractStatus.draft,
        )
        repo.create_contract(contract)
        repo.update_contract_status(contract.id, ContractStatus.approved, approved_by="test")
        service = VerifyService(repo)
        # Each criterion gets direct evidence of its required kind (unambiguous,
        # so directness is automatic); the invariant gets matching source_uri evidence.
        mock_evidence = [
            Evidence(
                id="ev-test",
                kind=EvidenceKind.test,
                result=EvidenceResult.pass_,
                source_uri="test://throttle",
                content_hash="h1",
                verifier_id="unit-test",
            ),
            Evidence(
                id="ev-lint",
                kind=EvidenceKind.lint,
                result=EvidenceResult.pass_,
                source_uri="lint://report",
                content_hash="h2",
                verifier_id="lint",
            ),
            Evidence(
                id="ev-inv",
                kind=EvidenceKind.runtime,
                result=EvidenceResult.pass_,
                source_uri="src/admin/middleware.ts",
                content_hash="h3",
                verifier_id="runtime",
            ),
        ]
        with patch.object(service.runner, "run_all", return_value=mock_evidence):
            receipt = service.verify(contract.id, repo_root=tmp_git_repo)
        assert receipt.verdict == Verdict.ship
        assert "no gaps" in receipt.biggest_gap.lower()
        assert receipt.next_prompt is None

    # ── Fix 2: evidence + claim persistence ───────────────────────────────

    def test_verify_persists_evidence_to_ledger(self, repo, approved_contract, tmp_git_repo):
        """Every Evidence item returned by the runner is written to the evidence table."""
        service = VerifyService(repo)
        mock_evidence = [
            Evidence(
                id="ev-persist-1",
                kind=EvidenceKind.test,
                result=EvidenceResult.pass_,
                source_uri="test://1",
                content_hash="h1",
                verifier_id="unit-test",
            ),
            Evidence(
                id="ev-persist-2",
                kind=EvidenceKind.typecheck,
                result=EvidenceResult.pass_,
                source_uri="tsc://1",
                content_hash="h2",
                verifier_id="typecheck",
            ),
        ]
        with patch.object(service.runner, "run_all", return_value=mock_evidence):
            receipt = service.verify(approved_contract.id, repo_root=tmp_git_repo)

        rows = repo.conn.execute("SELECT id, kind FROM evidence ORDER BY id").fetchall()
        ids = {r["id"] for r in rows}
        assert len(rows) == 2
        assert f"{receipt.outcome_id}-ev-persist-1" in ids
        assert f"{receipt.outcome_id}-ev-persist-2" in ids

    def test_verify_persists_claims_to_ledger(self, repo, approved_contract, tmp_git_repo):
        """One Claim row per acceptance criterion, linked to the outcome."""
        service = VerifyService(repo)
        mock_evidence = [
            Evidence(
                id="ev-1",
                kind=EvidenceKind.test,
                result=EvidenceResult.pass_,
                source_uri="test://1",
                content_hash="h1",
                verifier_id="unit-test",
            ),
        ]
        with patch.object(service.runner, "run_all", return_value=mock_evidence):
            receipt = service.verify(approved_contract.id, repo_root=tmp_git_repo)

        rows = repo.conn.execute(
            "SELECT id, contract_id, outcome_id, statement FROM claims ORDER BY id"
        ).fetchall()
        assert len(rows) == len(approved_contract.acceptance_criteria)
        expected_ids = {
            f"cl-{c.id}-{receipt.outcome_id[:8]}" for c in approved_contract.acceptance_criteria
        }
        actual_ids = {r["id"] for r in rows}
        assert actual_ids == expected_ids
        for r in rows:
            assert r["contract_id"] == approved_contract.id
            assert r["outcome_id"] == receipt.outcome_id

    def test_verify_persists_claim_evidence_links(self, repo, approved_contract, tmp_git_repo):
        """claim_evidence rows link each criterion's claim to its DIRECT evidence.

        With direct-evidence semantics (Fix 4), each criterion links only to
        evidence that directly targets it — not to a shared generic test suite.
        The two criteria in ``approved_contract`` both mention "throttle" in
        their statements, so we target each by its criterion id (the strongest
        directness signal) to avoid cross-matching on the shared keyword.
        """
        service = VerifyService(repo)
        mock_evidence = [
            Evidence(
                id="ev-link-1",
                kind=EvidenceKind.test,
                result=EvidenceResult.pass_,
                source_uri="test://ac-test-001-1",
                content_hash="h1",
                verifier_id="unit-test",
            ),
            Evidence(
                id="ev-link-2",
                kind=EvidenceKind.test,
                result=EvidenceResult.pass_,
                source_uri="test://ac-test-001-2",
                content_hash="h2",
                verifier_id="unit-test",
            ),
        ]
        with patch.object(service.runner, "run_all", return_value=mock_evidence):
            receipt = service.verify(approved_contract.id, repo_root=tmp_git_repo)

        rows = repo.conn.execute(
            "SELECT claim_id, evidence_id FROM claim_evidence ORDER BY claim_id, evidence_id"
        ).fetchall()
        # One link per criterion, each to its own direct evidence item.
        assert len(rows) == len(approved_contract.acceptance_criteria)
        ev_ids = {r["evidence_id"] for r in rows}
        assert f"{receipt.outcome_id}-ev-link-1" in ev_ids
        assert f"{receipt.outcome_id}-ev-link-2" in ev_ids
        for r in rows:
            assert r["claim_id"].startswith("cl-")

    def test_verify_indirect_evidence_creates_no_claim_evidence_links(
        self, repo, approved_contract, tmp_git_repo
    ):
        """Generic evidence that doesn't target either criterion → no links (Fix 4)."""
        service = VerifyService(repo)
        mock_evidence = [
            Evidence(
                id="ev-indirect-1",
                kind=EvidenceKind.test,
                result=EvidenceResult.pass_,
                source_uri="test://generic",
                content_hash="h1",
                verifier_id="unit-test",
            ),
        ]
        with patch.object(service.runner, "run_all", return_value=mock_evidence):
            receipt = service.verify(approved_contract.id, repo_root=tmp_git_repo)

        # Evidence is still persisted (audit trail), but no criterion links it.
        ev_rows = repo.conn.execute("SELECT id FROM evidence").fetchall()
        assert any(r["id"] == f"{receipt.outcome_id}-ev-indirect-1" for r in ev_rows)
        links = repo.conn.execute("SELECT * FROM claim_evidence").fetchall()
        assert len(links) == 0

    def test_verify_evidence_ids_prefixed_with_outcome_id(self, repo, approved_contract, tmp_git_repo):
        """Persisted evidence ids are prefixed with the outcome id (no cross-run collision)."""
        service = VerifyService(repo)
        mock_evidence = [
            Evidence(
                id="raw-1",
                kind=EvidenceKind.test,
                result=EvidenceResult.pass_,
                source_uri="test://1",
                content_hash="h1",
                verifier_id="unit-test",
            ),
        ]
        with patch.object(service.runner, "run_all", return_value=mock_evidence):
            receipt = service.verify(approved_contract.id, repo_root=tmp_git_repo)
        rows = repo.conn.execute("SELECT id FROM evidence").fetchall()
        assert len(rows) == 1
        assert rows[0]["id"] == f"{receipt.outcome_id}-raw-1"
        assert rows[0]["id"].startswith(receipt.outcome_id)

    def test_verify_receipt_evidence_refs_use_persisted_ids(self, repo, approved_contract, tmp_git_repo):
        """The receipt's CriterionResult.evidence refs point at persisted (prefixed) ids.

        Uses direct evidence (one per criterion) so the refs are actually populated.
        """
        service = VerifyService(repo)
        mock_evidence = [
            Evidence(
                id="ref-1",
                kind=EvidenceKind.test,
                result=EvidenceResult.pass_,
                source_uri="test://throttle",
                content_hash="h1",
                verifier_id="unit-test",
            ),
            Evidence(
                id="ref-2",
                kind=EvidenceKind.test,
                result=EvidenceResult.pass_,
                source_uri="test://ipv6",
                content_hash="h2",
                verifier_id="unit-test",
            ),
        ]
        with patch.object(service.runner, "run_all", return_value=mock_evidence):
            receipt = service.verify(approved_contract.id, repo_root=tmp_git_repo)
        persisted_ids = {
            r["id"] for r in repo.conn.execute("SELECT id FROM evidence").fetchall()
        }
        assert persisted_ids, "expected evidence rows to be persisted"
        ref_ids = {
            ref.evidence_id
            for cr in receipt.criteria_results
            for ref in cr.evidence
        }
        # At least one criterion has direct evidence, and its ref is persisted.
        assert ref_ids, "expected at least one direct evidence ref in the receipt"
        assert ref_ids.issubset(persisted_ids)

    def test_verify_evidence_ids_unique_across_runs(self, repo, approved_contract, tmp_git_repo):
        """Two verify runs with the same source evidence must not collide in the ledger."""
        service = VerifyService(repo)
        mock_evidence = [
            Evidence(
                id="dup-1",
                kind=EvidenceKind.test,
                result=EvidenceResult.pass_,
                source_uri="test://1",
                content_hash="h1",
                verifier_id="unit-test",
            ),
        ]
        with patch.object(service.runner, "run_all", return_value=mock_evidence):
            r1 = service.verify(approved_contract.id, repo_root=tmp_git_repo)
            r2 = service.verify(approved_contract.id, repo_root=tmp_git_repo)
        assert r1.outcome_id != r2.outcome_id
        rows = repo.conn.execute("SELECT id FROM evidence ORDER BY id").fetchall()
        ids = [r["id"] for r in rows]
        assert len(ids) == len(set(ids))
        assert f"{r1.outcome_id}-dup-1" in ids
        assert f"{r2.outcome_id}-dup-1" in ids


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

    # ── Fix 3: check must be read-only (no ledger writes) ─────────────────

    def test_check_does_not_persist_outcome(self, repo, approved_contract, tmp_git_repo):
        """`ova check` is advisory — it must not create verified outcomes."""
        service = CheckService(repo)
        before = len(repo.list_outcomes(approved_contract.id))
        with patch.object(service.verify_service.runner, "run_all", return_value=[]):
            service.check(approved_contract.id, repo_root=tmp_git_repo)
        after = len(repo.list_outcomes(approved_contract.id))
        assert before == after == 0

    def test_check_does_not_persist_evidence(self, repo, approved_contract, tmp_git_repo):
        """check must not write to the evidence table."""
        service = CheckService(repo)
        with patch.object(service.verify_service.runner, "run_all", return_value=[]):
            service.check(approved_contract.id, repo_root=tmp_git_repo)
        rows = repo.conn.execute("SELECT id FROM evidence").fetchall()
        assert len(rows) == 0

    def test_check_does_not_persist_claims(self, repo, approved_contract, tmp_git_repo):
        """check must not write claims or claim_evidence rows."""
        service = CheckService(repo)
        with patch.object(service.verify_service.runner, "run_all", return_value=[]):
            service.check(approved_contract.id, repo_root=tmp_git_repo)
        claims = repo.conn.execute("SELECT id FROM claims").fetchall()
        links = repo.conn.execute("SELECT * FROM claim_evidence").fetchall()
        assert len(claims) == 0
        assert len(links) == 0

    def test_check_still_returns_biggest_gap_questions_and_scope_drift(
        self, repo, approved_contract, tmp_git_repo
    ):
        """Read-only check still produces biggest_gap, questions, and scope_drift."""
        service = CheckService(repo)
        with patch.object(service.verify_service.runner, "run_all", return_value=[]):
            result = service.check(approved_contract.id, repo_root=tmp_git_repo)
        assert result.biggest_gap != ""
        assert len(result.questions) >= 1
        assert result.next_prompt is not None
        assert isinstance(result.scope_drift, list)
