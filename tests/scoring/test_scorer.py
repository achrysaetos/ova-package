"""Tests for ova.scoring.scorer — evidence weights, confidence, uncertainty."""

from __future__ import annotations

from ova.models import (
    CriterionResult,
    CriterionStatus,
    Criticality,
    EvidenceKind,
    EvidenceRef,
    InvariantResult,
    InvariantStatus,
)
from ova.scoring.scorer import (
    EVIDENCE_WEIGHTS,
    score_evidence_strength,
    score_confidence_range,
    score_uncertainty,
)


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
    evidence: list[EvidenceRef] | None = None,
) -> CriterionResult:
    if evidence is None:
        evidence = [_eref("pass")] if status == CriterionStatus.verified else []
    return CriterionResult(
        criterion_id=cid,
        statement="test criterion",
        status=status,
        evidence=evidence,
        criticality=criticality,
    )


def _iresult(
    iid: str = "I-1",
    status: InvariantStatus = InvariantStatus.held,
) -> InvariantResult:
    return InvariantResult(
        invariant_id=iid,
        statement="test invariant",
        status=status,
        evidence=[_eref("pass")] if status == InvariantStatus.held else [],
    )


# ── EVIDENCE_WEIGHTS ───────────────────────────────────────────────────────


class TestEvidenceWeights:
    def test_assumption_is_lowest(self):
        assert EVIDENCE_WEIGHTS[EvidenceKind.assumption] == 0.10

    def test_test_is_high(self):
        assert EVIDENCE_WEIGHTS[EvidenceKind.test] == 0.50

    def test_typecheck_is_moderate(self):
        assert EVIDENCE_WEIGHTS[EvidenceKind.typecheck] == 0.25

    def test_lint_is_low(self):
        assert EVIDENCE_WEIGHTS[EvidenceKind.lint] == 0.15


# ── score_evidence_strength ────────────────────────────────────────────────


class TestEvidenceStrength:
    def test_empty_evidence_is_zero(self):
        assert score_evidence_strength([]) == 0.0

    def test_single_typecheck_pass(self):
        score = score_evidence_strength([_eref("pass", EvidenceKind.typecheck)])
        assert score == 0.25

    def test_single_test_pass(self):
        score = score_evidence_strength([_eref("pass", EvidenceKind.test)])
        assert score == 0.50

    def test_fail_contributes_zero(self):
        score = score_evidence_strength([_eref("fail", EvidenceKind.test)])
        assert score == 0.0

    def test_partial_contributes_half(self):
        score = score_evidence_strength([_eref("partial", EvidenceKind.test)])
        assert score == 0.25  # 0.50 * 0.5

    def test_unknown_contributes_zero(self):
        score = score_evidence_strength([_eref("unknown", EvidenceKind.test)])
        assert score == 0.0

    def test_multiple_kinds_get_independence_bonus(self):
        ev = [_eref("pass", EvidenceKind.typecheck), _eref("pass", EvidenceKind.test)]
        score = score_evidence_strength(ev)
        # 0.25 + 0.50 = 0.75, with independence bonus ×1.1 = 0.825
        assert abs(score - 0.825) < 0.01

    def test_same_kind_twice_no_independence_bonus(self):
        ev = [_eref("pass", EvidenceKind.test), _eref("pass", EvidenceKind.test)]
        score = score_evidence_strength(ev)
        # 0.50 + 0.50 = 1.0, no bonus (same kind), capped at 1.0
        assert score == 1.0

    def test_capped_at_1(self):
        ev = [
            _eref("pass", EvidenceKind.test),
            _eref("pass", EvidenceKind.typecheck),
            _eref("pass", EvidenceKind.lint),
            _eref("pass", EvidenceKind.build),
        ]
        score = score_evidence_strength(ev)
        assert score <= 1.0


# ── score_confidence_range ─────────────────────────────────────────────────


