"""VerifyService — orchestrates the full verification flow.

Ties together: ledger → verifier runner → evidence mapping → verdict → receipt.
"""

from __future__ import annotations

import uuid
from pathlib import Path

from ova.ledger.repository import LedgerRepository
from ova.models import (
    AcceptanceCriterion,
    AssumptionNeeded,
    Contract,
    ContractStatus,
    CriterionResult,
    CriterionStatus,
    Criticality,
    Evidence,
    EvidenceKind,
    EvidenceRef,
    InvariantRef,
    InvariantResult,
    InvariantStatus,
    Receipt,
    RepoContext,
    ScopeCheck,
    Verdict,
    VerifiedOutcome,
    VerifyContext,
)
from ova.repo.detect import build_repo_context
from ova.scoring.scorer import score_confidence_range
from ova.scoring.verdict import (
    determine_criterion_status,
    determine_invariant_status,
    determine_verdict,
    find_biggest_gap,
    get_assumptions_needed,
)
from ova.verifiers.runner import VerifierRunner

# Evidence kinds that are scope/structural, not per-criterion
_SCOPE_KINDS = {EvidenceKind.coderef}


def _evidence_to_ref(ev: Evidence) -> EvidenceRef:
    return EvidenceRef(
        evidence_id=ev.id,
        kind=ev.kind,
        result=ev.result.value,
        source_uri=ev.source_uri,
    )


def map_evidence_to_criteria(
    evidence: list[Evidence],
    criteria: list[AcceptanceCriterion],
) -> dict[str, list[EvidenceRef]]:
    """Map evidence items to criteria by evidence_type_required.

    If a criterion has no evidence_type_required, it receives all
    non-scope evidence. Scope evidence (coderef/diff-scope) is never
    mapped to individual criteria.
    """
    mapping: dict[str, list[EvidenceRef]] = {}
    for cr in criteria:
        refs: list[EvidenceRef] = []
        for ev in evidence:
            if ev.kind in _SCOPE_KINDS:
                continue
            if cr.evidence_type_required is not None:
                if ev.kind == cr.evidence_type_required:
                    refs.append(_evidence_to_ref(ev))
            else:
                refs.append(_evidence_to_ref(ev))
        mapping[cr.id] = refs
    return mapping


class VerifyService:
    """Orchestrates the full verify flow: contract → verifiers → receipt."""

    def __init__(self, repo: LedgerRepository) -> None:
        self.repo = repo
        self.runner = VerifierRunner()

    def verify(
        self,
        contract_id: str,
        repo_root: Path | str = ".",
        diff_ref: str = "HEAD",
        quick: bool = False,
    ) -> Receipt:
        """Run full verification and return a Receipt."""
        contract = self.repo.get_contract(contract_id)
        if contract is None:
            return Receipt(
                outcome_id=f"vo-{uuid.uuid4().hex[:8]}",
                contract_id=contract_id,
                diff_ref=diff_ref,
                verdict=Verdict.needs_info,
                biggest_gap=f"contract {contract_id} not found",
            )

        if contract.status != ContractStatus.approved:
            return Receipt(
                outcome_id=f"vo-{uuid.uuid4().hex[:8]}",
                contract_id=contract_id,
                diff_ref=diff_ref,
                verdict=Verdict.needs_info,
                biggest_gap="contract not approved — run `ova contract approve`",
            )

        repo_ctx = build_repo_context(Path(repo_root))
        ctx = VerifyContext(
            repo_ctx=repo_ctx,
            contract=contract,
            diff_ref=diff_ref,
            diff_files=self._get_diff_files(Path(repo_root), diff_ref),
            criteria=contract.acceptance_criteria,
            invariants=contract.invariants,
        )

        evidence = self.runner.run_all(ctx, quick=quick)

        criterion_results = self._build_criterion_results(contract, evidence)
        invariant_results = self._build_invariant_results(contract, evidence)
        scope_check = self._build_scope_check(evidence, contract)

        verdict, _reason = determine_verdict(contract, criterion_results, invariant_results)
        low, high = score_confidence_range(criterion_results, invariant_results)
        gap = find_biggest_gap(criterion_results, invariant_results)
        assumptions = get_assumptions_needed(criterion_results)

        outcome_id = f"vo-{uuid.uuid4().hex[:8]}"
        receipt = Receipt(
            outcome_id=outcome_id,
            contract_id=contract_id,
            diff_ref=diff_ref,
            verdict=verdict,
            criteria_results=criterion_results,
            invariant_results=invariant_results,
            scope_check=scope_check,
            assumptions_needed=assumptions,
            confidence_low=low,
            confidence_high=high,
            biggest_gap=gap,
            next_prompt=None,
        )

        self.repo.create_outcome(
            VerifiedOutcome(
                id=outcome_id,
                contract_id=contract_id,
                diff_ref=diff_ref,
                verdict=verdict,
                confidence_low=low,
                confidence_high=high,
            )
        )

        return receipt

    def _build_criterion_results(
        self, contract: Contract, evidence: list[Evidence]
    ) -> list[CriterionResult]:
        mapping = map_evidence_to_criteria(evidence, contract.acceptance_criteria)
        results: list[CriterionResult] = []
        for cr in contract.acceptance_criteria:
            ev_refs = mapping.get(cr.id, [])
            assumptions = self.repo.get_active_assumptions(criterion_id=cr.id)
            has_assumption = len(assumptions) > 0
            status = determine_criterion_status(ev_refs, has_active_assumption=has_assumption)
            results.append(
                CriterionResult(
                    criterion_id=cr.id,
                    statement=cr.statement,
                    status=status,
                    evidence=ev_refs,
                    criticality=cr.criticality,
                )
            )
        return results

    def _build_invariant_results(
        self, contract: Contract, evidence: list[Evidence]
    ) -> list[InvariantResult]:
        results: list[InvariantResult] = []
        for inv in contract.invariants:
            # For MVP, invariants don't have dedicated verifiers.
            # They are UNCHECKED unless evidence matches by source_uri.
            matching = [
                _evidence_to_ref(ev)
                for ev in evidence
                if inv.source_uri and inv.source_uri in ev.source_uri
            ]
            status = determine_invariant_status(matching)
            results.append(
                InvariantResult(
                    invariant_id=inv.id,
                    statement=inv.statement,
                    status=status,
                    evidence=matching,
                )
            )
        return results

    def _build_scope_check(
        self, evidence: list[Evidence], contract: Contract
    ) -> ScopeCheck:
        affected = contract.affected_surfaces
        drifted: list[str] = []
        for ev in evidence:
            if ev.kind == EvidenceKind.coderef:
                drifted = ev.payload.get("drifted", [])
                break
        return ScopeCheck(affected=affected, drifted=drifted)

    def _get_diff_files(self, repo_root: Path, diff_ref: str) -> list[str]:
        import subprocess

        try:
            result = subprocess.run(
                ["git", "diff", "--name-only", diff_ref],
                cwd=repo_root,
                capture_output=True,
                text=True,
                timeout=10,
            )
            if result.returncode == 0:
                return [f for f in result.stdout.strip().split("\n") if f]
        except Exception:
            pass
        return []
