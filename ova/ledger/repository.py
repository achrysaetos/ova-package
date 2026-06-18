"""LedgerRepository — data access layer for the OVA SQLite evidence ledger.

The repository is the single chokepoint for all reads/writes against the ledger.
It owns no schema (see ``ova.ledger.schema``) and no business logic beyond
serialization and the append-only / status-lifecycle rules documented in the
PRD.

Rules enforced here:
  * ``evidence`` and ``verified_outcomes`` are append-only: there is no update
    or delete method, and ``create_*`` refuses to overwrite an existing id.
  * ``contracts`` follow the draft -> approved -> active -> superseded|discarded
    lifecycle; approving a contract stamps the ``human_approved`` fields.
  * ``PRAGMA foreign_keys = ON`` is set on the connection in the constructor.
  * JSON array columns (``non_goals`` etc.) are serialized with ``json``.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from typing import Any

from ova.models import (
    AcceptanceCriterion,
    Assumption,
    AssumptionStatus,
    Claim,
    Contract,
    ContractStatus,
    Criticality,
    Evidence,
    EvidenceKind,
    Invariant,
    InvariantRef,
    InvariantRecordStatus,
    LikelyRegression,
    Verdict,
    VerifiedOutcome,
)


def _now_iso() -> str:
    """UTC timestamp matching SQLite's ``%Y-%m-%dT%H:%M:%fZ`` default format."""
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _dump_strs(items: list[str]) -> str:
    return json.dumps(list(items))


def _dump_enums(items: list[EvidenceKind]) -> str:
    return json.dumps([e.value for e in items])


def _dump_models(items: list[LikelyRegression]) -> str:
    return json.dumps([m.model_dump() for m in items])


def _dump_invariant_refs(items: list[InvariantRef]) -> str:
    return json.dumps([m.model_dump() for m in items])


