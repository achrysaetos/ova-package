"""Tests for ova.cli.render — receipt / contract / check / ledger renderers.

The renderers are pure functions that write to a rich Console. We capture
output into a StringIO-backed Console (no color, no terminal) and assert on
the plain-text content.
"""

from __future__ import annotations

from io import StringIO

import pytest
from rich.console import Console

from ova.cli.render import (
    render_check_result,
    render_contract,
    render_ledger_view,
    render_receipt,
)
from ova.models import (
    AcceptanceCriterion,
    CheckResult,
    Contract,
    ContractStatus,
    CriterionResult,
    CriterionStatus,
    Criticality,
    InvariantRef,
    Question,
    Receipt,
    Verdict,
    VerifiedOutcome,
)


def _capture(fn, *args, **kwargs) -> str:
    """Call a render fn with a capturing Console and return the plain text."""
    buf = StringIO()
    console = Console(file=buf, width=120, force_terminal=False, color_system=None)
    kwargs["console"] = console
    fn(*args, **kwargs)
    return buf.getvalue()


# ── render_receipt ─────────────────────────────────────────────────────────


def test_render_receipt_contains_verdict_criteria_and_gap() -> None:
    receipt = Receipt(
        outcome_id="vo-1",
        contract_id="oc-1",
        diff_ref="HEAD",
        verdict=Verdict.ship,
        confidence_low=0.62,
        confidence_high=0.78,
        criteria_results=[
            CriterionResult(
                criterion_id="ac-1",
                statement="Throttle key derives from email hash",
                status=CriterionStatus.verified,
                criticality=Criticality.critical,
            ),
            CriterionResult(
                criterion_id="ac-2",
                statement="IPv6 handled correctly",
                status=CriterionStatus.unverified,
                criticality=Criticality.critical,
            ),
        ],
        biggest_gap="no test asserts the IPv6 branch (criterion #2)",
        next_prompt="Should CGNAT prefixes count as one client?",
    )
    out = _capture(render_receipt, receipt)
    assert "ship" in out.lower()
    assert "ac-1" in out
    assert "ac-2" in out
    assert "ipv6" in out.lower()
    assert "no test asserts the ipv6 branch" in out.lower()


def test_render_receipt_block_verdict_present() -> None:
    receipt = Receipt(
        outcome_id="vo-2",
        contract_id="oc-2",
        diff_ref="HEAD",
        verdict=Verdict.block,
        biggest_gap="criterion ac-9 FAILED: thing broke",
    )
    out = _capture(render_receipt, receipt)
    assert "block" in out.lower()
    assert "thing broke" in out.lower()


def test_render_receipt_empty_criteria_does_not_crash() -> None:
    receipt = Receipt(
        outcome_id="vo-3",
        contract_id="oc-3",
        diff_ref="HEAD",
        verdict=Verdict.needs_info,
        biggest_gap="contract not found",
    )
    out = _capture(render_receipt, receipt)
    assert "needs_info" in out.lower() or "needs info" in out.lower()
    assert "contract not found" in out.lower()


# ── render_contract ────────────────────────────────────────────────────────


def test_render_contract_contains_goal_criteria_invariants(sample_contract: Contract) -> None:
    out = _capture(render_contract, sample_contract)
    assert "goal" in out.lower()
    assert "criteria" in out.lower()
    assert "invariant" in out.lower()
    assert sample_contract.id in out
    assert sample_contract.goal in out


def test_render_contract_template_skeleton_shows_fill_in_markers() -> None:
    skeleton = Contract(
        id="oc-tmpl",
        intent_raw="vague intent",
        goal="",
        acceptance_criteria=[],
        non_goals=[],
        invariants=[],
        affected_surfaces=["src", "README.md"],
        status=ContractStatus.draft,
    )
    out = _capture(render_contract, skeleton)
    assert "goal" in out.lower()
    assert "criteria" in out.lower()
    assert "invariant" in out.lower()
    # affected surfaces seeded from repo
    assert "src" in out
    assert "oc-tmpl" in out


