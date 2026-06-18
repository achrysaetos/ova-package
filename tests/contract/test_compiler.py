"""Tests for ova.contract.compiler.ContractCompiler — written TDD-first.

Two compiler modes are exercised:
  * template mode (no LLM) — emits a blank skeleton contract
  * LLM mode (mocked gateway) — parses LLM JSON into a structured Contract

The LLM gateway is mocked (MockGateway) so no real API call is ever made.
The ledger is a real SQLite connection (tmp_ledger fixture) — never a hand
fake — so persistence round-trips are exercised faithfully.
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from ova.config import Config, LLMConfig
from ova.contract.compiler import ContractCompiler
from ova.ledger.repository import LedgerRepository
from ova.models import (
    AcceptanceCriterion,
    Contract,
    ContractStatus,
    Criticality,
    EvidenceKind,
    InvariantRef,
    RepoContext,
)


# ── fixtures ──────────────────────────────────────────────────────────────────


@pytest.fixture
def template_config() -> Config:
    return Config(llm=LLMConfig(mode="template"))


@pytest.fixture
def llm_config() -> Config:
    return Config(
        llm=LLMConfig(
            mode="llm",
            provider="anthropic",
            api_key_env="ANTHROPIC_API_KEY",
        )
    )


@pytest.fixture
def repo_ctx() -> RepoContext:
    return RepoContext(
        root="/tmp/repo",
        language="python",
        test_framework="pytest",
        file_tree=[
            "README.md",
            "ova/__init__.py",
            "ova/contract/compiler.py",
            "pyproject.toml",
            "tests/contract/test_compiler.py",
        ],
        git_log=[
            {"sha": "abc123", "message": "initial", "author": "Alice", "date": "2024-01-01"},
            {"sha": "def456", "message": "add compiler", "author": "Bob", "date": "2024-01-02"},
        ],
    )


def _valid_llm_json(*, with_criterion_ids: bool = True) -> str:
    """A well-formed LLM response that maps onto the Contract schema."""
    crits: list[dict[str, Any]] = [
        {
            "ordinal": 1,
            "statement": "Throttle key derives from email hash, not client IP",
            "evidence_type_required": "test",
            "criticality": "critical",
        },
        {
            "ordinal": 2,
            "statement": "IPv6 addresses throttle correctly",
            "evidence_type_required": "test",
            "criticality": "critical",
        },
    ]
    if with_criterion_ids:
        crits[0]["id"] = "ac-x-1"
        crits[1]["id"] = "ac-x-2"
    return json.dumps(
        {
            "goal": "Replace IP-based login throttle with per-email throttle.",
            "acceptance_criteria": crits,
            "non_goals": ["Do not change password-rate policy"],
            "invariants": [
                {
                    "id": "I-1",
                    "statement": "/admin still requires auth",
                    "scope": "src/admin",
                    "source_uri": "src/admin/middleware.ts:12",
                }
            ],
            "affected_surfaces": ["src/auth/throttle.ts", "src/auth/login.ts"],
            "likely_regressions": [
                {"id": "R-1", "description": "billing path coupling", "source_uri": "PR #123"}
            ],
            "required_evidence": ["typecheck", "build", "test"],
        }
    )


class MockGateway:
    """Stand-in for LLMGateway. Returns a canned string; records every call.

    Mirrors the real gateway's call() signature so the compiler cannot tell
    the difference. Never makes a network request.
    """

    def __init__(self, response: str = _valid_llm_json()) -> None:
        self.response = response
        self.calls: list[dict[str, Any]] = []

    def call(self, system_prompt: str, user_payload: dict, dry_run: bool = False) -> str:
        self.calls.append(
            {"system_prompt": system_prompt, "user_payload": user_payload, "dry_run": dry_run}
        )
        return self.response

    def is_available(self) -> bool:
        return True


# ── template mode ─────────────────────────────────────────────────────────────


class TestTemplateMode:
    def test_returns_blank_skeleton_with_empty_goal_and_collections(
        self, template_config: Config, repo_ctx: RepoContext
    ) -> None:
        cc = ContractCompiler(template_config, gateway=None)
        contract = cc.compile("fix the login throttle", repo_ctx)
        assert contract.goal == ""
        assert contract.acceptance_criteria == []
        assert contract.invariants == []
        assert contract.non_goals == []
        assert contract.likely_regressions == []
        assert contract.required_evidence == []
        assert contract.intent_raw == "fix the login throttle"

    def test_populates_affected_surfaces_from_file_tree_top_level(
        self, template_config: Config, repo_ctx: RepoContext
    ) -> None:
        cc = ContractCompiler(template_config, gateway=None)
        contract = cc.compile("fix the login throttle", repo_ctx)
        # top-level entries of the file tree, sorted + de-duplicated
        assert contract.affected_surfaces == ["README.md", "ova", "pyproject.toml", "tests"]

    def test_sets_status_draft_and_human_approved_false(
        self, template_config: Config, repo_ctx: RepoContext
    ) -> None:
        cc = ContractCompiler(template_config, gateway=None)
        contract = cc.compile("fix the login throttle", repo_ctx)
        assert contract.status == ContractStatus.draft
        assert contract.human_approved is False

    def test_generates_unique_contract_id_with_oc_prefix(
        self, template_config: Config, repo_ctx: RepoContext
    ) -> None:
        cc = ContractCompiler(template_config, gateway=None)
        c1 = cc.compile("intent a", repo_ctx)
        c2 = cc.compile("intent b", repo_ctx)
        assert c1.id.startswith("oc-")
        assert c2.id.startswith("oc-")
        assert c1.id != c2.id

    def test_template_mode_takes_precedence_even_when_gateway_provided(
        self, template_config: Config, repo_ctx: RepoContext
    ) -> None:
        gw = MockGateway()
        cc = ContractCompiler(template_config, gateway=gw)
        contract = cc.compile("fix the login throttle", repo_ctx)
        # template skeleton, not LLM output
        assert contract.goal == ""
        assert gw.calls == []  # gateway never called

    def test_no_gateway_falls_back_to_template(self, llm_config: Config, repo_ctx: RepoContext) -> None:
        # mode is "llm" but no gateway supplied → template fallback
        cc = ContractCompiler(llm_config, gateway=None)
        contract = cc.compile("fix the login throttle", repo_ctx)
        assert contract.goal == ""
        assert contract.acceptance_criteria == []


# ── LLM mode ──────────────────────────────────────────────────────────────────


class TestLLMMode:
    def test_parses_llm_json_into_contract(self, llm_config: Config, repo_ctx: RepoContext) -> None:
        gw = MockGateway(_valid_llm_json())
        cc = ContractCompiler(llm_config, gateway=gw)
        contract = cc.compile("fix the login throttle", repo_ctx)
        assert contract.goal == "Replace IP-based login throttle with per-email throttle."
        assert len(contract.acceptance_criteria) == 2
        assert (
            contract.acceptance_criteria[0].statement
            == "Throttle key derives from email hash, not client IP"
        )
        assert contract.acceptance_criteria[0].criticality == Criticality.critical
        assert contract.acceptance_criteria[0].evidence_type_required == EvidenceKind.test
        assert contract.acceptance_criteria[0].ordinal == 1
        assert len(contract.invariants) == 1
        assert contract.invariants[0].id == "I-1"
        assert contract.invariants[0].source_uri == "src/admin/middleware.ts:12"
        assert contract.affected_surfaces == ["src/auth/throttle.ts", "src/auth/login.ts"]
        assert contract.required_evidence == [
            EvidenceKind.typecheck,
            EvidenceKind.build,
            EvidenceKind.test,
        ]
        assert contract.intent_raw == "fix the login throttle"

    def test_sets_status_draft_and_human_approved_false(
        self, llm_config: Config, repo_ctx: RepoContext
    ) -> None:
        gw = MockGateway(_valid_llm_json())
        cc = ContractCompiler(llm_config, gateway=gw)
        contract = cc.compile("fix the login throttle", repo_ctx)
        assert contract.status == ContractStatus.draft
        assert contract.human_approved is False

    def test_generates_contract_id_with_oc_prefix(
        self, llm_config: Config, repo_ctx: RepoContext
    ) -> None:
        gw = MockGateway(_valid_llm_json())
        cc = ContractCompiler(llm_config, gateway=gw)
        contract = cc.compile("fix the login throttle", repo_ctx)
        assert contract.id.startswith("oc-")

    def test_strips_markdown_code_fences(self, llm_config: Config, repo_ctx: RepoContext) -> None:
        fenced = "```json\n" + _valid_llm_json() + "\n```"
        gw = MockGateway(fenced)
        cc = ContractCompiler(llm_config, gateway=gw)
        contract = cc.compile("fix the login throttle", repo_ctx)
        assert contract.goal == "Replace IP-based login throttle with per-email throttle."
        assert len(contract.acceptance_criteria) == 2

    def test_strips_bare_code_fences(self, llm_config: Config, repo_ctx: RepoContext) -> None:
        fenced = "```\n" + _valid_llm_json() + "\n```"
        gw = MockGateway(fenced)
        cc = ContractCompiler(llm_config, gateway=gw)
        contract = cc.compile("fix the login throttle", repo_ctx)
        assert contract.goal == "Replace IP-based login throttle with per-email throttle."

    def test_generates_criterion_ids_when_missing_from_llm(
        self, llm_config: Config, repo_ctx: RepoContext
    ) -> None:
        gw = MockGateway(_valid_llm_json(with_criterion_ids=False))
        cc = ContractCompiler(llm_config, gateway=gw)
        contract = cc.compile("fix the login throttle", repo_ctx)
        crit_ids = [c.id for c in contract.acceptance_criteria]
        assert len(crit_ids) == 2
        assert crit_ids[0] == f"{contract.id}-1"
        assert crit_ids[1] == f"{contract.id}-2"
        assert crit_ids[0] != crit_ids[1]

    def test_raises_value_error_on_unparseable_response(
        self, llm_config: Config, repo_ctx: RepoContext
    ) -> None:
        gw = MockGateway("this is not json at all")
        cc = ContractCompiler(llm_config, gateway=gw)
        with pytest.raises(ValueError, match="template"):
            cc.compile("fix the login throttle", repo_ctx)

    def test_raises_when_llm_contract_fails_validation(
        self, llm_config: Config, repo_ctx: RepoContext
    ) -> None:
        # Parses fine, but has no invariants → fails validation
        bad = json.dumps(
            {
                "goal": "a goal",
                "acceptance_criteria": [
                    {"id": "ac-1", "ordinal": 1, "statement": "do x", "criticality": "critical"}
                ],
                "invariants": [],
                "affected_surfaces": ["src/a.ts"],
            }
        )
        gw = MockGateway(bad)
        cc = ContractCompiler(llm_config, gateway=gw)
        with pytest.raises(ValueError, match="validation"):
            cc.compile("fix the login throttle", repo_ctx)

    def test_includes_repo_context_in_payload(
        self, llm_config: Config, repo_ctx: RepoContext
    ) -> None:
        gw = MockGateway(_valid_llm_json())
        cc = ContractCompiler(llm_config, gateway=gw)
        cc.compile("fix the login throttle", repo_ctx)
        assert len(gw.calls) == 1
        payload = gw.calls[0]["user_payload"]
        assert payload["intent_raw"] == "fix the login throttle"
        rc = payload["repo_context"]
        assert rc["language"] == "python"
        assert rc["test_framework"] == "pytest"
        assert rc["file_tree"] == repo_ctx.file_tree
        assert rc["git_log"] == repo_ctx.git_log  # sha/message/author/date only

    def test_trims_git_log_to_last_50_in_payload(
        self, llm_config: Config, repo_ctx: RepoContext
    ) -> None:
        repo_ctx.git_log = [
            {"sha": f"sha{i}", "message": f"m{i}", "author": "a", "date": "d"} for i in range(80)
        ]
        gw = MockGateway(_valid_llm_json())
        cc = ContractCompiler(llm_config, gateway=gw)
        cc.compile("fix the login throttle", repo_ctx)
        payload = gw.calls[0]["user_payload"]
        assert len(payload["repo_context"]["git_log"]) == 50

    def test_includes_past_contracts_goal_and_criteria_text_only(
        self, llm_config: Config, repo_ctx: RepoContext
    ) -> None:
        past = Contract(
            id="oc-past-1",
            intent_raw="old intent",
            goal="old goal",
            acceptance_criteria=[
                AcceptanceCriterion(id="ac-1", ordinal=1, statement="criterion A"),
                AcceptanceCriterion(id="ac-2", ordinal=2, statement="criterion B"),
            ],
            invariants=[InvariantRef(id="I-1", statement="inv", source_uri="s")],
            affected_surfaces=["src/x"],
        )
        gw = MockGateway(_valid_llm_json())
        cc = ContractCompiler(llm_config, gateway=gw)
        cc.compile("fix the login throttle", repo_ctx, past_contracts=[past])
        payload = gw.calls[0]["user_payload"]
        past_payload = payload["past_contracts"]
        assert len(past_payload) == 1
        assert past_payload[0]["goal"] == "old goal"
        assert past_payload[0]["criteria"] == ["criterion A", "criterion B"]
        # goal + criteria text ONLY — nothing else leaked
        assert set(past_payload[0].keys()) == {"goal", "criteria"}

    def test_does_not_include_file_contents_in_payload(
        self, llm_config: Config, repo_ctx: RepoContext
    ) -> None:
        gw = MockGateway(_valid_llm_json())
        cc = ContractCompiler(llm_config, gateway=gw)
        cc.compile("fix the login throttle", repo_ctx)
        payload = gw.calls[0]["user_payload"]
        # No file-content keys at top level or under repo_context
        assert "file_contents" not in payload
        assert "contents" not in payload
        assert "content" not in payload
        assert "file_contents" not in payload["repo_context"]
        assert "contents" not in payload["repo_context"]
        # file_tree is paths only — every entry is a plain string, never a dict
        for entry in payload["repo_context"]["file_tree"]:
            assert isinstance(entry, str)

    def test_system_prompt_instructs_json_output(
        self, llm_config: Config, repo_ctx: RepoContext
    ) -> None:
        gw = MockGateway(_valid_llm_json())
        cc = ContractCompiler(llm_config, gateway=gw)
        cc.compile("fix the login throttle", repo_ctx)
        system_prompt = gw.calls[0]["system_prompt"]
        assert "JSON" in system_prompt
        assert "goal" in system_prompt
        assert "acceptance_criteria" in system_prompt
        assert "invariants" in system_prompt


# ── validate_contract ─────────────────────────────────────────────────────────


class TestValidateContract:
    def _valid_contract(self) -> Contract:
        return Contract(
            id="oc-v-1",
            intent_raw="intent",
            goal="a real goal",
            acceptance_criteria=[
                AcceptanceCriterion(
                    id="ac-1",
                    ordinal=1,
                    statement="must do X",
                    criticality=Criticality.critical,
                )
            ],
            invariants=[InvariantRef(id="I-1", statement="inv holds", source_uri="src/a.ts")],
            affected_surfaces=["src/a.ts"],
        )

    def test_valid_contract_returns_empty_list(self, template_config: Config) -> None:
        cc = ContractCompiler(template_config)
        assert cc.validate_contract(self._valid_contract()) == []

    def test_empty_goal_returns_error(self, template_config: Config) -> None:
        cc = ContractCompiler(template_config)
        c = self._valid_contract()
        c.goal = ""
        errors = cc.validate_contract(c)
        assert len(errors) == 1
        assert "goal" in errors[0].lower()

    def test_no_criteria_returns_error(self, template_config: Config) -> None:
        cc = ContractCompiler(template_config)
        c = self._valid_contract()
        c.acceptance_criteria = []
        errors = cc.validate_contract(c)
        assert len(errors) == 1
        assert "criterion" in errors[0].lower()

    def test_no_invariants_returns_error(self, template_config: Config) -> None:
        cc = ContractCompiler(template_config)
        c = self._valid_contract()
        c.invariants = []
        errors = cc.validate_contract(c)
        assert len(errors) == 1
        assert "invariant" in errors[0].lower()

    def test_no_affected_surfaces_returns_error(self, template_config: Config) -> None:
        cc = ContractCompiler(template_config)
        c = self._valid_contract()
        c.affected_surfaces = []
        errors = cc.validate_contract(c)
        assert len(errors) == 1
        assert "surface" in errors[0].lower()

    def test_criterion_with_empty_statement_returns_error(
        self, template_config: Config
    ) -> None:
        cc = ContractCompiler(template_config)
        c = self._valid_contract()
        c.acceptance_criteria[0].statement = ""
        errors = cc.validate_contract(c)
        assert any("statement" in e.lower() for e in errors)

    def test_criterion_without_criticality_returns_error(
        self, template_config: Config
    ) -> None:
        cc = ContractCompiler(template_config)
        c = self._valid_contract()
        # criticality is a required field with a default; bypass validation to
        # simulate an unset value, then confirm validate_contract catches it.
        crit = c.acceptance_criteria[0].model_copy(update={"criticality": None})
        c.acceptance_criteria = [crit]
        errors = cc.validate_contract(c)
        assert any("criticality" in e.lower() for e in errors)

    def test_collects_multiple_errors(self, template_config: Config) -> None:
        cc = ContractCompiler(template_config)
        c = self._valid_contract()
        c.goal = ""
        c.invariants = []
        c.affected_surfaces = []
        errors = cc.validate_contract(c)
        assert len(errors) == 3


# ── compile_to_ledger ─────────────────────────────────────────────────────────


class TestCompileToLedger:
    def test_template_contract_persists_with_db_timestamps(
        self, template_config: Config, repo_ctx: RepoContext, tmp_ledger
    ) -> None:
        repo = LedgerRepository(tmp_ledger)
        cc = ContractCompiler(template_config)
        contract = cc.compile_to_ledger("fix the login throttle", repo_ctx, repo)
        assert contract.created_at is not None
        assert contract.updated_at is not None
        got = repo.get_contract(contract.id)
        assert got is not None
        assert got.intent_raw == "fix the login throttle"
        assert got.status == ContractStatus.draft

    def test_llm_contract_persists_with_criteria(
        self, llm_config: Config, repo_ctx: RepoContext, tmp_ledger
    ) -> None:
        repo = LedgerRepository(tmp_ledger)
        gw = MockGateway(_valid_llm_json())
        cc = ContractCompiler(llm_config, gateway=gw)
        contract = cc.compile_to_ledger("fix the login throttle", repo_ctx, repo)
        assert contract.created_at is not None
        got = repo.get_contract(contract.id)
        assert got is not None
        assert len(got.acceptance_criteria) == 2
        assert got.goal == "Replace IP-based login throttle with per-email throttle."
        assert got.invariants[0].id == "I-1"

    def test_compile_to_ledger_uses_past_contracts_in_llm_call(
        self, llm_config: Config, repo_ctx: RepoContext, tmp_ledger
    ) -> None:
        repo = LedgerRepository(tmp_ledger)
        gw = MockGateway(_valid_llm_json())
        cc = ContractCompiler(llm_config, gateway=gw)
        past = Contract(
            id="oc-past-1",
            intent_raw="old",
            goal="past goal",
            acceptance_criteria=[
                AcceptanceCriterion(id="ac-p1", ordinal=1, statement="past criterion"),
            ],
        )
        cc.compile_to_ledger("fix the login throttle", repo_ctx, repo, past_contracts=[past])
        assert gw.calls[0]["user_payload"]["past_contracts"] == [
            {"goal": "past goal", "criteria": ["past criterion"]}
        ]
