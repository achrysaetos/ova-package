"""MemoryBackend — abstract query interface for the OVA memory layer.

The memory layer is the "recall" capability: queries over past contracts,
invariants, git history, and file facts. Every fact carries a ``source_uri``
(law 4 — no fact enters memory without a citable source).

Implementations:
  * ``SqliteMemoryBackend`` — default, uses the ledger ``memory_facts`` table
  * (future) ``GraphitiMemoryBackend`` — opted-in, derived projection
"""

from __future__ import annotations

from abc import ABC, abstractmethod

from ova.models import FactResult, FactType


class MemoryBackend(ABC):
    """Memory query interface. Implementations: sqlite (default), graphiti (future)."""

    @abstractmethod
    def store_fact(
        self,
        statement: str,
        source_uri: str,
        fact_type: FactType,
        facts_json: dict | None = None,
    ) -> str:
        """Store a fact. Returns the fact ID.

        Raises ``ValueError`` if ``source_uri`` is empty (law 4).
        """

    @abstractmethod
    def recall(self, query: str, limit: int = 10) -> list[FactResult]:
        """Retrieve facts matching the query. Every fact has a source_uri."""

    @abstractmethod
    def list_facts(self, fact_type: FactType | None = None) -> list[FactResult]:
        """List all facts, optionally filtered by type."""

    @abstractmethod
    def close(self) -> None:
        """Cleanup resources."""
