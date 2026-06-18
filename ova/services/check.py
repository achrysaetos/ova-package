"""CheckService — prompt-bottleneck detector + scope drift checker.

Finds the smallest missing information that materially changes the solution.
"""

from __future__ import annotations

from pathlib import Path

from ova.ledger.repository import LedgerRepository
from ova.models import (
    CheckResult,
    Contract,
    ContractStatus,
    CriterionStatus,
    Criticality,
    Question,
)
from ova.services.verify import VerifyService
from ova.scoring.verdict import find_biggest_gap


class CheckService:
    """Runs during-work checks: biggest gap, questions, scope drift."""

    def __init__(self, repo: LedgerRepository) -> None:
        self.repo = repo
        self.verify_service = VerifyService(repo)

    def check(
        self,
        contract_id: str,
        repo_root: Path | str = ".",
        diff_ref: str = "HEAD",
    ) -> CheckResult:
        """Return biggest gap, ranked questions, and scope drift.

        Advisory / during-work: read-only. Never persists outcomes, evidence,
        or claims to the ledger — it only runs the verifiers in memory.
        """
        contract = self.repo.get_contract(contract_id)
        if contract is None:
            return CheckResult(
                biggest_gap=f"contract {contract_id} not found",
                next_prompt=None,
                questions=[],
                scope_drift=[],
            )

        # Run verifiers + map to results in memory only (no persistence).
        _evidence, criterion_results, invariant_results, scope_check = (
            self.verify_service._run_and_map(
                contract, repo_root, diff_ref, quick=True
            )
        )

        biggest_gap = find_biggest_gap(criterion_results, invariant_results)
        questions = self._generate_questions(criterion_results, contract)
        scope_drift = scope_check.drifted

        next_prompt = questions[0].prompt if questions else None

        return CheckResult(
            biggest_gap=biggest_gap,
            next_prompt=next_prompt,
            questions=questions,
            scope_drift=scope_drift,
        )

    def _generate_questions(
        self,
        criteria_results: list,
        contract: Contract,
    ) -> list[Question]:
        """Generate at most 3 ranked questions for UNVERIFIED/PARTIAL criteria."""
        questions: list[Question] = []

        # Priority: critical > important > nice_to_have
        priority_order = {
            Criticality.critical: 1,
            Criticality.important: 2,
            Criticality.nice_to_have: 3,
        }

        unresolved = [
            cr
            for cr in criteria_results
            if cr.status in (CriterionStatus.unverified, CriterionStatus.partial)
        ]

        # Sort by criticality priority, then by ordinal
        unresolved.sort(
            key=lambda cr: (
                priority_order.get(cr.criticality, 99),
                cr.criterion_id,
            )
        )

        for cr in unresolved[:3]:
            status_label = cr.status.value.upper()
            questions.append(
                Question(
                    rank=len(questions) + 1,
                    target=cr.criterion_id,
                    decision_flipped=f"flips criterion {cr.criterion_id} from {status_label} to VERIFIED",
                    prompt=(
                        f"Before I verify: what test or check would prove "
                        f'"{cr.statement}"? '
                        f"This would flip criterion {cr.criterion_id} from {status_label} to VERIFIED."
                    ),
                )
            )

        return questions
