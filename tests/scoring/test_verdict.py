"""Tests for ova.scoring.verdict — deterministic verdict state machine.

These tests enforce product laws 2, 3, and 6:
  - No evidence means unknown, not pass (law 2)
  - Critical unverified criteria block by default (law 3)
  - Aggregate confidence is secondary to per-criterion evidence (law 6)
"""

from __future__ import annotations

from ova.models import (
    AcceptanceCriterion,
    Contract,
    ContractStatus,
    CriterionResult,
    CriterionStatus,
    Criticality,
    EvidenceKind,
    EvidenceRef,
    InvariantResult,
    InvariantStatus,
    InvariantRef,
    Verdict,
)
from ova.scoring.verdict import (
    determine_criterion_status,
    determine_invariant_status,
    determine_verdict,
    find_biggest_gap,
    get_assumptions_needed,
)


# ── Helpers ────────────────────────────────────────────────────────────────

def _eref(result: str, kind: EvidenceKind = EvidenceKind.test) -> EvidenceRef:
    return EvidenceRef(
        evidence_id=f"ev-{result}-{kind.value}",
        kind=kind,
        result=result,
        source_uri=f"test://{result}",
    )


def _cresult(
    cid: str = "ac-1",
    status: CriterionStatus = CriterionStatus.verified,
    criticality: Criticality = Criticality.critical,
    statement: str = "test criterion",
) -> CriterionResult:
    return CriterionResult(
        criterion_id=cid,
        statement=statement,
        status=status,
        evidence=[_eref("pass")] if status == CriterionStatus.verified else [],
        criticality=criticality,
    )


def _iresult(
    iid: str = "I-1",
    status: InvariantStatus = InvariantStatus.held,
    statement: str = "test invariant",
) -> InvariantResult:
    return InvariantResult(
        invariant_id=iid,
        statement=statement,
        status=status,
        evidence=[_eref("pass")] if status == InvariantStatus.held else [],
    )


def _approved_contract(cid: str = "oc-1") -> Contract:
    return Contract(
        id=cid,
        intent_raw="test intent",
        goal="test goal",
        acceptance_criteria=[
            AcceptanceCriterion(
                id="ac-1",
                ordinal=1,
                statement="test criterion",
                criticality=Criticality.critical,
            )
        ],
        invariants=[
            InvariantRef(id="I-1", statement="test invariant", source_uri="test://src"),
        ],
        affected_surfaces=["src/app.ts"],
        status=ContractStatus.approved,
        human_approved=True,
    )


# ── determine_criterion_status ─────────────────────────────────────────────


class TestCriterionStatus:
    def test_all_pass_evidence_is_verified(self):
        ev = [_eref("pass"), _eref("pass", EvidenceKind.typecheck)]
        assert determine_criterion_status(ev) == CriterionStatus.verified

    def test_any_fail_is_failed(self):
        ev = [_eref("pass"), _eref("fail")]
        assert determine_criterion_status(ev) == CriterionStatus.failed

    def test_only_partial_is_partial(self):
        ev = [_eref("partial")]
        assert determine_criterion_status(ev) == CriterionStatus.partial

    def test_no_evidence_no_assumption_is_unverified(self):
        assert determine_criterion_status([]) == CriterionStatus.unverified

    def test_no_evidence_with_assumption_is_assumed(self):
        assert determine_criterion_status([], has_active_assumption=True) == CriterionStatus.assumed

    def test_pass_and_partial_is_verified(self):
        ev = [_eref("pass"), _eref("partial")]
        assert determine_criterion_status(ev) == CriterionStatus.verified

    def test_fail_overrides_assumption(self):
        ev = [_eref("fail")]
        assert determine_criterion_status(ev, has_active_assumption=True) == CriterionStatus.failed

    def test_unknown_result_is_unverified(self):
        ev = [_eref("unknown")]
        assert determine_criterion_status(ev) == CriterionStatus.unverified


# ── determine_invariant_status ─────────────────────────────────────────────


class TestInvariantStatus:
    def test_no_evidence_is_unchecked(self):
        assert determine_invariant_status([]) == InvariantStatus.unchecked

    def test_pass_evidence_is_held(self):
        assert determine_invariant_status([_eref("pass")]) == InvariantStatus.held

    def test_fail_evidence_is_violated(self):
        assert determine_invariant_status([_eref("fail")]) == InvariantStatus.violated

    def test_unknown_result_is_unchecked(self):
        assert determine_invariant_status([_eref("unknown")]) == InvariantStatus.unchecked

    def test_pass_and_fail_is_violated(self):
        ev = [_eref("pass"), _eref("fail")]
        assert determine_invariant_status(ev) == InvariantStatus.violated


