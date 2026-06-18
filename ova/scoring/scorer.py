"""Evidence strength, confidence range, and uncertainty scoring.

Weights are tunable defaults (PRD Appendix D). The aggregate confidence range
is always secondary to the per-criterion decomposition (law 6).
"""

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

EVIDENCE_WEIGHTS: dict[EvidenceKind, float] = {
    EvidenceKind.assumption: 0.10,
    EvidenceKind.lint: 0.15,
    EvidenceKind.git: 0.20,
    EvidenceKind.pr: 0.20,
    EvidenceKind.issue: 0.20,
    EvidenceKind.typecheck: 0.25,
    EvidenceKind.build: 0.35,
    EvidenceKind.coderef: 0.40,
    EvidenceKind.static: 0.30,
    EvidenceKind.test: 0.50,
    EvidenceKind.incident: 0.30,
    EvidenceKind.runtime: 0.70,
    EvidenceKind.trace: 0.80,
}

_RESULT_MULTIPLIER = {
    "pass": 1.0,
    "partial": 0.5,
    "fail": 0.0,
    "unknown": 0.0,
}


def score_evidence_strength(evidence: list[EvidenceRef]) -> float:
    """Weighted evidence strength for a single claim.

    Factors: verifier weight × result multiplier × independence bonus.
    Capped at 1.0.
    """
    if not evidence:
        return 0.0

    total = 0.0
    kinds_seen: set[EvidenceKind] = set()

    for ev in evidence:
        weight = EVIDENCE_WEIGHTS.get(ev.kind, 0.10)
        multiplier = _RESULT_MULTIPLIER.get(ev.result, 0.0)
        total += weight * multiplier
        kinds_seen.add(ev.kind)

    # Independence bonus: 2+ different kinds of evidence → ×1.1
    if len(kinds_seen) >= 2:
        total *= 1.1

    return min(total, 1.0)


def score_confidence_range(
    criteria_results: list[CriterionResult],
    invariant_results: list[InvariantResult],
) -> tuple[float, float]:
    """Bounded [low, high] confidence range.

    high = best-case confidence given evidence (if unverified things turn out fine).
    low  = worst-case confidence (if unverified things turn out bad).
    Both clamped to [0.0, 1.0].
    """
    if not criteria_results:
        return 0.0, 0.0

    # Base: average evidence strength across criteria
    strengths = [score_evidence_strength(cr.evidence) for cr in criteria_results]
    base = sum(strengths) / len(strengths)

    # Discount factors for the pessimistic (low) bound
    unverified_critical = sum(
        1
        for cr in criteria_results
        if cr.criticality == Criticality.critical
        and cr.status == CriterionStatus.unverified
    )
    unchecked_invariants = sum(
        1 for ir in invariant_results if ir.status == InvariantStatus.unchecked
    )

    discount = 0.15 * unverified_critical + 0.10 * unchecked_invariants

    # high: optimistic (base, undiscounted) — capped at 1.0
    high = min(base, 1.0)
    # low: pessimistic (base - discount - uncertainty margin) — floored at 0.0
    low = max(base - discount - 0.1, 0.0)

    return low, high


def score_uncertainty(
    criteria_results: list[CriterionResult],
    invariant_results: list[InvariantResult],
) -> dict:
    """Decompose uncertainty into three types."""
    evidence_uncertainty = sum(
        1
        for cr in criteria_results
        if cr.status == CriterionStatus.unverified
    ) + sum(
        1 for ir in invariant_results if ir.status == InvariantStatus.unchecked
    )

    model_uncertainty = sum(
        1 for cr in criteria_results if cr.status == CriterionStatus.partial
    )

    assumption_uncertainty = sum(
        1 for cr in criteria_results if cr.status == CriterionStatus.assumed
    )

    return {
        "evidence_uncertainty": evidence_uncertainty,
        "model_uncertainty": model_uncertainty,
        "assumption_uncertainty": assumption_uncertainty,
    }
