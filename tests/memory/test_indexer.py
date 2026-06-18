"""Tests for ova.memory.indexer.MemoryIndexer — written TDD-first.

The indexer turns repo data (git log, file tree, past contracts / invariants)
into memory facts stored via a MemoryBackend. All facts emitted are
``FactType.code`` (law 5 — deterministic) and every fact has a ``source_uri``
(law 4).
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from ova.ledger.repository import LedgerRepository
from ova.memory.indexer import MemoryIndexer
from ova.memory.sqlite_backend import SqliteMemoryBackend
from ova.models import (
    AcceptanceCriterion,
    Contract,
    ContractStatus,
    Invariant,
    InvariantRecordStatus,
    InvariantRef,
)


@pytest.fixture
def backend(tmp_ledger: sqlite3.Connection) -> SqliteMemoryBackend:
    return SqliteMemoryBackend(tmp_ledger)


@pytest.fixture
def repo(tmp_ledger: sqlite3.Connection) -> LedgerRepository:
    return LedgerRepository(tmp_ledger)


@pytest.fixture
def indexer(
    backend: SqliteMemoryBackend, repo: LedgerRepository
) -> MemoryIndexer:
    return MemoryIndexer(backend, repo)


def _seed_contract(repo: LedgerRepository, contract_id: str = "oc-idx-1") -> Contract:
    contract = Contract(
        id=contract_id,
        intent_raw="make login throttle per-email not per-IP",
        goal="Replace IP-based login throttle with per-email throttle.",
        acceptance_criteria=[
            AcceptanceCriterion(id=f"{contract_id}-ac-1", ordinal=1, statement="c1"),
        ],
        invariants=[
            InvariantRef(id="I-1", statement="/admin still requires auth", source_uri="src/admin/middleware.ts:12"),
        ],
        affected_surfaces=["src/auth/throttle.ts"],
        status=ContractStatus.draft,
    )
    return repo.create_contract(contract)


def _seed_standalone_invariant(repo: LedgerRepository) -> Invariant:
    return repo.create_invariant(
        Invariant(
            id="I-standalone",
            statement="rate limit never below 1/sec",
            scope="src/auth",
            source_uri="src/auth/rate.ts:42",
            status=InvariantRecordStatus.active,
        )
    )


# ── index_git_history ──────────────────────────────────────────────────────────


def test_index_git_history_creates_commit_facts(
    indexer: MemoryIndexer, tmp_git_repo: Path, backend: SqliteMemoryBackend
) -> None:
    count = indexer.index_git_history(tmp_git_repo, limit=100)
    # tmp_git_repo has 2 commits → at least 2 commit facts, plus churn facts.
    assert count >= 2
    facts = backend.list_facts()
    commit_facts = [f for f in facts if f.source_uri.startswith("git:") and len(f.source_uri) > 4]
    # commit facts have source_uri "git:<sha>"
    assert any(f.source_uri.startswith("git:") for f in facts)
    assert all(f.fact_type.value == "code" for f in facts)


def test_index_git_history_creates_churn_facts(
    indexer: MemoryIndexer, tmp_git_repo: Path, backend: SqliteMemoryBackend
) -> None:
    indexer.index_git_history(tmp_git_repo, limit=100)
    facts = backend.list_facts()
    # churn facts have source_uri "git:<path>"
    churn = [f for f in facts if f.source_uri.startswith("git:") and "/" in f.source_uri]
    assert len(churn) >= 1
    # statement should mention "changed N times"
    assert any("changed" in f.statement for f in churn)


def test_index_git_history_returns_count(
    indexer: MemoryIndexer, tmp_git_repo: Path
) -> None:
    count = indexer.index_git_history(tmp_git_repo, limit=100)
    assert count > 0


def test_index_git_history_non_git_repo_returns_zero(
    indexer: MemoryIndexer, tmp_path: Path
) -> None:
    # tmp_path is not a git repo → no commits → 0 facts.
    count = indexer.index_git_history(tmp_path, limit=100)
    assert count == 0


# ── index_file_tree ─────────────────────────────────────────────────────────────


def test_index_file_tree_creates_file_facts(
    indexer: MemoryIndexer, tmp_git_repo: Path, backend: SqliteMemoryBackend
) -> None:
    count = indexer.index_file_tree(tmp_git_repo)
    # tmp_git_repo tracks README.md + src/app.ts → 2 files.
    assert count == 2
    facts = backend.list_facts()
    assert all(f.fact_type.value == "code" for f in facts)
    assert all(f.source_uri.startswith("file:") for f in facts)
    # both tracked files appear
    source_uris = {f.source_uri for f in facts}
    assert "file:README.md" in source_uris
    assert "file:src/app.ts" in source_uris


def test_index_file_tree_statement_format(
    indexer: MemoryIndexer, tmp_git_repo: Path, backend: SqliteMemoryBackend
) -> None:
    indexer.index_file_tree(tmp_git_repo)
    facts = backend.list_facts()
    by_uri = {f.source_uri: f.statement for f in facts}
    assert by_uri["file:README.md"] == "file: README.md"
    assert by_uri["file:src/app.ts"] == "file: src/app.ts"


# ── index_contracts ─────────────────────────────────────────────────────────────


def test_index_contracts_creates_contract_facts(
    indexer: MemoryIndexer, repo: LedgerRepository, backend: SqliteMemoryBackend
) -> None:
    contract = _seed_contract(repo)
    count = indexer.index_contracts()
    assert count >= 1
    facts = backend.list_facts()
    contract_facts = [f for f in facts if f.source_uri.startswith("contract:")]
    assert len(contract_facts) == 1
    assert contract_facts[0].source_uri == f"contract:{contract.id}"
    assert contract.goal in contract_facts[0].statement
    assert contract.id in contract_facts[0].statement


def test_index_contracts_creates_invariant_facts_from_contract_refs(
    indexer: MemoryIndexer, repo: LedgerRepository, backend: SqliteMemoryBackend
) -> None:
    _seed_contract(repo)
    indexer.index_contracts()
    facts = backend.list_facts()
    inv_facts = [f for f in facts if f.source_uri == "src/admin/middleware.ts:12"]
    assert len(inv_facts) == 1
    assert "I-1" in inv_facts[0].statement
    assert "/admin still requires auth" in inv_facts[0].statement


def test_index_contracts_creates_invariant_facts_from_stored_invariants(
    indexer: MemoryIndexer, repo: LedgerRepository, backend: SqliteMemoryBackend
) -> None:
    inv = _seed_standalone_invariant(repo)
    indexer.index_contracts()
    facts = backend.list_facts()
    inv_facts = [f for f in facts if f.source_uri == inv.source_uri]
    assert len(inv_facts) == 1
    assert inv.id in inv_facts[0].statement
    assert inv.statement in inv_facts[0].statement


def test_index_contracts_empty_when_nothing_in_ledger(
    indexer: MemoryIndexer
) -> None:
    assert indexer.index_contracts() == 0


# ── index_all ───────────────────────────────────────────────────────────────────


def test_index_all_calls_all_three_and_returns_total(
    indexer: MemoryIndexer, tmp_git_repo: Path, repo: LedgerRepository
) -> None:
    _seed_contract(repo)
    _seed_standalone_invariant(repo)
    total = indexer.index_all(tmp_git_repo)
    assert total > 0
    # total == git + files + contracts
    g = indexer.index_git_history(tmp_git_repo)
    # NOTE: index_all already stored facts; re-running adds duplicates with new ids,
    # so we compare against a fresh indexer/backend for the decomposition check.
    assert total >= 2  # at least the 2 files from index_file_tree


def test_index_all_decomposition(
    tmp_git_repo: Path, tmp_path: Path
) -> None:
    """index_all total equals the sum of the three sub-indexers on a fresh backend."""
    from ova.ledger.schema import init_db

    # Two independent ledgers seeded identically, so the only variable is which
    # indexer method runs.
    db_a = tmp_path / "a" / ".ova" / "ledger.db"
    db_a.parent.mkdir(parents=True)
    conn_a = init_db(db_a)
    repo_a = LedgerRepository(conn_a)
    _seed_contract(repo_a)
    _seed_standalone_invariant(repo_a)
    idx_a = MemoryIndexer(SqliteMemoryBackend(conn_a), repo_a)
    git_count = idx_a.index_git_history(tmp_git_repo)
    file_count = idx_a.index_file_tree(tmp_git_repo)
    contract_count = idx_a.index_contracts()
    conn_a.close()

    db_b = tmp_path / "b" / ".ova" / "ledger.db"
    db_b.parent.mkdir(parents=True)
    conn_b = init_db(db_b)
    repo_b = LedgerRepository(conn_b)
    _seed_contract(repo_b)
    _seed_standalone_invariant(repo_b)
    idx_b = MemoryIndexer(SqliteMemoryBackend(conn_b), repo_b)
    total = idx_b.index_all(tmp_git_repo)
    conn_b.close()

    assert total == git_count + file_count + contract_count


# ── law 4 + law 5 invariants ─────────────────────────────────────────────────────


def test_all_indexed_facts_have_source_uri_and_code_type(
    indexer: MemoryIndexer, tmp_git_repo: Path, repo: LedgerRepository
) -> None:
    _seed_contract(repo)
    _seed_standalone_invariant(repo)
    indexer.index_all(tmp_git_repo)
    from ova.memory.sqlite_backend import SqliteMemoryBackend  # noqa: F401

    facts = indexer.backend.list_facts()
    assert facts, "expected some facts to be indexed"
    for f in facts:
        assert f.source_uri, f"fact missing source_uri: {f}"
        assert f.fact_type.value == "code", f"fact not code-typed: {f}"
