"""VerifyService — orchestrates the full verification flow.

Ties together: ledger → verifier runner → evidence mapping → verdict → receipt.
"""

from __future__ import annotations

import json
import uuid
from pathlib import Path

from ova.ledger.repository import LedgerRepository
from ova.models import (
    AcceptanceCriterion,
    AssumptionNeeded,
    Claim,
    ClaimStatus,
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


def _remap_refs(
    refs: list[EvidenceRef], id_map: dict[str, str]
) -> list[EvidenceRef]:
    """Return copies of ``refs`` with evidence_ids rewritten via ``id_map``."""
    return [
        ref.model_copy(update={"evidence_id": id_map.get(ref.evidence_id, ref.evidence_id)})
        for ref in refs
    ]


def map_evidence_to_criteria(
    evidence: list[Evidence],
    criteria: list[AcceptanceCriterion],
) -> dict[str, list[EvidenceRef]]:
    """Map evidence to criteria, requiring evidence to be DIRECT for a criterion.

    Evidence is "direct" for a criterion when it unambiguously targets that
    criterion. Two cases:

      1. Unambiguous — only one criterion requires a given evidence kind (or
         only one criterion has ``evidence_type_required=None``): any matching
         evidence is direct for it.
      2. Ambiguous — multiple criteria share the same ``evidence_type_required``
         (or both have ``None``): evidence is direct only if its ``source_uri``
         or ``payload`` mentions the criterion id or a keyword from its
         statement (``_is_direct_evidence`` heuristic).

    Indirect evidence is NOT mapped — a generic passing test suite does not
    prove three different claims (Fix 4). Scope evidence (coderef) is never
    mapped to individual criteria.
    """
    # Count how many criteria share each evidence_type_required (incl. None),
    # so we can skip the heuristic when a kind is unambiguous.
    kind_counts: dict[str | None, int] = {}
    for cr in criteria:
        key = cr.evidence_type_required.value if cr.evidence_type_required else None
        kind_counts[key] = kind_counts.get(key, 0) + 1

    mapping: dict[str, list[EvidenceRef]] = {}
    for cr in criteria:
        key = cr.evidence_type_required.value if cr.evidence_type_required else None
        ambiguous = kind_counts.get(key, 0) > 1
        refs: list[EvidenceRef] = []
        for ev in evidence:
            if ev.kind in _SCOPE_KINDS:
                continue
            if cr.evidence_type_required is not None and ev.kind != cr.evidence_type_required:
                continue
            # When the kind is shared across multiple criteria, require a
            # directness signal so one generic evidence item can't verify them all.
            if ambiguous and not _is_direct_evidence(ev, cr):
                continue
            refs.append(_evidence_to_ref(ev))
        mapping[cr.id] = refs
    return mapping


def _is_direct_evidence(ev: Evidence, cr: AcceptanceCriterion) -> bool:
    """Heuristic: evidence is direct if its source_uri or payload mentions the
    criterion id or a keyword from the criterion statement.

    Honest about being a heuristic — it says "this evidence appears to directly
    target this criterion," not "this criterion is proven."
    """
    target_signals = [cr.id.lower()]
    # First 3 significant words (len > 3) from the criterion statement.
    words = [w.lower() for w in cr.statement.split() if len(w.strip()) > 3]
    target_signals.extend(words[:3])

    haystack = (ev.source_uri + " " + json.dumps(ev.payload, sort_keys=True)).lower()
    return any(signal in haystack for signal in target_signals)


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

        evidence, criterion_results, invariant_results, scope_check = self._run_and_map(
            contract, repo_root, diff_ref, quick=quick
        )

        verdict, _reason = determine_verdict(contract, criterion_results, invariant_results)
        low, high = score_confidence_range(criterion_results, invariant_results)
        gap = find_biggest_gap(criterion_results, invariant_results)
        assumptions = get_assumptions_needed(criterion_results)

        # Derive next_prompt from the biggest gap (Fix 7c): surface the single
        # most important missing piece as an actionable prompt, or null when
        # there is nothing left to do.
        if gap and "no gaps" not in gap.lower():
            next_prompt = (
                f"Before shipping: {gap}. "
                "Consider adding evidence or approving an assumption."
            )
        else:
            next_prompt = None

        outcome_id = f"vo-{uuid.uuid4().hex[:8]}"

        # Prefix evidence ids with the outcome id so the same source evidence
        # stored across multiple verify runs never collides (append-only table).
        id_map = {ev.id: f"{outcome_id}-{ev.id}" for ev in evidence}
        persisted_evidence = [
            ev.model_copy(update={"id": id_map[ev.id]}) for ev in evidence
        ]
        criterion_results = [
            cr.model_copy(update={"evidence": _remap_refs(cr.evidence, id_map)})
            for cr in criterion_results
        ]
        invariant_results = [
            ir.model_copy(update={"evidence": _remap_refs(ir.evidence, id_map)})
            for ir in invariant_results
        ]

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
            next_prompt=next_prompt,
        )

        # ── Persist the auditable evidence ledger ───────────────────────────
        # Order is constrained by FKs: evidence (no outcome FK) → outcome
        # → claims (FK outcome_id) → claim_evidence (FKs to both).
        for ev in persisted_evidence:
            self.repo.create_evidence(ev)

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

        cr_by_id = {cr.criterion_id: cr for cr in criterion_results}
        for criterion in contract.acceptance_criteria:
            cr = cr_by_id[criterion.id]
            claim = Claim(
                id=f"cl-{criterion.id}-{outcome_id[:8]}",
                contract_id=contract_id,
                outcome_id=outcome_id,
                statement=criterion.statement,
                status=ClaimStatus.verified
                if cr.status == CriterionStatus.verified
                else ClaimStatus.asserted,
                confidence_low=low,
                confidence_high=high,
                source_uri=criterion.evidence_type_required.value
                if criterion.evidence_type_required
                else None,
            )
            self.repo.create_claim(claim)
            for ref in cr.evidence:
                self.repo.link_claim_evidence(claim.id, ref.evidence_id)

        return receipt

    def _run_and_map(
        self,
        contract: Contract,
        repo_root: Path | str,
        diff_ref: str,
        quick: bool = False,
    ) -> tuple[list[Evidence], list[CriterionResult], list[InvariantResult], ScopeCheck]:
        """Run verifiers and map evidence to criterion/invariant results.

        Read-only: persists nothing to the ledger. Shared by ``verify`` (which
        persists afterwards) and ``CheckService.check`` (which never persists).
        """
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
        return evidence, criterion_results, invariant_results, scope_check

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
