"""Tests for ova.memory.sqlite_backend.SqliteMemoryBackend — written TDD-first.

Exercises the sqlite fallback for the memory layer against the existing
``memory_facts`` ledger table. Covers the laws from PRD §6:
  * law 4 — every fact has a ``source_uri`` (backend refuses to store without one)
  * law 5 — fact_type is deterministic (we always store what we are given)
"""

from __future__ import annotations

import sqlite3

import pytest

from ova.memory.sqlite_backend import SqliteMemoryBackend
from ova.models import FactResult, FactType


@pytest.fixture
def backend(tmp_ledger: sqlite3.Connection) -> SqliteMemoryBackend:
    return SqliteMemoryBackend(tmp_ledger)


# ── store_fact ────────────────────────────────────────────────────────────────


def test_store_fact_inserts_and_returns_id(backend: SqliteMemoryBackend) -> None:
    fact_id = backend.store_fact(
        "login throttle is per-email",
        "src/auth/throttle.ts",
        FactType.code,
    )
    assert isinstance(fact_id, str)
    assert fact_id  # non-empty
    # Row exists in the table.
    row = backend.conn.execute(
        "SELECT statement, source_uri, fact_type FROM memory_facts WHERE id=?",
        (fact_id,),
    ).fetchone()
    assert row is not None
    assert row[0] == "login throttle is per-email"
    assert row[1] == "src/auth/throttle.ts"
    assert row[2] == "code"


def test_store_fact_without_source_uri_raises(backend: SqliteMemoryBackend) -> None:
    # law 4 — no fact enters memory without a citable source.
    with pytest.raises(ValueError):
        backend.store_fact("a fact with no source", "", FactType.code)
    with pytest.raises(ValueError):
        backend.store_fact("a fact with no source", "   ", FactType.code)


def test_store_fact_persists_facts_json(backend: SqliteMemoryBackend) -> None:
    payload = {"churn": 7, "files": ["a.ts", "b.ts"]}
    fact_id = backend.store_fact(
        "file a.ts changed 7 times",
        "git:a.ts",
        FactType.code,
        facts_json=payload,
    )
    import json

    row = backend.conn.execute(
        "SELECT facts_json FROM memory_facts WHERE id=?", (fact_id,)
    ).fetchone()
    assert json.loads(row[0]) == payload


def test_store_fact_generates_content_hash(backend: SqliteMemoryBackend) -> None:
    fact_id = backend.store_fact("s", "src/x.ts", FactType.code)
    row = backend.conn.execute(
        "SELECT content_hash FROM memory_facts WHERE id=?", (fact_id,)
    ).fetchone()
    assert row[0]  # non-empty hash


# ── recall ─────────────────────────────────────────────────────────────────────


def test_recall_finds_by_keyword_in_statement(backend: SqliteMemoryBackend) -> None:
    backend.store_fact("login throttle is per-email", "src/auth/throttle.ts", FactType.code)
    backend.store_fact("unrelated fact about docs", "docs/README.md", FactType.code)
    results = backend.recall("throttle")
    assert len(results) == 1
    assert isinstance(results[0], FactResult)
    assert "throttle" in results[0].statement
    assert results[0].source_uri == "src/auth/throttle.ts"


def test_recall_finds_by_keyword_in_source_uri(backend: SqliteMemoryBackend) -> None:
    backend.store_fact("a fact", "git:abc123", FactType.code)
    backend.store_fact("another fact", "file:src/app.ts", FactType.code)
    results = backend.recall("abc123")
    assert len(results) == 1
    assert results[0].source_uri == "git:abc123"


def test_recall_is_case_insensitive(backend: SqliteMemoryBackend) -> None:
    backend.store_fact("Throttle Per-Email", "src/auth/throttle.ts", FactType.code)
    results = backend.recall("throttle")
    assert len(results) == 1


def test_recall_returns_empty_when_no_match(backend: SqliteMemoryBackend) -> None:
    backend.store_fact("a fact", "src/x.ts", FactType.code)
    results = backend.recall("nonexistent-keyword")
    assert results == []


def test_recall_respects_limit(backend: SqliteMemoryBackend) -> None:
    for i in range(5):
        backend.store_fact(f"throttle fact number {i}", f"src/throttle{i}.ts", FactType.code)
    results = backend.recall("throttle", limit=3)
    assert len(results) == 3


def test_recall_result_has_required_fields(backend: SqliteMemoryBackend) -> None:
    backend.store_fact("throttle fact", "src/auth/throttle.ts", FactType.code)
    results = backend.recall("throttle")
    assert len(results) == 1
    fact = results[0]
    assert fact.statement
    assert fact.source_uri
    assert fact.fact_type == FactType.code
    assert fact.last_seen  # timestamp populated by DB default


# ── list_facts ─────────────────────────────────────────────────────────────────


def test_list_facts_returns_all(backend: SqliteMemoryBackend) -> None:
    backend.store_fact("fact one", "src/a.ts", FactType.code)
    backend.store_fact("fact two", "src/b.ts", FactType.semantic)
    facts = backend.list_facts()
    assert len(facts) == 2
    assert all(isinstance(f, FactResult) for f in facts)


def test_list_facts_filters_by_type(backend: SqliteMemoryBackend) -> None:
    backend.store_fact("code fact", "src/a.ts", FactType.code)
    backend.store_fact("semantic fact", "src/b.ts", FactType.semantic)
    code_facts = backend.list_facts(FactType.code)
    assert len(code_facts) == 1
    assert code_facts[0].fact_type == FactType.code
    assert code_facts[0].statement == "code fact"
    semantic_facts = backend.list_facts(FactType.semantic)
    assert len(semantic_facts) == 1
    assert semantic_facts[0].fact_type == FactType.semantic


def test_list_facts_empty_when_table_empty(backend: SqliteMemoryBackend) -> None:
    assert backend.list_facts() == []


# ── close ──────────────────────────────────────────────────────────────────────


def test_close_is_noop(backend: SqliteMemoryBackend, tmp_ledger: sqlite3.Connection) -> None:
    # close() must not close the externally-managed connection.
    backend.close()
    # Connection should still be usable.
    tmp_ledger.execute("SELECT 1 FROM memory_facts LIMIT 1").fetchone()