# ── render_check_result ────────────────────────────────────────────────────


def test_render_check_result_contains_questions_and_gap() -> None:
    result = CheckResult(
        biggest_gap="no evidence for criterion ac-1: throttle test",
        next_prompt="What test proves the throttle key is email-hash?",
        questions=[
            Question(
                rank=1,
                target="ac-1",
                decision_flipped="flips criterion ac-1 from UNVERIFIED to VERIFIED",
                prompt="What test proves the throttle key is email-hash?",
            ),
            Question(
                rank=2,
                target="ac-2",
                decision_flipped="flips criterion ac-2 from PARTIAL to VERIFIED",
                prompt="Which branch covers IPv6 CGNAT?",
            ),
        ],
        scope_drift=["billing/invoice.ts"],
    )
    out = _capture(render_check_result, result)
    assert "question" in out.lower()
    assert "no evidence for criterion ac-1" in out.lower()
    assert "throttle test" in out.lower()
    assert "billing/invoice.ts" in out.lower()


def test_render_check_result_no_questions_does_not_crash() -> None:
    result = CheckResult(
        biggest_gap="contract not found",
        next_prompt=None,
        questions=[],
        scope_drift=[],
    )
    out = _capture(render_check_result, result)
    assert "contract not found" in out.lower()
    assert "question" in out.lower()


# ── render_ledger_view ─────────────────────────────────────────────────────


def test_render_ledger_view_contract_with_outcomes() -> None:
    contract = Contract(
        id="oc-ledger-1",
        intent_raw="fix throttle",
        goal="Per-email throttle",
        acceptance_criteria=[
            AcceptanceCriterion(id="ac-1", ordinal=1, statement="key is email hash"),
        ],
        invariants=[InvariantRef(id="I-1", statement="/admin needs auth", source_uri="src/admin")],
        affected_surfaces=["src/auth/throttle.ts"],
        status=ContractStatus.approved,
        human_approved=True,
    )
    outcomes = [
        VerifiedOutcome(
            id="vo-1",
            contract_id="oc-ledger-1",
            diff_ref="HEAD",
            verdict=Verdict.ship_with_assumptions,
            confidence_low=0.6,
            confidence_high=0.8,
        ),
    ]
    out = _capture(render_ledger_view, {"contract": contract, "outcomes": outcomes})
    assert "oc-ledger-1" in out
    assert "per-email throttle" in out.lower()
    assert "outcome" in out.lower()
    assert "vo-1" in out


def test_render_ledger_view_contract_no_outcomes() -> None:
    contract = Contract(
        id="oc-ledger-2",
        intent_raw="fix throttle",
        goal="Per-email throttle",
        acceptance_criteria=[],
        invariants=[],
        affected_surfaces=["src/auth/throttle.ts"],
        status=ContractStatus.draft,
    )
    out = _capture(render_ledger_view, {"contract": contract, "outcomes": []})
    assert "oc-ledger-2" in out
    assert "no outcome" in out.lower()


def test_render_ledger_view_lists_contracts() -> None:
    contracts = [
        Contract(
            id="oc-a",
            intent_raw="a",
            goal="Goal A",
            acceptance_criteria=[],
            invariants=[],
            affected_surfaces=["src"],
            status=ContractStatus.draft,
            created_at="2024-01-01T00:00:00Z",
        ),
        Contract(
            id="oc-b",
            intent_raw="b",
            goal="Goal B",
            acceptance_criteria=[],
            invariants=[],
            affected_surfaces=["src"],
            status=ContractStatus.approved,
            created_at="2024-01-02T00:00:00Z",
        ),
    ]
    out = _capture(render_ledger_view, {"contracts": contracts})
    assert "oc-a" in out
    assert "oc-b" in out


def test_render_ledger_view_empty_contract_list() -> None:
    out = _capture(render_ledger_view, {"contracts": []})
    assert "contract" in out.lower()
