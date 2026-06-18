"""Tests for ova.mcp.server — the FastMCP server exposing OVA as MCP tools.

The tool functions are called directly (as Python methods) rather than
through the MCP transport. FastMCP tools are just decorated callables, so
exercising the underlying logic directly is the right unit-test boundary.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from ova.ledger.repository import LedgerRepository
from ova.models import (
    AcceptanceCriterion,
    Contract,
    ContractStatus,
    Criticality,
    EvidenceKind,
    InvariantRef,
    Verdict,
)
from ova.mcp.server import OVAMcpServer, create_server


# ── helpers ───────────────────────────────────────────────────────────────────


def _init_ova(repo_root: Path, mode: str = "template") -> None:
    """Create a minimal .ova/ dir with config + policy so OVAMcpServer can boot."""
    ova_dir = repo_root / ".ova"
    ova_dir.mkdir(parents=True, exist_ok=True)
    (ova_dir / "config.toml").write_text(
        f'[llm]\nmode = "{mode}"\nprovider = "anthropic"\n'
    )
    (ova_dir / "policy.toml").write_text(
        '[policy]\nexfiltration_mode = "redacted"\n'
    )


def _valid_llm_json() -> str:
    """A well-formed LLM response that maps onto the Contract schema."""
    return json.dumps(
        {
            "goal": "Replace IP-based login throttle with per-email throttle.",
            "acceptance_criteria": [
                {
                    "id": "ac-1",
                    "ordinal": 1,
                    "statement": "Throttle key derives from email hash, not client IP",
                    "evidence_type_required": "test",
                    "criticality": "critical",
                },
                {
                    "id": "ac-2",
                    "ordinal": 2,
                    "statement": "IPv6 addresses throttle correctly",
                    "evidence_type_required": "test",
                    "criticality": "critical",
                },
            ],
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


def _create_approved_contract(repo: LedgerRepository, contract_id: str = "oc-test-001") -> str:
    """Insert + approve a contract with two critical criteria. Returns its id."""
    contract = Contract(
        id=contract_id,
        intent_raw="make login throttle per-email",
        goal="Replace IP-based throttle with per-email throttle",
        acceptance_criteria=[
            AcceptanceCriterion(
                id=f"{contract_id}-1",
                ordinal=1,
                statement="Throttle key derives from email hash",
                evidence_type_required=EvidenceKind.test,
                criticality=Criticality.critical,
            ),
            AcceptanceCriterion(
                id=f"{contract_id}-2",
                ordinal=2,
                statement="IPv6 addresses throttle correctly",
                evidence_type_required=EvidenceKind.test,
                criticality=Criticality.critical,
            ),
        ],
        non_goals=["Do not touch billing throttle"],
        invariants=[
            InvariantRef(id="I-1", statement="/admin requires auth", source_uri="src/admin"),
        ],
        affected_surfaces=["src/auth/throttle.ts", "src/auth/login.ts"],
        status=ContractStatus.draft,
    )
    repo.create_contract(contract)
    repo.update_contract_status(contract.id, ContractStatus.approved, approved_by="test")
    return contract.id


# ── server construction / wiring ──────────────────────────────────────────────


class TestServerConstruction:
    def test_exposes_mcp_and_repo_properties(self, tmp_git_repo: Path) -> None:
        _init_ova(tmp_git_repo)
        server = OVAMcpServer(repo_root=tmp_git_repo)
        assert server.mcp is not None
        assert isinstance(server.repo, LedgerRepository)

    def test_registers_four_tools(self, tmp_git_repo: Path) -> None:
        _init_ova(tmp_git_repo)
        server = OVAMcpServer(repo_root=tmp_git_repo)
        tools = asyncio.run(server.mcp.list_tools())
        names = {t.name for t in tools}
        assert names == {"build_contract", "check", "verify", "recall"}

    def test_tool_descriptions_are_set(self, tmp_git_repo: Path) -> None:
        _init_ova(tmp_git_repo)
        server = OVAMcpServer(repo_root=tmp_git_repo)
        tools = {t.name: t for t in asyncio.run(server.mcp.list_tools())}
        assert tools["build_contract"].description
        assert tools["verify"].description

    def test_create_server_factory_returns_instance(self, tmp_git_repo: Path) -> None:
        _init_ova(tmp_git_repo)
        server = create_server(repo_root=str(tmp_git_repo))
        assert isinstance(server, OVAMcpServer)
        assert server.repo is not None

    def test_accepts_str_or_path_repo_root(self, tmp_git_repo: Path) -> None:
        _init_ova(tmp_git_repo)
        server = OVAMcpServer(repo_root=str(tmp_git_repo))
        assert server.repo is not None


# ── build_contract ────────────────────────────────────────────────────────────


class TestBuildContract:
    def test_template_returns_dict_with_required_keys(self, tmp_git_repo: Path) -> None:
        _init_ova(tmp_git_repo, mode="template")
        server = OVAMcpServer(repo_root=tmp_git_repo)
        result = server._build_contract("fix the login throttle")
        assert isinstance(result, dict)
        assert "id" in result
        assert "goal" in result
        assert "acceptance_criteria" in result
        assert "status" in result

    def test_template_returns_skeleton_with_empty_goal(self, tmp_git_repo: Path) -> None:
        _init_ova(tmp_git_repo, mode="template")
        server = OVAMcpServer(repo_root=tmp_git_repo)
        result = server._build_contract("fix the login throttle")
        assert result["goal"] == ""
        assert result["acceptance_criteria"] == []
        assert result["invariants"] == []
        assert result["status"] == "draft"
        assert result["human_approved"] is False

    def test_template_contract_id_has_oc_prefix(self, tmp_git_repo: Path) -> None:
        _init_ova(tmp_git_repo, mode="template")
        server = OVAMcpServer(repo_root=tmp_git_repo)
        result = server._build_contract("fix the login throttle")
        assert result["id"].startswith("oc-")

    def test_persists_contract_to_ledger(self, tmp_git_repo: Path) -> None:
        _init_ova(tmp_git_repo, mode="template")
        server = OVAMcpServer(repo_root=tmp_git_repo)
        result = server._build_contract("fix the login throttle")
        contract = server.repo.get_contract(result["id"])
        assert contract is not None
        assert contract.intent_raw == "fix the login throttle"
        assert contract.status == ContractStatus.draft

    def test_two_contracts_get_distinct_ids(self, tmp_git_repo: Path) -> None:
        _init_ova(tmp_git_repo, mode="template")
        server = OVAMcpServer(repo_root=tmp_git_repo)
        r1 = server._build_contract("intent a")
        r2 = server._build_contract("intent b")
        assert r1["id"] != r2["id"]

    def test_llm_mode_parses_gateway_response(self, tmp_git_repo: Path, monkeypatch) -> None:
        _init_ova(tmp_git_repo, mode="llm")
        server = OVAMcpServer(repo_root=tmp_git_repo)
        # Stub the provider seam — the gateway's documented test hook.
        monkeypatch.setattr(
            server.gateway, "_call_provider", lambda system, payload: _valid_llm_json()
        )
        result = server._build_contract("fix the login throttle")
        assert result["goal"] == "Replace IP-based login throttle with per-email throttle."
        assert len(result["acceptance_criteria"]) == 2
        assert result["acceptance_criteria"][0]["statement"].startswith("Throttle key")
        assert result["status"] == "draft"
        # persisted
        assert server.repo.get_contract(result["id"]) is not None

    def test_accepts_optional_repo_context(self, tmp_git_repo: Path) -> None:
        _init_ova(tmp_git_repo, mode="template")
        server = OVAMcpServer(repo_root=tmp_git_repo)
        result = server._build_contract("fix throttle", repo_context={"language": "typescript"})
        assert "id" in result


# ── verify ────────────────────────────────────────────────────────────────────


class TestVerify:
    def test_returns_dict_with_receipt_keys(self, tmp_git_repo: Path) -> None:
        _init_ova(tmp_git_repo, mode="template")
        server = OVAMcpServer(repo_root=tmp_git_repo)
        cid = _create_approved_contract(server.repo)
        with patch.object(server.verify_service.runner, "run_all", return_value=[]):
            result = server._verify(cid, diff_ref="HEAD")
        assert isinstance(result, dict)
        assert "verdict" in result
        assert "criteria_results" in result
        assert "confidence_low" in result
        assert "confidence_high" in result
        assert "biggest_gap" in result
        assert "outcome_id" in result

    def test_verdict_is_valid_enum_value(self, tmp_git_repo: Path) -> None:
        _init_ova(tmp_git_repo, mode="template")
        server = OVAMcpServer(repo_root=tmp_git_repo)
        cid = _create_approved_contract(server.repo)
        with patch.object(server.verify_service.runner, "run_all", return_value=[]):
            result = server._verify(cid, diff_ref="HEAD")
        assert result["verdict"] in {v.value for v in Verdict}

    def test_approved_contract_no_evidence_is_block(self, tmp_git_repo: Path) -> None:
        _init_ova(tmp_git_repo, mode="template")
        server = OVAMcpServer(repo_root=tmp_git_repo)
        cid = _create_approved_contract(server.repo)
        with patch.object(server.verify_service.runner, "run_all", return_value=[]):
            result = server._verify(cid, diff_ref="HEAD")
        assert result["verdict"] == "block"

    def test_persists_outcome_to_ledger(self, tmp_git_repo: Path) -> None:
        _init_ova(tmp_git_repo, mode="template")
        server = OVAMcpServer(repo_root=tmp_git_repo)
        cid = _create_approved_contract(server.repo)
        with patch.object(server.verify_service.runner, "run_all", return_value=[]):
            result = server._verify(cid, diff_ref="HEAD")
        outcomes = server.repo.list_outcomes(cid)
        assert len(outcomes) >= 1
        assert outcomes[-1].id == result["outcome_id"]

    def test_quick_flag_forwarded_to_runner(self, tmp_git_repo: Path) -> None:
        _init_ova(tmp_git_repo, mode="template")
        server = OVAMcpServer(repo_root=tmp_git_repo)
        cid = _create_approved_contract(server.repo)
        with patch.object(
            server.verify_service.runner, "run_all", return_value=[]
        ) as mock_run:
            server._verify(cid, diff_ref="HEAD", quick=True)
            assert mock_run.call_args.kwargs.get("quick") is True

    def test_unknown_contract_returns_needs_info(self, tmp_git_repo: Path) -> None:
        _init_ova(tmp_git_repo, mode="template")
        server = OVAMcpServer(repo_root=tmp_git_repo)
        result = server._verify("oc-does-not-exist", diff_ref="HEAD")
        assert result["verdict"] == "needs_info"


# ── check ─────────────────────────────────────────────────────────────────────


class TestCheck:
    def test_returns_dict_with_check_result_keys(self, tmp_git_repo: Path) -> None:
        _init_ova(tmp_git_repo, mode="template")
        server = OVAMcpServer(repo_root=tmp_git_repo)
        cid = _create_approved_contract(server.repo)
        with patch.object(
            server.check_service.verify_service.runner, "run_all", return_value=[]
        ):
            result = server._check(cid, diff_ref="HEAD")
        assert isinstance(result, dict)
        assert "biggest_gap" in result
        assert "questions" in result
        assert "scope_drift" in result
        assert "next_prompt" in result

    def test_questions_max_three(self, tmp_git_repo: Path) -> None:
        _init_ova(tmp_git_repo, mode="template")
        server = OVAMcpServer(repo_root=tmp_git_repo)
        cid = _create_approved_contract(server.repo)
        with patch.object(
            server.check_service.verify_service.runner, "run_all", return_value=[]
        ):
            result = server._check(cid, diff_ref="HEAD")
        assert len(result["questions"]) <= 3

    def test_questions_are_ranked_from_one(self, tmp_git_repo: Path) -> None:
        _init_ova(tmp_git_repo, mode="template")
        server = OVAMcpServer(repo_root=tmp_git_repo)
        cid = _create_approved_contract(server.repo)
        with patch.object(
            server.check_service.verify_service.runner, "run_all", return_value=[]
        ):
            result = server._check(cid, diff_ref="HEAD")
        ranks = [q["rank"] for q in result["questions"]]
        assert ranks == list(range(1, len(ranks) + 1))

    def test_next_prompt_is_first_question_prompt(self, tmp_git_repo: Path) -> None:
        _init_ova(tmp_git_repo, mode="template")
        server = OVAMcpServer(repo_root=tmp_git_repo)
        cid = _create_approved_contract(server.repo)
        with patch.object(
            server.check_service.verify_service.runner, "run_all", return_value=[]
        ):
            result = server._check(cid, diff_ref="HEAD")
        if result["questions"]:
            assert result["next_prompt"] == result["questions"][0]["prompt"]
        else:
            assert result["next_prompt"] is None

    def test_scope_drift_is_list(self, tmp_git_repo: Path) -> None:
        _init_ova(tmp_git_repo, mode="template")
        server = OVAMcpServer(repo_root=tmp_git_repo)
        cid = _create_approved_contract(server.repo)
        with patch.object(
            server.check_service.verify_service.runner, "run_all", return_value=[]
        ):
            result = server._check(cid, diff_ref="HEAD")
        assert isinstance(result["scope_drift"], list)

    def test_unknown_contract_reports_gap(self, tmp_git_repo: Path) -> None:
        _init_ova(tmp_git_repo, mode="template")
        server = OVAMcpServer(repo_root=tmp_git_repo)
        result = server._check("oc-does-not-exist", diff_ref="HEAD")
        assert "not found" in result["biggest_gap"]
        assert result["questions"] == []


# ── recall ────────────────────────────────────────────────────────────────────


class TestRecall:
    def test_returns_list_when_no_memory(self, tmp_git_repo: Path) -> None:
        _init_ova(tmp_git_repo, mode="template")
        server = OVAMcpServer(repo_root=tmp_git_repo)
        result = server._recall("throttle")
        assert isinstance(result, list)
        assert result == []

    def test_returns_facts_with_required_keys(self, tmp_git_repo: Path) -> None:
        _init_ova(tmp_git_repo, mode="template")
        server = OVAMcpServer(repo_root=tmp_git_repo)
        server.repo.conn.execute(
            "INSERT INTO memory_facts (id, statement, source_uri, content_hash, fact_type) "
            "VALUES (?, ?, ?, ?, ?)",
            (
                "mf-1",
                "throttle key derives from email hash",
                "src/auth/throttle.ts:12",
                "h1",
                "code",
            ),
        )
        server.repo.conn.commit()
        result = server._recall("throttle")
        assert len(result) == 1
        fact = result[0]
        assert fact["statement"] == "throttle key derives from email hash"
        assert fact["source_uri"] == "src/auth/throttle.ts:12"
        assert fact["fact_type"] == "code"

    def test_filters_by_query(self, tmp_git_repo: Path) -> None:
        _init_ova(tmp_git_repo, mode="template")
        server = OVAMcpServer(repo_root=tmp_git_repo)
        server.repo.conn.execute(
            "INSERT INTO memory_facts (id, statement, source_uri, content_hash, fact_type) "
            "VALUES (?, ?, ?, ?, ?)",
            ("mf-1", "throttle uses email hash", "src/a.ts", "h1", "code"),
        )
        server.repo.conn.execute(
            "INSERT INTO memory_facts (id, statement, source_uri, content_hash, fact_type) "
            "VALUES (?, ?, ?, ?, ?)",
            ("mf-2", "billing page renders totals", "src/b.ts", "h2", "semantic"),
        )
        server.repo.conn.commit()
        result = server._recall("billing")
        assert len(result) == 1
        assert result[0]["statement"] == "billing page renders totals"

    def test_respects_limit(self, tmp_git_repo: Path) -> None:
        _init_ova(tmp_git_repo, mode="template")
        server = OVAMcpServer(repo_root=tmp_git_repo)
        for i in range(5):
            server.repo.conn.execute(
                "INSERT INTO memory_facts (id, statement, source_uri, content_hash, fact_type) "
                "VALUES (?, ?, ?, ?, ?)",
                (f"mf-{i}", f"throttle fact {i}", f"src/{i}.ts", f"h{i}", "code"),
            )
        server.repo.conn.commit()
        result = server._recall("throttle", limit=2)
        assert len(result) == 2
