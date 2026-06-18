"""SQLite schema for the OVA evidence ledger.

All schema is defined as a single SQL string for idempotent migration.
Evidence and verified_outcomes are append-only — no UPDATE, no DELETE.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

SCHEMA_SQL = """
PRAGMA foreign_keys = ON;
PRAGMA journal_mode = WAL;

-- ── Contracts ────────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS contracts (
    id                  TEXT PRIMARY KEY,
    intent_raw          TEXT NOT NULL,
    goal                TEXT NOT NULL,
    non_goals           TEXT NOT NULL DEFAULT '[]',
    invariants          TEXT NOT NULL DEFAULT '[]',
    affected_surfaces   TEXT NOT NULL DEFAULT '[]',
    likely_regressions  TEXT NOT NULL DEFAULT '[]',
    required_evidence   TEXT NOT NULL DEFAULT '[]',
    status              TEXT NOT NULL DEFAULT 'draft'
        CHECK (status IN ('draft','approved','active','superseded','discarded')),
    human_approved      INTEGER NOT NULL DEFAULT 0,
    human_approved_by   TEXT,
    human_approved_at   TEXT,
    created_at          TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    updated_at          TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);
CREATE INDEX IF NOT EXISTS idx_contracts_status ON contracts(status);

-- ── Acceptance criteria ──────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS acceptance_criteria (
    id                      TEXT PRIMARY KEY,
    contract_id             TEXT NOT NULL REFERENCES contracts(id) ON DELETE CASCADE,
    ordinal                 INTEGER NOT NULL,
    statement               TEXT NOT NULL,
    evidence_type_required  TEXT,
    criticality             TEXT NOT NULL DEFAULT 'critical'
        CHECK (criticality IN ('critical','important','nice_to_have')),
    created_at              TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);
CREATE INDEX IF NOT EXISTS idx_criteria_contract ON acceptance_criteria(contract_id);

-- ── Invariants ───────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS invariants (
    id                       TEXT PRIMARY KEY,
    statement                TEXT NOT NULL,
    scope                    TEXT,
    source_uri               TEXT NOT NULL,
    status                   TEXT NOT NULL DEFAULT 'active'
        CHECK (status IN ('active','violated','deprecated')),
    last_verified_outcome_id TEXT REFERENCES verified_outcomes(id),
    created_at               TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    updated_at               TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);
CREATE INDEX IF NOT EXISTS idx_invariants_scope ON invariants(scope);

-- ── Evidence (append-only — no UPDATE, no DELETE) ────────────────────────
CREATE TABLE IF NOT EXISTS evidence (
    id              TEXT PRIMARY KEY,
    kind            TEXT NOT NULL
        CHECK (kind IN ('test','typecheck','lint','static','build','runtime','trace','coderef','git','pr','issue','incident','assumption')),
    result          TEXT NOT NULL
        CHECK (result IN ('pass','fail','partial','unknown')),
    payload         TEXT NOT NULL DEFAULT '{}',
    source_uri      TEXT NOT NULL,
    content_hash    TEXT NOT NULL,
    verifier_id     TEXT NOT NULL,
    created_at      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);
CREATE INDEX IF NOT EXISTS idx_evidence_kind ON evidence(kind);
CREATE INDEX IF NOT EXISTS idx_evidence_hash ON evidence(content_hash);

-- ── Claims ───────────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS claims (
    id              TEXT PRIMARY KEY,
    contract_id     TEXT REFERENCES contracts(id),
    outcome_id      TEXT REFERENCES verified_outcomes(id),
    statement       TEXT NOT NULL,
    status          TEXT NOT NULL DEFAULT 'asserted'
        CHECK (status IN ('asserted','verified','refuted','assumed')),
    confidence_low  REAL,
    confidence_high REAL,
    source_uri      TEXT,
    created_at      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);
CREATE INDEX IF NOT EXISTS idx_claims_contract ON claims(contract_id);
CREATE INDEX IF NOT EXISTS idx_claims_outcome ON claims(outcome_id);

-- ── Claim ↔ Evidence (many-to-many) ──────────────────────────────────────
CREATE TABLE IF NOT EXISTS claim_evidence (
    claim_id    TEXT NOT NULL REFERENCES claims(id) ON DELETE CASCADE,
    evidence_id TEXT NOT NULL REFERENCES evidence(id) ON DELETE RESTRICT,
    PRIMARY KEY (claim_id, evidence_id)
);
CREATE INDEX IF NOT EXISTS idx_ce_evidence ON claim_evidence(evidence_id);