class LedgerRepository:
    """Data-access layer over a SQLite ledger connection."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn = conn
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON;")

    # ── Contracts ────────────────────────────────────────────────────────────

    def create_contract(self, contract: Contract) -> Contract:
        """Insert a contract and all its acceptance_criteria atomically.

        Returns the contract as persisted (with DB-populated timestamps).
        Raises ``sqlite3.IntegrityError`` if any row collides; the whole
        insert is rolled back so no partial contract remains.
        """
        now = _now_iso()
        created_at = contract.created_at or now
        updated_at = contract.updated_at or now
        try:
            self.conn.execute(
                """
                INSERT INTO contracts (
                    id, intent_raw, goal, non_goals, invariants, affected_surfaces,
                    likely_regressions, required_evidence, status,
                    human_approved, human_approved_by, human_approved_at,
                    created_at, updated_at
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    contract.id,
                    contract.intent_raw,
                    contract.goal,
                    _dump_strs(contract.non_goals),
                    _dump_invariant_refs(contract.invariants),
                    _dump_strs(contract.affected_surfaces),
                    _dump_models(contract.likely_regressions),
                    _dump_enums(contract.required_evidence),
                    contract.status.value,
                    1 if contract.human_approved else 0,
                    contract.human_approved_by,
                    contract.human_approved_at,
                    created_at,
                    updated_at,
                ),
            )
            for ac in contract.acceptance_criteria:
                self.conn.execute(
                    """
                    INSERT INTO acceptance_criteria (
                        id, contract_id, ordinal, statement,
                        evidence_type_required, criticality
                    ) VALUES (?,?,?,?,?,?)
                    """,
                    (
                        ac.id,
                        contract.id,
                        ac.ordinal,
                        ac.statement,
                        ac.evidence_type_required.value if ac.evidence_type_required else None,
                        ac.criticality.value,
                    ),
                )
            self.conn.commit()
        except Exception:
            self.conn.rollback()
            raise
        got = self.get_contract(contract.id)
        assert got is not None  # just inserted
        return got

    def get_contract(self, contract_id: str) -> Contract | None:
        row = self.conn.execute(
            "SELECT * FROM contracts WHERE id=?", (contract_id,)
        ).fetchone()
        if row is None:
            return None
        return self._row_to_contract(row, self.list_criteria(contract_id))

    def update_contract_status(
        self,
        contract_id: str,
        status: ContractStatus,
        approved_by: str | None = None,
    ) -> None:
        """Update a contract's status. Stamps ``human_approved`` fields on approval."""
        existing = self.conn.execute(
            "SELECT 1 FROM contracts WHERE id=?", (contract_id,)
        ).fetchone()
        if existing is None:
            raise ValueError(f"contract not found: {contract_id}")

        now = _now_iso()
        if status is ContractStatus.approved:
            self.conn.execute(
                """
                UPDATE contracts
                   SET status=?, human_approved=1, human_approved_by=?,
                       human_approved_at=?, updated_at=?
                 WHERE id=?
                """,
                (status.value, approved_by, now, now, contract_id),
            )
        else:
            self.conn.execute(
                "UPDATE contracts SET status=?, updated_at=? WHERE id=?",
                (status.value, now, contract_id),
            )
        self.conn.commit()

    def list_criteria(self, contract_id: str) -> list[AcceptanceCriterion]:
        rows = self.conn.execute(
            "SELECT * FROM acceptance_criteria WHERE contract_id=? ORDER BY ordinal",
            (contract_id,),
        ).fetchall()
        return [self._row_to_criterion(r) for r in rows]

    # ── Evidence (append-only) ───────────────────────────────────────────────

    def create_evidence(self, evidence: Evidence) -> Evidence:
        """Insert evidence. Refuses to overwrite an existing id (append-only)."""
        if self._row_exists("evidence", evidence.id):
            raise ValueError(
                f"evidence {evidence.id} already exists — evidence is append-only"
            )
        ev = evidence
        if ev.created_at is None:
            ev = ev.model_copy(update={"created_at": _now_iso()})
        self.conn.execute(
            """
            INSERT INTO evidence (
                id, kind, result, payload, source_uri, content_hash,
                verifier_id, created_at
            ) VALUES (?,?,?,?,?,?,?,?)
            """,
            (
                ev.id,
                ev.kind.value,
                ev.result.value,
                json.dumps(ev.payload),
                ev.source_uri,
                ev.content_hash,
                ev.verifier_id,
                ev.created_at,
            ),
        )
        self.conn.commit()
        return ev

    # ── Verified outcomes (append-only) ──────────────────────────────────────

    def create_outcome(self, outcome: VerifiedOutcome) -> VerifiedOutcome:
        """Insert a verified outcome. Refuses to overwrite an existing id (append-only)."""
        if self._row_exists("verified_outcomes", outcome.id):
            raise ValueError(
                f"outcome {outcome.id} already exists — outcomes are append-only"
            )
        vo = outcome
        if vo.created_at is None:
            vo = vo.model_copy(update={"created_at": _now_iso()})
        self.conn.execute(
            """
            INSERT INTO verified_outcomes (
                id, contract_id, diff_ref, verdict, confidence_low,
                confidence_high, approver, approved_at, created_at
            ) VALUES (?,?,?,?,?,?,?,?,?)
            """,
            (
                vo.id,
                vo.contract_id,
                vo.diff_ref,
                vo.verdict.value,
                vo.confidence_low,
                vo.confidence_high,
                vo.approver,
                vo.approved_at,
                vo.created_at,
            ),
        )
        self.conn.commit()
        return vo

    def list_outcomes(self, contract_id: str) -> list[VerifiedOutcome]:
        rows = self.conn.execute(
            "SELECT * FROM verified_outcomes WHERE contract_id=? ORDER BY created_at, id",
            (contract_id,),
        ).fetchall()
        return [self._row_to_outcome(r) for r in rows]

    # ── Assumptions ──────────────────────────────────────────────────────────

    def create_assumption(self, assumption: Assumption) -> Assumption:
        a = assumption
        if a.approved_at is None:
            a = a.model_copy(update={"approved_at": _now_iso()})
        self.conn.execute(
            """
            INSERT INTO assumptions (
                id, statement, criterion_id, invariant_id, approved_by,
                approved_at, expires_at, status
            ) VALUES (?,?,?,?,?,?,?,?)
            """,
            (
                a.id,
                a.statement,
                a.criterion_id,
                a.invariant_id,
                a.approved_by,
                a.approved_at,
                a.expires_at,
                a.status.value,
            ),
        )
        self.conn.commit()
        return a

    def get_active_assumptions(
        self,
        criterion_id: str | None = None,
        invariant_id: str | None = None,
    ) -> list[Assumption]:
        """Active, non-expired assumptions. Expiry is checked at query time."""
        sql = (
            "SELECT * FROM assumptions "
            "WHERE status=? AND (expires_at IS NULL OR expires_at > ?)"
        )
        params: list[Any] = [AssumptionStatus.active.value, _now_iso()]
        if criterion_id is not None:
            sql += " AND criterion_id=?"
            params.append(criterion_id)
        if invariant_id is not None:
            sql += " AND invariant_id=?"
            params.append(invariant_id)
        rows = self.conn.execute(sql, params).fetchall()
        return [self._row_to_assumption(r) for r in rows]

    # ── Invariants (upsert) ──────────────────────────────────────────────────

    def create_invariant(self, invariant: Invariant) -> Invariant:
        """Insert a new invariant or update an existing one (upsert by id)."""
        now = _now_iso()
        created_at = invariant.created_at or now
        self.conn.execute(
            """
            INSERT INTO invariants (
                id, statement, scope, source_uri, status,
                last_verified_outcome_id, created_at, updated_at
            ) VALUES (?,?,?,?,?,?,?,?)
            ON CONFLICT(id) DO UPDATE SET
                statement=excluded.statement,
                scope=excluded.scope,
                source_uri=excluded.source_uri,
                status=excluded.status,
                last_verified_outcome_id=excluded.last_verified_outcome_id,
                updated_at=excluded.updated_at
            """,
            (
                invariant.id,
                invariant.statement,
                invariant.scope,
                invariant.source_uri,
                invariant.status.value,
                invariant.last_verified_outcome_id,
                created_at,
                now,
            ),
        )
        self.conn.commit()
        got = self.get_invariant(invariant.id)
        assert got is not None
        return got

    def get_invariant(self, invariant_id: str) -> Invariant | None:
        row = self.conn.execute(
            "SELECT * FROM invariants WHERE id=?", (invariant_id,)
        ).fetchone()
        return self._row_to_invariant(row) if row is not None else None

    def list_invariants(self, scope: str | None = None) -> list[Invariant]:
        if scope is None:
            rows = self.conn.execute("SELECT * FROM invariants ORDER BY id").fetchall()
        else:
            rows = self.conn.execute(
                "SELECT * FROM invariants WHERE scope=? ORDER BY id", (scope,)
            ).fetchall()
        return [self._row_to_invariant(r) for r in rows]

    # ── Claims ───────────────────────────────────────────────────────────────

    def create_claim(self, claim: Claim) -> Claim:
        c = claim
        if c.created_at is None:
            c = c.model_copy(update={"created_at": _now_iso()})
        self.conn.execute(
            """
            INSERT INTO claims (
                id, contract_id, outcome_id, statement, status,
                confidence_low, confidence_high, source_uri, created_at
            ) VALUES (?,?,?,?,?,?,?,?,?)
            """,
            (
                c.id,
                c.contract_id,
                c.outcome_id,
                c.statement,
                c.status.value,
                c.confidence_low,
                c.confidence_high,
                c.source_uri,
                c.created_at,
            ),
        )
        self.conn.commit()
        return c

    def link_claim_evidence(self, claim_id: str, evidence_id: str) -> None:
        self.conn.execute(
            "INSERT INTO claim_evidence (claim_id, evidence_id) VALUES (?,?)",
            (claim_id, evidence_id),
        )
        self.conn.commit()

    # ── Composite read for `ova ledger show` ─────────────────────────────────

    def get_contract_with_outcomes(self, contract_id: str) -> dict:
        """Return ``{"contract": Contract | None, "outcomes": list[VerifiedOutcome]}``."""
        contract = self.get_contract(contract_id)
        outcomes = self.list_outcomes(contract_id) if contract is not None else []
        return {"contract": contract, "outcomes": outcomes}

    # ── Row → model helpers ──────────────────────────────────────────────────

    def _row_to_contract(self, row: sqlite3.Row, criteria: list[AcceptanceCriterion]) -> Contract:
        return Contract(
            id=row["id"],
            intent_raw=row["intent_raw"],
            goal=row["goal"],
            acceptance_criteria=criteria,
            non_goals=json.loads(row["non_goals"]),
            invariants=[
                InvariantRef.model_validate(d)
                for d in json.loads(row["invariants"])
            ],
            affected_surfaces=json.loads(row["affected_surfaces"]),
            likely_regressions=[
                LikelyRegression.model_validate(d)
                for d in json.loads(row["likely_regressions"])
            ],
            required_evidence=[EvidenceKind(v) for v in json.loads(row["required_evidence"])],
            status=ContractStatus(row["status"]),
            human_approved=bool(row["human_approved"]),
            human_approved_by=row["human_approved_by"],
            human_approved_at=row["human_approved_at"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    @staticmethod
    def _row_to_criterion(row: sqlite3.Row) -> AcceptanceCriterion:
        etr = row["evidence_type_required"]
        return AcceptanceCriterion(
            id=row["id"],
            ordinal=row["ordinal"],
            statement=row["statement"],
            evidence_type_required=EvidenceKind(etr) if etr is not None else None,
            criticality=Criticality(row["criticality"]),
        )

    @staticmethod
    def _row_to_outcome(row: sqlite3.Row) -> VerifiedOutcome:
        return VerifiedOutcome(
            id=row["id"],
            contract_id=row["contract_id"],
            diff_ref=row["diff_ref"],
            verdict=Verdict(row["verdict"]),
            confidence_low=row["confidence_low"],
            confidence_high=row["confidence_high"],
            approver=row["approver"],
            approved_at=row["approved_at"],
            created_at=row["created_at"],
        )

    @staticmethod
    def _row_to_assumption(row: sqlite3.Row) -> Assumption:
        return Assumption(
            id=row["id"],
            statement=row["statement"],
            criterion_id=row["criterion_id"],
            invariant_id=row["invariant_id"],
            approved_by=row["approved_by"],
            approved_at=row["approved_at"],
            expires_at=row["expires_at"],
            status=AssumptionStatus(row["status"]),
        )

    @staticmethod
    def _row_to_invariant(row: sqlite3.Row) -> Invariant:
        return Invariant(
            id=row["id"],
            statement=row["statement"],
            scope=row["scope"],
            source_uri=row["source_uri"],
            status=InvariantRecordStatus(row["status"]),
            last_verified_outcome_id=row["last_verified_outcome_id"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    # ── internals ────────────────────────────────────────────────────────────

    def _row_exists(self, table: str, pk: str) -> bool:
        row = self.conn.execute(
            f"SELECT 1 FROM {table} WHERE id=?", (pk,)
        ).fetchone()
        return row is not None
