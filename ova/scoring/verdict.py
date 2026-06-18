"""Verdict state machine — deterministic decision tree.

Implements product laws 2, 3, and 6:
  - No evidence means unknown, not pass (law 2)
  - Critical unverified criteria block by default (law 3)
  - Aggregate confidence is secondary to per-criterion evidence (law 6)
"""

from __future__ import annotations

from ova.models import (
    AssumptionNeeded,
    Contract,
    ContractStatus,
    CriterionResult,
    CriterionStatus,
    Criticality,
    EvidenceRef,
    InvariantResult,
    InvariantStatus,
    Verdict,
)


def determine_criterion_status(
    evidence: list[EvidenceRef],
    has_active_assumption: bool = False,
) -> CriterionStatus:
    """Deterministic per-criterion status from mapped evidence."""
    if not evidence:
        if has_active_assumption:
            return CriterionStatus.assumed
        return CriterionStatus.unverified

    has_fail = any(e.result == "fail" for e in evidence)
    has_pass = any(e.result == "pass" for e in evidence)
    has_partial = any(e.result == "partial" for e in evidence)

    if has_fail:
        return CriterionStatus.failed

    if has_pass:
        return CriterionStatus.verified

    if has_partial:
        return CriterionStatus.partial

    # Only unknown results
    if has_active_assumption:
        return CriterionStatus.assumed
    return CriterionStatus.unverified


def determine_invariant_status(evidence: list[EvidenceRef]) -> InvariantStatus:
    """Deterministic per-invariant status from mapped evidence."""
    if not evidence:
        return InvariantStatus.unchecked

    has_fail = any(e.result == "fail" for e in evidence)
    has_pass = any(e.result == "pass" for e in evidence)

    if has_fail:
        return InvariantStatus.violated

    if has_pass:
        return InvariantStatus.held

    return InvariantStatus.unchecked


def determine_verdict(
    contract: Contract,
    criteria_results: list[CriterionResult],
    invariant_results: list[InvariantResult],
) -> tuple[Verdict, str]:
    """Deterministic verdict decision tree.

    Returns (verdict, reason_string).
    """
    if contract.status != ContractStatus.approved:
        return Verdict.needs_info, "contract not approved"

    # Reject invalid contracts: empty criteria or invariants
    if not criteria_results:
        return Verdict.needs_info, "contract has no acceptance criteria — fill in the contract"

    if not invariant_results:
        return Verdict.needs_info, "contract has no invariants — fill in the contract"

    # Hard blocks (law 1 + law 2)
    for cr in criteria_results:
        if cr.status == CriterionStatus.failed:
            return Verdict.block, f"criterion {cr.criterion_id} FAILED: {cr.statement}"

    for ir in invariant_results:
        if ir.status == InvariantStatus.violated:
            return Verdict.block, f"invariant {ir.invariant_id} VIOLATED: {ir.statement}"

    # Law 3: critical unverified block by default
    critical_unresolved = [
        cr
        for cr in criteria_results
        if cr.criticality == Criticality.critical
        and cr.status in (CriterionStatus.unverified, CriterionStatus.partial)
    ]

    if critical_unresolved:
        ids = ", ".join(cr.criterion_id for cr in critical_unresolved)
        return Verdict.block, f"critical criteria without evidence or assumption: {ids}"

    # All critical criteria resolved (VERIFIED or ASSUMED)
    assumptions_used = any(
        cr.status == CriterionStatus.assumed for cr in criteria_results
    )

    if assumptions_used:
        return Verdict.ship_with_assumptions, "resolved with assumptions"

    # Check if everything is fully verified
    all_verified = all(
        cr.status == CriterionStatus.verified for cr in criteria_results
    )
    all_held = all(
        ir.status == InvariantStatus.held for ir in invariant_results
    )

    if all_verified and all_held:
        return Verdict.ship, "all criteria verified, all invariants held"

    # Some non-critical gaps remain
    return Verdict.ship_with_assumptions, "non-critical gaps remain"


def get_assumptions_needed(
    criteria_results: list[CriterionResult],
) -> list[AssumptionNeeded]:
    """Generate AssumptionNeeded for each UNVERIFIED or PARTIAL critical criterion."""
    needed = []
    for cr in criteria_results:
        if cr.criticality != Criticality.critical:
            continue
        if cr.status in (CriterionStatus.unverified, CriterionStatus.partial):
            needed.append(
                AssumptionNeeded(
                    criterion_id=cr.criterion_id,
                    statement=f"Assume: {cr.statement}",
                )
            )
    return needed


def find_biggest_gap(
    criteria_results: list[CriterionResult],
    invariant_results: list[InvariantResult],
) -> str:
    """Return the most important missing piece, by priority."""
    # Priority 1: FAILED criterion
    for cr in criteria_results:
        if cr.status == CriterionStatus.failed:
            return f"criterion {cr.criterion_id} FAILED: {cr.statement}"

    # Priority 2: VIOLATED invariant
    for ir in invariant_results:
        if ir.status == InvariantStatus.violated:
            return f"invariant {ir.invariant_id} VIOLATED: {ir.statement}"

    # Priority 3: UNVERIFIED critical criterion
    for cr in criteria_results:
        if cr.criticality == Criticality.critical and cr.status == CriterionStatus.unverified:
            return f"no evidence for criterion {cr.criterion_id}: {cr.statement}"

    # Priority 4: UNCHECKED invariant
    for ir in invariant_results:
        if ir.status == InvariantStatus.unchecked:
            return f"invariant {ir.invariant_id} unchecked: {ir.statement}"

    # Priority 5: PARTIAL criterion
    for cr in criteria_results:
        if cr.status == CriterionStatus.partial:
            return f"partial evidence for criterion {cr.criterion_id}: {cr.statement}"

    return "no gaps detected"