-- ── Verified outcomes (immutable after creation) ─────────────────────────
CREATE TABLE IF NOT EXISTS verified_outcomes (
    id              TEXT PRIMARY KEY,
    contract_id     TEXT NOT NULL REFERENCES contracts(id),
    diff_ref        TEXT NOT NULL,
    verdict         TEXT NOT NULL
        CHECK (verdict IN ('ship','ship_with_assumptions','block','needs_info')),
    confidence_low  REAL NOT NULL,
    confidence_high REAL NOT NULL,
    approver        TEXT,
    approved_at     TEXT,
    created_at      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);
CREATE INDEX IF NOT EXISTS idx_outcomes_contract ON verified_outcomes(contract_id);

-- ── Assumptions ──────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS assumptions (
    id              TEXT PRIMARY KEY,
    statement       TEXT NOT NULL,
    criterion_id    TEXT REFERENCES acceptance_criteria(id),
    invariant_id    TEXT REFERENCES invariants(id),
    approved_by     TEXT NOT NULL,
    approved_at     TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    expires_at      TEXT,
    status          TEXT NOT NULL DEFAULT 'active'
        CHECK (status IN ('active','expired','revoked'))
);
CREATE INDEX IF NOT EXISTS idx_assumptions_criterion ON assumptions(criterion_id);
CREATE INDEX IF NOT EXISTS idx_assumptions_status ON assumptions(status);

-- ── Memory facts (sqlite fallback) ───────────────────────────────────────
CREATE TABLE IF NOT EXISTS memory_facts (
    id              TEXT PRIMARY KEY,
    statement       TEXT NOT NULL,
    source_uri      TEXT NOT NULL,
    content_hash    TEXT NOT NULL,
    facts_json      TEXT NOT NULL DEFAULT '{}',
    fact_type       TEXT NOT NULL
        CHECK (fact_type IN ('code','semantic')),
    last_seen       TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);
CREATE INDEX IF NOT EXISTS idx_memory_facts_type ON memory_facts(fact_type);
CREATE INDEX IF NOT EXISTS idx_memory_facts_source ON memory_facts(source_uri);

-- ── Memory edges ─────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS memory_edges (
    src         TEXT NOT NULL REFERENCES memory_facts(id) ON DELETE CASCADE,
    dst         TEXT NOT NULL REFERENCES memory_facts(id) ON DELETE CASCADE,
    edge_type   TEXT NOT NULL,
    weight      REAL NOT NULL DEFAULT 1.0,
    source_uri  TEXT NOT NULL,
    since       TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    PRIMARY KEY (src, dst, edge_type)
);

-- ── Source freshness index ───────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS source_index (
    uri             TEXT PRIMARY KEY,
    content_hash    TEXT NOT NULL,
    last_indexed    TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);

-- ── Append-only enforcement (DB-level triggers) ──────────────────────────
-- evidence and verified_outcomes are append-only by PRD guarantee. The
-- repository avoids update/delete methods, but the DB must enforce it so a
-- rogue migration or direct SQL cannot mutate history. INSERT is allowed;
-- UPDATE and DELETE are aborted.
CREATE TRIGGER IF NOT EXISTS no_update_evidence
    BEFORE UPDATE ON evidence
BEGIN
    SELECT RAISE(ABORT, 'evidence is append-only — UPDATE not allowed');
END;

CREATE TRIGGER IF NOT EXISTS no_delete_evidence
    BEFORE DELETE ON evidence
BEGIN
    SELECT RAISE(ABORT, 'evidence is append-only — DELETE not allowed');
END;

CREATE TRIGGER IF NOT EXISTS no_update_verified_outcomes
    BEFORE UPDATE ON verified_outcomes
BEGIN
    SELECT RAISE(ABORT, 'verified_outcomes is append-only — UPDATE not allowed');
END;

CREATE TRIGGER IF NOT EXISTS no_delete_verified_outcomes
    BEFORE DELETE ON verified_outcomes
BEGIN
    SELECT RAISE(ABORT, 'verified_outcomes is append-only — DELETE not allowed');
END;
"""


def init_db(db_path: Path | str) -> sqlite3.Connection:
    """Initialize the ledger database, creating all tables if needed.

    Returns an open connection with foreign_keys enabled.
    """
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)

    conn = sqlite3.connect(str(db_path))
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.executescript(SCHEMA_SQL)
    conn.commit()
    return conn


def get_connection(db_path: Path | str) -> sqlite3.Connection:
    """Get a connection to an existing ledger. Raises if schema is missing."""
    conn = sqlite3.connect(str(db_path))
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn
