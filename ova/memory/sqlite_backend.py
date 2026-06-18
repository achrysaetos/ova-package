"""SqliteMemoryBackend — sqlite fallback for the OVA memory layer.

Uses the existing ``memory_facts`` ledger table (see ``ova.ledger.schema``).
Implements simple keyword matching via ``LIKE`` queries on ``statement`` and
``source_uri``. The connection is owned by the caller (the CLI / indexer) and
is NOT closed by this backend — ``close()`` is a no-op.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
from datetime import datetime, timezone

from ova.memory.base import MemoryBackend
from ova.models import FactResult, FactType


def _now_iso() -> str:
    """UTC timestamp matching SQLite's ``%Y-%m-%dT%H:%M:%fZ`` default format."""
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _content_hash(statement: str, source_uri: str) -> str:
    """Stable SHA-256 of the (statement, source_uri) pair — for de-dup / freshness."""
    digest = hashlib.sha256(f"{source_uri}\x1f{statement}".encode("utf-8")).hexdigest()
    return f"sha256:{digest}"


class SqliteMemoryBackend(MemoryBackend):
    """Memory backend backed by the ledger ``memory_facts`` table."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn = conn
        self.conn.row_factory = sqlite3.Row

    def store_fact(
        self,
        statement: str,
        source_uri: str,
        fact_type: FactType,
        facts_json: dict | None = None,
    ) -> str:
        # law 4 — no fact enters memory without a citable source.
        if source_uri is None or not source_uri.strip():
            raise ValueError("every fact must have a source_uri (law 4)")
        fact_id = f"mf-{uuid.uuid4().hex[:16]}"
        content_hash = _content_hash(statement, source_uri)
        payload = json.dumps(facts_json) if facts_json is not None else "{}"
        self.conn.execute(
            """
            INSERT INTO memory_facts (
                id, statement, source_uri, content_hash, facts_json, fact_type, last_seen
            ) VALUES (?,?,?,?,?,?,?)
            """,
            (
                fact_id,
                statement,
                source_uri,
                content_hash,
                payload,
                fact_type.value,
                _now_iso(),
            ),
        )
        self.conn.commit()
        return fact_id

    def recall(self, query: str, limit: int = 10) -> list[FactResult]:
        if not query.strip():
            return []
        like = f"%{query}%"
        rows = self.conn.execute(
            """
            SELECT statement, source_uri, fact_type, last_seen
              FROM memory_facts
             WHERE statement LIKE ? COLLATE NOCASE
                OR source_uri LIKE ? COLLATE NOCASE
             ORDER BY last_seen DESC
             LIMIT ?
            """,
            (like, like, limit),
        ).fetchall()
        return [self._row_to_fact(r) for r in rows]

    def list_facts(self, fact_type: FactType | None = None) -> list[FactResult]:
        if fact_type is None:
            rows = self.conn.execute(
                "SELECT statement, source_uri, fact_type, last_seen "
                "FROM memory_facts ORDER BY last_seen DESC"
            ).fetchall()
        else:
            rows = self.conn.execute(
                "SELECT statement, source_uri, fact_type, last_seen "
                "FROM memory_facts WHERE fact_type=? ORDER BY last_seen DESC",
                (fact_type.value,),
            ).fetchall()
        return [self._row_to_fact(r) for r in rows]

    def close(self) -> None:
        # The connection is managed externally (by the CLI / indexer); do not close it.
        pass

    @staticmethod
    def _row_to_fact(row: sqlite3.Row) -> FactResult:
        return FactResult(
            statement=row["statement"],
            source_uri=row["source_uri"],
            fact_type=FactType(row["fact_type"]),
            last_seen=row["last_seen"],
        )
