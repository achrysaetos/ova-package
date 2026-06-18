"""Rich terminal renderers for OVA CLI output.

These functions turn Pydantic models (Receipt, Contract, CheckResult, ledger
views) into formatted terminal output matching the style of PRD §11 example
outputs. Every function accepts an optional ``Console`` so tests can capture
output into a StringIO.

Verdict color coding (PRD §11):
    SHIP                    -> green
    SHIP_WITH_ASSUMPTIONS   -> yellow
    BLOCK                   -> red
    NEEDS_INFO              -> blue
"""

from __future__ import annotations

from rich.console import Console
from rich.table import Table

from ova.models import (
    CheckResult,
    Contract,
    CriterionStatus,
    InvariantStatus,
    Receipt,
    Verdict,
)

_VERDICT_COLOR: dict[Verdict, str] = {
    Verdict.ship: "green",
    Verdict.ship_with_assumptions: "yellow",
    Verdict.block: "red",
    Verdict.needs_info: "blue",
}

_CRITERION_COLOR: dict[CriterionStatus, str] = {
    CriterionStatus.verified: "green",
    CriterionStatus.partial: "yellow",
    CriterionStatus.unverified: "red",
    CriterionStatus.failed: "bold red",
    CriterionStatus.assumed: "magenta",
}

_INVARIANT_COLOR: dict[InvariantStatus, str] = {
    InvariantStatus.held: "green",
    InvariantStatus.violated: "bold red",
    InvariantStatus.unchecked: "yellow",
}


def _console(console: Console | None) -> Console:
    return console if console is not None else Console()


def _ev_list(evidence: list) -> str:
    if not evidence:
        return "none"
    return ", ".join(getattr(e, "source_uri", "") for e in evidence)


# ── Receipt ────────────────────────────────────────────────────────────────


def render_receipt(receipt: Receipt, console: Console | None = None) -> None:
    """Render a Receipt as formatted terminal output (PRD §11 style)."""
    c = _console(console)
    color = _VERDICT_COLOR.get(receipt.verdict, "white")
    verdict_label = receipt.verdict.value.upper().replace("_", " ")

    c.print()
    c.print(
        f"Outcome [bold]{receipt.outcome_id}[/bold] "
        f"for contract [bold]{receipt.contract_id}[/bold]  (diff: {receipt.diff_ref})"
    )
    c.print(
        f"Verdict: [{color}]{verdict_label}[/{color}]   "
        f"confidence: {receipt.confidence_low:.2f}–{receipt.confidence_high:.2f}"
    )

    # Acceptance criteria
    c.print()
    c.print("[bold]Acceptance criteria[/bold]")
    if receipt.criteria_results:
        for cr in receipt.criteria_results:
            ccolor = _CRITERION_COLOR.get(cr.status, "white")
            status_label = cr.status.value.upper()
            c.print(
                f"  [{ccolor}][{status_label}][/{ccolor}]  "
                f"{cr.criterion_id}: {cr.statement}  "
                f"ev: {_ev_list(cr.evidence)}"
            )
    else:
        c.print("  (no criteria)")

    # Invariants
    c.print()
    c.print("[bold]Invariants[/bold]")
    if receipt.invariant_results:
        for ir in receipt.invariant_results:
            icolor = _INVARIANT_COLOR.get(ir.status, "white")
            status_label = ir.status.value.upper()
            c.print(
                f"  [{icolor}][{status_label}][/{icolor}]  "
                f"{ir.invariant_id}: {ir.statement}  "
                f"ev: {_ev_list(ir.evidence)}"
            )
    else:
        c.print("  (no invariants)")

    # Scope
    c.print()
    affected = receipt.scope_check.affected
    drifted = receipt.scope_check.drifted
    c.print(
        f"[bold]Scope[/bold]  affected: {', '.join(affected) or 'none'}   "
        f"drifted: {', '.join(drifted) or 'none'}"
    )

    # Assumptions needed
    if receipt.assumptions_needed:
        c.print()
        c.print("[bold]Assumptions needed to SHIP[/bold]")
        for a in receipt.assumptions_needed:
            c.print(f"  [ ] {a.statement}")

    # Biggest gap + next prompt
    c.print()
    c.print(f"[bold]Biggest gap:[/bold] {receipt.biggest_gap}")
    if receipt.next_prompt:
        c.print(f"[bold]Next prompt:[/bold] {receipt.next_prompt}")
    c.print()


# ── Contract ───────────────────────────────────────────────────────────────


