"""MemoryIndexer — builds memory facts from repo data into a MemoryBackend.

Called during ``ova init`` (or on demand). Turns the git log, the file tree,
and the past contracts / invariants in the ledger into sourced facts that
``ova recall`` (or the MCP ``recall`` tool) can query.

All facts emitted here are ``FactType.code`` (law 5 — deterministic: repo data
is observed, not inferred) and every fact has a ``source_uri`` (law 4).
"""

from __future__ import annotations

from collections import Counter
from pathlib import Path

from ova.ledger.repository import LedgerRepository
from ova.memory.base import MemoryBackend
from ova.models import FactType
from ova.repo.detect import get_file_tree, get_git_log


class MemoryIndexer:
    """Builds memory facts from git log, file tree, and ledger contents."""

    def __init__(self, backend: MemoryBackend, repo: LedgerRepository) -> None:
        self.backend = backend
        self.repo = repo

    def index_git_history(self, repo_root: Path, limit: int = 100) -> int:
        """Index git log entries (and per-file churn) as facts.

        For each commit: statement = ``commit <sha>: <message>``,
        source_uri = ``git:<sha>``.
        For each file that appears in commits: statement =
        ``file <path> changed N times in last <limit> commits``,
        source_uri = ``git:<path>``.

        Returns the count of facts stored.
        """
        commits = get_git_log(repo_root, limit=limit)
        if not commits:
            return 0

        count = 0
        churn: Counter[str] = Counter()
        for commit in commits:
            sha = commit.get("sha", "")
            message = commit.get("message", "")
            if not sha:
                continue
            self.backend.store_fact(
                statement=f"commit {sha}: {message}",
                source_uri=f"git:{sha}",
                fact_type=FactType.code,
            )
            count += 1

            # churn: files touched by this commit
            files = _files_in_commit(repo_root, sha)
            for path in files:
                churn[path] += 1

        for path, n in churn.items():
            self.backend.store_fact(
                statement=f"file {path} changed {n} times in last {limit} commits",
                source_uri=f"git:{path}",
                fact_type=FactType.code,
            )
            count += 1

        return count

    def index_file_tree(self, repo_root: Path) -> int:
        """Index each tracked file as a fact.

        statement = ``file: <path>``, source_uri = ``file:<path>``.
        Returns the count of facts stored.
        """
        files = get_file_tree(repo_root)
        count = 0
        for path in files:
            self.backend.store_fact(
                statement=f"file: {path}",
                source_uri=f"file:{path}",
                fact_type=FactType.code,
            )
            count += 1
        return count

    def index_contracts(self) -> int:
        """Index contracts and invariants from the ledger as facts.

        For each contract: statement = ``contract <id>: <goal>``,
        source_uri = ``contract:<id>``.
        For each invariant stored in the ledger: statement =
        ``invariant <id>: <statement>``, source_uri = the invariant's
        ``source_uri``.
        For each invariant *ref* embedded in a contract (not yet promoted to a
        standalone invariant row): the same shape, using the ref's source_uri.

        Returns the count of facts stored.
        """
        count = 0
        contracts = self._list_contracts()
        seen_invariant_ids: set[str] = set()

        for contract in contracts:
            self.backend.store_fact(
                statement=f"contract {contract.id}: {contract.goal}",
                source_uri=f"contract:{contract.id}",
                fact_type=FactType.code,
            )
            count += 1

            for inv_ref in contract.invariants:
                if inv_ref.id in seen_invariant_ids:
                    continue
                seen_invariant_ids.add(inv_ref.id)
                self.backend.store_fact(
                    statement=f"invariant {inv_ref.id}: {inv_ref.statement}",
                    source_uri=inv_ref.source_uri,
                    fact_type=FactType.code,
                )
                count += 1

        # Standalone invariant rows (may include ones also referenced by contracts;
        # prefer the ledger row's source_uri when present, and don't double-emit).
        for inv in self.repo.list_invariants():
            if inv.id in seen_invariant_ids:
                continue
            seen_invariant_ids.add(inv.id)
            self.backend.store_fact(
                statement=f"invariant {inv.id}: {inv.statement}",
                source_uri=inv.source_uri,
                fact_type=FactType.code,
            )
            count += 1

        return count

    def index_all(self, repo_root: Path) -> int:
        """Run all three indexers. Returns the total count of facts stored."""
        total = 0
        total += self.index_git_history(repo_root)
        total += self.index_file_tree(repo_root)
        total += self.index_contracts()
        return total

    # ── internals ──────────────────────────────────────────────────────────────

    def _list_contracts(self):
        """List all contracts in the ledger (with their criteria)."""
        rows = self.repo.conn.execute(
            "SELECT id FROM contracts ORDER BY created_at DESC, id"
        ).fetchall()
        contracts = []
        for row in rows:
            contract = self.repo.get_contract(row["id"])
            if contract is not None:
                contracts.append(contract)
        return contracts


def _files_in_commit(repo_root: Path, sha: str) -> list[str]:
    """Return the repo-relative paths changed by commit ``sha`` (empty on error)."""
    import subprocess

    proc = subprocess.run(
        ["git", "show", "--no-renames", "--name-only", "--pretty=format:", sha],
        cwd=repo_root,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        return []
    return [line for line in proc.stdout.splitlines() if line.strip()]