# ── determine_verdict ──────────────────────────────────────────────────────


class TestVerdict:
    def test_contract_not_approved_is_needs_info(self):
        contract = _approved_contract()
        contract.status = ContractStatus.draft
        verdict, reason = determine_verdict(contract, [_cresult()], [_iresult()])
        assert verdict == Verdict.needs_info
        assert "approved" in reason

    def test_all_verified_all_held_is_ship(self):
        contract = _approved_contract()
        verdict, reason = determine_verdict(contract, [_cresult()], [_iresult()])
        assert verdict == Verdict.ship

    def test_empty_criteria_is_needs_info(self):
        """An approved contract with no criteria cannot be verified — it's invalid."""
        contract = _approved_contract()
        verdict, reason = determine_verdict(contract, [], [_iresult()])
        assert verdict == Verdict.needs_info
        assert "no acceptance criteria" in reason.lower()

    def test_empty_invariants_is_needs_info(self):
        """An approved contract with no invariants cannot be verified — it's invalid."""
        contract = _approved_contract()
        verdict, reason = determine_verdict(contract, [_cresult()], [])
        assert verdict == Verdict.needs_info
        assert "no invariants" in reason.lower()

    def test_empty_both_is_needs_info(self):
        """Empty criteria AND invariants → NEEDS_INFO, not SHIP."""
        contract = _approved_contract()
        verdict, reason = determine_verdict(contract, [], [])
        assert verdict == Verdict.needs_info

    def test_failed_criterion_is_block(self):
        contract = _approved_contract()
        cr = _cresult(status=CriterionStatus.failed)
        verdict, reason = determine_verdict(contract, [cr], [_iresult()])
        assert verdict == Verdict.block
        assert "FAILED" in reason

    def test_violated_invariant_is_block(self):
        contract = _approved_contract()
        ir = _iresult(status=InvariantStatus.violated)
        verdict, reason = determine_verdict(contract, [_cresult()], [ir])
        assert verdict == Verdict.block
        assert "VIOLATED" in reason

    def test_critical_unverified_is_block(self):
        """Law 3: critical unverified criteria block by default."""
        contract = _approved_contract()
        cr = _cresult(status=CriterionStatus.unverified)
        verdict, reason = determine_verdict(contract, [cr], [_iresult()])
        assert verdict == Verdict.block
        assert "critical" in reason

    def test_critical_partial_is_block(self):
        """Partial critical criteria also block."""
        contract = _approved_contract()
        cr = _cresult(status=CriterionStatus.partial)
        verdict, reason = determine_verdict(contract, [cr], [_iresult()])
        assert verdict == Verdict.block

    def test_critical_assumed_is_ship_with_assumptions(self):
        contract = _approved_contract()
        cr = _cresult(status=CriterionStatus.assumed)
        verdict, reason = determine_verdict(contract, [cr], [_iresult()])
        assert verdict == Verdict.ship_with_assumptions
        assert "assumption" in reason

    def test_non_critical_unverified_is_not_block(self):
        """Non-critical UNVERIFIED should not block."""
        contract = _approved_contract()
        cr = _cresult(
            status=CriterionStatus.verified,
            criticality=Criticality.critical,
        )
        non_critical = _cresult(
            cid="ac-2",
            status=CriterionStatus.unverified,
            criticality=Criticality.important,
        )
        verdict, reason = determine_verdict(contract, [cr, non_critical], [_iresult()])
        assert verdict == Verdict.ship_with_assumptions

    def test_non_critical_unverified_nice_to_have_is_ship_with_assumptions(self):
        contract = _approved_contract()
        cr = _cresult(status=CriterionStatus.verified, criticality=Criticality.critical)
        nice = _cresult(
            cid="ac-2",
            status=CriterionStatus.unverified,
            criticality=Criticality.nice_to_have,
        )
        verdict, reason = determine_verdict(contract, [cr, nice], [_iresult()])
        assert verdict == Verdict.ship_with_assumptions

    def test_all_critical_verified_non_critical_partial_is_ship_with_assumptions(self):
        contract = _approved_contract()
        cr = _cresult(status=CriterionStatus.verified, criticality=Criticality.critical)
        partial = _cresult(
            cid="ac-2",
            status=CriterionStatus.partial,
            criticality=Criticality.important,
        )
        verdict, reason = determine_verdict(contract, [cr, partial], [_iresult()])
        assert verdict == Verdict.ship_with_assumptions

    def test_multiple_criteria_all_verified_is_ship(self):
        contract = _approved_contract()
        c1 = _cresult(cid="ac-1", status=CriterionStatus.verified)
        c2 = _cresult(cid="ac-2", status=CriterionStatus.verified)
        i1 = _iresult(iid="I-1", status=InvariantStatus.held)
        i2 = _iresult(iid="I-2", status=InvariantStatus.held)
        verdict, _ = determine_verdict(contract, [c1, c2], [i1, i2])
        assert verdict == Verdict.ship

    def test_unchecked_invariant_does_not_block(self):
        """Unchecked invariants warn but don't block (no evidence either way)."""
        contract = _approved_contract()
        ir = _iresult(status=InvariantStatus.unchecked)
        verdict, _ = determine_verdict(contract, [_cresult()], [ir])
        assert verdict == Verdict.ship_with_assumptions