def render_contract(contract: Contract, console: Console | None = None) -> None:
    """Render a Contract draft for review (PRD §11 `ova contract` style)."""
    c = _console(console)
    c.print()
    c.print(f"Draft outcome contract [bold]{contract.id}[/bold] — review before coding:")
    c.print()

    goal_text = contract.goal.strip() if contract.goal else "(empty — fill in manually)"
    c.print(f"[bold]Goal:[/bold] {goal_text}")

    c.print()
    c.print("[bold]Acceptance criteria[/bold]")
    if contract.acceptance_criteria:
        for ac in contract.acceptance_criteria:
            ev = ac.evidence_type_required.value if ac.evidence_type_required else "any"
            c.print(f"  {ac.ordinal}. {ac.statement}  [evidence: {ev}] [{ac.criticality.value}]")
    else:
        c.print("  (none — fill in manually)")

    c.print()
    c.print("[bold]Non-goals[/bold]")
    for ng in contract.non_goals or ["(none)"]:
        c.print(f"  - {ng}")

    c.print()
    c.print("[bold]Invariants (must still hold)[/bold]")
    if contract.invariants:
        for inv in contract.invariants:
            c.print(f"  {inv.id}: {inv.statement}")
    else:
        c.print("  (none — fill in manually)")

    c.print()
    c.print("[bold]Affected surfaces[/bold]")
    c.print(f"  {', '.join(contract.affected_surfaces) or '(none)'}")

    if contract.likely_regressions:
        c.print()
        c.print("[bold]Likely regressions (from memory)[/bold]")
        for r in contract.likely_regressions:
            c.print(f"  {r.id}: {r.description}  ({r.source_uri})")

    if contract.required_evidence:
        c.print()
        c.print("[bold]Required evidence[/bold]")
        c.print(f"  {' · '.join(e.value for e in contract.required_evidence)}")

    c.print()
    c.print(
        f"Status: {contract.status.value}   Approved: {'yes' if contract.human_approved else 'no'}"
    )
    c.print(f"Approve / edit / discard?  ova approve {contract.id}")


# ── CheckResult ────────────────────────────────────────────────────────────


def render_check_result(result: CheckResult, console: Console | None = None) -> None:
    """Render a CheckResult: biggest gap, ranked questions, scope drift."""
    c = _console(console)
    c.print()
    c.print(f"[bold]Biggest gap:[/bold] {result.biggest_gap}")
    if result.next_prompt:
        c.print(f"[bold]Next prompt:[/bold] {result.next_prompt}")

    c.print()
    c.print("[bold]Questions[/bold]" if result.questions else "[bold]Questions[/bold] (none)")
    for q in result.questions:
        c.print(f"  {q.rank}. {q.prompt}")
        c.print(f"     -> {q.decision_flipped}")

    c.print()
    if result.scope_drift:
        c.print("[bold]Scope drift[/bold]")
        for f in result.scope_drift:
            c.print(f"  {f}")
    else:
        c.print("[bold]Scope drift[/bold] (none)")
    c.print()


# ── Ledger view ────────────────────────────────────────────────────────────


def render_ledger_view(data: dict, console: Console | None = None) -> None:
    """Render ledger show output.

    ``data`` is one of:
        {"contract": Contract|None, "outcomes": list[VerifiedOutcome]}
        {"outcome": VerifiedOutcome|None}
        {"contracts": list[Contract]}
    """
    c = _console(console)

    if "contract" in data:
        _render_contract_view(c, data.get("contract"), data.get("outcomes", []))
        return

    if "outcome" in data:
        _render_outcome_view(c, data.get("outcome"))
        return

    if "contracts" in data:
        _render_contract_list(c, data["contracts"])
        return


def _render_contract_view(
    c: Console, contract: Contract | None, outcomes: list
) -> None:
    if contract is None:
        c.print("[red]Error:[/red] contract not found")
        return
    c.print()
    c.print(f"Contract [bold]{contract.id}[/bold]")
    c.print(
        f"Status: {contract.status.value}   "
        f"Approved: {'yes' if contract.human_approved else 'no'}"
    )
    c.print(f"Intent: {contract.intent_raw}")
    c.print(f"Goal: {contract.goal or '(empty)'}")

    c.print()
    c.print(f"[bold]Acceptance criteria[/bold] ({len(contract.acceptance_criteria)})")
    if contract.acceptance_criteria:
        for ac in contract.acceptance_criteria:
            c.print(f"  {ac.ordinal}. {ac.statement} [{ac.criticality.value}]")
    else:
        c.print("  (none)")

    c.print()
    c.print(f"[bold]Invariants[/bold] ({len(contract.invariants)})")
    if contract.invariants:
        for inv in contract.invariants:
            c.print(f"  {inv.id}: {inv.statement}")
    else:
        c.print("  (none)")

    c.print()
    c.print(f"[bold]Outcomes[/bold] ({len(outcomes)})")
    if outcomes:
        for o in outcomes:
            verdict_label = o.verdict.value.upper().replace("_", " ")
            c.print(
                f"  {o.id}  {verdict_label}  "
                f"conf {o.confidence_low:.2f}-{o.confidence_high:.2f}  diff {o.diff_ref}"
            )
    else:
        c.print("  (no outcomes yet)")


def _render_outcome_view(c: Console, outcome) -> None:
    if outcome is None:
        c.print("[red]Error:[/red] outcome not found")
        return
    c.print()
    c.print(f"Outcome [bold]{outcome.id}[/bold]")
    c.print(f"Contract: {outcome.contract_id}")
    verdict_label = outcome.verdict.value.upper().replace("_", " ")
    c.print(f"Verdict: {verdict_label}")
    c.print(f"Confidence: {outcome.confidence_low:.2f}-{outcome.confidence_high:.2f}")
    c.print(f"Diff: {outcome.diff_ref}")
    if outcome.created_at:
        c.print(f"Created: {outcome.created_at}")


def _render_contract_list(c: Console, contracts: list[Contract]) -> None:
    c.print()
    c.print(f"[bold]Recent contracts[/bold] ({len(contracts)})")
    if not contracts:
        c.print("(no contracts yet)")
        return
    table = Table(show_header=True, header_style="bold")
    table.add_column("ID")
    table.add_column("Status")
    table.add_column("Goal", no_wrap=False)
    table.add_column("Created")
    for contract in contracts:
        table.add_row(
            contract.id,
            contract.status.value,
            contract.goal or "(empty)",
            contract.created_at or "",
        )
    c.print(table)
