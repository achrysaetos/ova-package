"""FastMCP server exposing OVA's core capabilities as MCP tools.

Tools (from PRD Appendix E):
  * build_contract — vague intent → explicit outcome contract (draft)
  * check          — current-diff drift + smallest missing-info prompt
  * verify         — full verification suite → per-criterion evidence + verdict
  * recall         — sourced facts from memory (every fact has a source_uri)

The tool functions are registered as bound methods on ``OVAMcpServer`` so they
can close over the repo / compiler / services without module-level globals.
They remain plain callables, so tests invoke them directly.
"""

from __future__ import annotations

from pathlib import Path

from fastmcp import FastMCP

from ova.config import load_config
from ova.contract.compiler import ContractCompiler
from ova.ledger.repository import LedgerRepository
from ova.ledger.schema import init_db
from ova.llm.gateway import LLMGateway
from ova.models import Contract, RepoContext
from ova.repo.detect import build_repo_context
from ova.services.check import CheckService
from ova.services.verify import VerifyService


class OVAMcpServer:
    """Wraps a FastMCP server configured for a specific repo.

    Constructor wires the full dependency graph:
      config → ledger → repository → gateway → compiler → services → FastMCP.
    """

    def __init__(self, repo_root: Path | str = ".") -> None:
        self.repo_root = Path(repo_root)
        self.config = load_config(self.repo_root)

        # Open (and init if needed) the ledger DB, then wrap in the repository.
        self.conn = init_db(self.config.ledger_path)
        self.repo = LedgerRepository(self.conn)

        # LLM gateway + contract compiler (template mode falls back to skeleton).
        self.gateway = LLMGateway(self.config)
        self.compiler = ContractCompiler(self.config, self.gateway)

        # Orchestration services.
        self.verify_service = VerifyService(self.repo)
        self.check_service = CheckService(self.repo)

        # FastMCP instance + tool registration.
        self.mcp = FastMCP("OVA")
        self.mcp.tool(name="build_contract")(self._build_contract)
        self.mcp.tool(name="check")(self._check)
        self.mcp.tool(name="verify")(self._verify)
        self.mcp.tool(name="recall")(self._recall)

    # ── tools ────────────────────────────────────────────────────────────────

    def _build_contract(
        self,
        intent: str,
        repo_context: dict | None = None,
    ) -> dict:
        """Convert a vague intent into an explicit outcome contract.

        Returns a draft contract for human approval.
        """
        repo_ctx = build_repo_context(self.repo_root)
        if repo_context:
            merged = {**repo_ctx.model_dump(), **repo_context}
            repo_ctx = RepoContext.model_validate(merged)
        past_contracts = self._recent_contracts(limit=5)
        contract = self.compiler.compile_to_ledger(
            intent, repo_ctx, self.repo, past_contracts
        )
        return contract.model_dump()

    def _check(self, contract_id: str, diff_ref: str | None = None) -> dict:
        """Check current diff against contract. Returns scope drift,
        biggest evidence gap, and the smallest missing-info prompt."""
        result = self.check_service.check(
            contract_id, repo_root=self.repo_root, diff_ref=diff_ref or "HEAD"
        )
        return result.model_dump()

    def _verify(
        self,
        contract_id: str,
        diff_ref: str | None = None,
        quick: bool = False,
    ) -> dict:
        """Run full verification suite against the contract + diff.

        Returns per-criterion evidence mapping and verdict.
        """
        receipt = self.verify_service.verify(
            contract_id,
            repo_root=self.repo_root,
            diff_ref=diff_ref or "HEAD",
            quick=quick,
        )
        return receipt.model_dump()

    def _recall(self, query: str, limit: int = 10) -> list[dict]:
        """Retrieve sourced facts from memory. Every fact has a source_uri.

        MVP: queries the local ``memory_facts`` SQLite table. Returns an empty
        list when no memory backend is configured or no facts match.
        """
        try:
            rows = self.repo.conn.execute(
                "SELECT statement, source_uri, fact_type, last_seen "
                "FROM memory_facts "
                "WHERE statement LIKE ? "
                "ORDER BY last_seen DESC LIMIT ?",
                (f"%{query}%", limit),
            ).fetchall()
        except Exception:
            return []
        return [
            {
                "statement": row["statement"],
                "source_uri": row["source_uri"],
                "fact_type": row["fact_type"],
                "last_seen": row["last_seen"],
            }
            for row in rows
        ]

    # ── internals ─────────────────────────────────────────────────────────────

    def _recent_contracts(self, limit: int = 5) -> list[Contract]:
        """Recent contracts from the ledger, used as compiler context."""
        rows = self.repo.conn.execute(
            "SELECT id FROM contracts ORDER BY created_at DESC LIMIT ?",
            (limit,),
        ).fetchall()
        contracts: list[Contract] = []
        for row in rows:
            contract = self.repo.get_contract(row["id"])
            if contract is not None:
                contracts.append(contract)
        return contracts


# ── module-level convenience ─────────────────────────────────────────────────


def create_server(repo_root: str = ".") -> OVAMcpServer:
    """Create an OVAMcpServer for the given repo root."""
    return OVAMcpServer(repo_root=repo_root)


def run(repo_root: str = ".") -> None:
    """Entry point for `ova mcp serve` or standalone script.

    Creates the server and starts the FastMCP transport (stdio by default).
    """
    create_server(repo_root).mcp.run()