# ── get_assumptions_needed ─────────────────────────────────────────────────


class TestAssumptionsNeeded:
    def test_returns_assumption_for_unverified_critical(self):
        cr = _cresult(status=CriterionStatus.unverified, criticality=Criticality.critical)
        needed = get_assumptions_needed([cr])
        assert len(needed) == 1
        assert needed[0].criterion_id == "ac-1"
        assert "Assume" in needed[0].statement

    def test_returns_assumption_for_partial_critical(self):
        cr = _cresult(status=CriterionStatus.partial, criticality=Criticality.critical)
        needed = get_assumptions_needed([cr])
        assert len(needed) == 1

    def test_no_assumptions_for_verified(self):
        cr = _cresult(status=CriterionStatus.verified)
        needed = get_assumptions_needed([cr])
        assert len(needed) == 0

    def test_no_assumptions_for_non_critical(self):
        cr = _cresult(
            status=CriterionStatus.unverified,
            criticality=Criticality.important,
        )
        needed = get_assumptions_needed([cr])
        assert len(needed) == 0

    def test_no_assumptions_for_already_assumed(self):
        cr = _cresult(status=CriterionStatus.assumed)
        needed = get_assumptions_needed([cr])
        assert len(needed) == 0


# ── find_biggest_gap ───────────────────────────────────────────────────────


class TestBiggestGap:
    def test_failed_criterion_is_priority_1(self):
        cr = _cresult(status=CriterionStatus.failed, statement="thing broke")
        ir = _iresult(status=InvariantStatus.violated, statement="invariant broke")
        gap = find_biggest_gap([cr], [ir])
        assert "FAILED" in gap
        assert "thing broke" in gap

    def test_violated_invariant_is_priority_2(self):
        cr = _cresult(status=CriterionStatus.unverified, statement="no test")
        ir = _iresult(status=InvariantStatus.violated, statement="invariant broke")
        gap = find_biggest_gap([cr], [ir])
        assert "VIOLATED" in gap

    def test_unverified_critical_is_priority_3(self):
        cr = _cresult(
            status=CriterionStatus.unverified,
            criticality=Criticality.critical,
            statement="missing test",
        )
        gap = find_biggest_gap([cr], [_iresult()])
        assert "no evidence" in gap or "UNVERIFIED" in gap
        assert "missing test" in gap

    def test_unchecked_invariant_is_priority_4(self):
        cr = _cresult(status=CriterionStatus.verified)
        ir = _iresult(status=InvariantStatus.unchecked, statement="unchecked invariant")
        gap = find_biggest_gap([cr], [ir])
        assert "unchecked" in gap.lower()

    def test_partial_criterion_is_priority_5(self):
        cr = _cresult(
            status=CriterionStatus.partial,
            criticality=Criticality.important,
            statement="weak evidence",
        )
        gap = find_biggest_gap([cr], [_iresult()])
        assert "partial" in gap.lower()

    def test_no_gaps_returns_nothing(self):
        cr = _cresult(status=CriterionStatus.verified)
        ir = _iresult(status=InvariantStatus.held)
        gap = find_biggest_gap([cr], [ir])
        assert "no gaps" in gap.lower()