class TestConfidenceRange:
    def test_all_verified_high_confidence(self):
        cr = [_cresult(status=CriterionStatus.verified, evidence=[_eref("pass", EvidenceKind.test)])]
        ir = [_iresult(status=InvariantStatus.held)]
        low, high = score_confidence_range(cr, ir)
        assert high > 0.4
        assert low > 0.2

    def test_unverified_critical_discounts_range(self):
        cr = [_cresult(
            status=CriterionStatus.unverified,
            evidence=[_eref("partial", EvidenceKind.typecheck)],
        )]
        ir = [_iresult(status=InvariantStatus.held)]
        low, high = score_confidence_range(cr, ir)
        assert high < 0.3
        assert low < high

    def test_unchecked_invariant_discounts_range(self):
        cr = [_cresult(status=CriterionStatus.verified, evidence=[_eref("pass", EvidenceKind.test)])]
        ir_unchecked = [_iresult(status=InvariantStatus.unchecked)]
        ir_held = [_iresult(status=InvariantStatus.held)]
        low_u, high_u = score_confidence_range(cr, ir_unchecked)
        low_h, high_h = score_confidence_range(cr, ir_held)
        # Unchecked invariant widens the range (low goes down)
        assert low_u < low_h

    def test_low_never_exceeds_high(self):
        cr = [_cresult(status=CriterionStatus.unverified)]
        ir = [_iresult(status=InvariantStatus.unchecked)]
        low, high = score_confidence_range(cr, ir)
        assert low <= high

    def test_both_clamped_to_zero_min(self):
        cr = [
            _cresult(status=CriterionStatus.unverified, evidence=[]),
            _cresult(cid="ac-2", status=CriterionStatus.unverified, evidence=[]),
            _cresult(cid="ac-3", status=CriterionStatus.unverified, evidence=[]),
        ]
        ir = [
            _iresult(status=InvariantStatus.unchecked),
            _iresult(iid="I-2", status=InvariantStatus.unchecked),
        ]
        low, high = score_confidence_range(cr, ir)
        assert low >= 0.0
        assert high >= 0.0

    def test_both_clamped_to_one_max(self):
        cr = [_cresult(status=CriterionStatus.verified, evidence=[_eref("pass", EvidenceKind.test)])]
        ir = [_iresult(status=InvariantStatus.held)]
        low, high = score_confidence_range(cr, ir)
        assert high <= 1.0
        assert low <= 1.0


# ── score_uncertainty ──────────────────────────────────────────────────────


class TestUncertainty:
    def test_all_verified_zero_uncertainty(self):
        cr = [_cresult(status=CriterionStatus.verified)]
        ir = [_iresult(status=InvariantStatus.held)]
        u = score_uncertainty(cr, ir)
        assert u["evidence_uncertainty"] == 0
        assert u["model_uncertainty"] == 0
        assert u["assumption_uncertainty"] == 0

    def test_evidence_uncertainty_counts_unverified_and_unchecked(self):
        cr = [
            _cresult(status=CriterionStatus.unverified, evidence=[]),
            _cresult(cid="ac-2", status=CriterionStatus.verified),
        ]
        ir = [
            _iresult(status=InvariantStatus.unchecked),
            _iresult(iid="I-2", status=InvariantStatus.held),
        ]
        u = score_uncertainty(cr, ir)
        assert u["evidence_uncertainty"] == 2

    def test_model_uncertainty_counts_partial(self):
        cr = [_cresult(status=CriterionStatus.partial, evidence=[_eref("partial")])]
        ir = [_iresult(status=InvariantStatus.held)]
        u = score_uncertainty(cr, ir)
        assert u["model_uncertainty"] == 1

    def test_assumption_uncertainty_counts_assumed(self):
        cr = [_cresult(status=CriterionStatus.assumed)]
        ir = [_iresult(status=InvariantStatus.held)]
        u = score_uncertainty(cr, ir)
        assert u["assumption_uncertainty"] == 1

    def test_mixed_uncertainty(self):
        cr = [
            _cresult(status=CriterionStatus.unverified, evidence=[]),
            _cresult(cid="ac-2", status=CriterionStatus.partial, evidence=[_eref("partial")]),
            _cresult(cid="ac-3", status=CriterionStatus.assumed),
            _cresult(cid="ac-4", status=CriterionStatus.verified),
        ]
        ir = [
            _iresult(status=InvariantStatus.unchecked),
            _iresult(iid="I-2", status=InvariantStatus.held),
        ]
        u = score_uncertainty(cr, ir)
        assert u["evidence_uncertainty"] == 2  # 1 unverified + 1 unchecked
        assert u["model_uncertainty"] == 1
        assert u["assumption_uncertainty"] == 1
