"""Core data models — shared vocabulary for all OVA modules.

Every enum and Pydantic model here is the single source of truth.
Subagents and all modules import from here; do not duplicate types.
"""

from __future__ import annotations

from enum import Enum
from pydantic import BaseModel, Field


# ── Enums ──────────────────────────────────────────────────────────────────

class EvidenceKind(str, Enum):
    test = "test"
    typecheck = "typecheck"
    lint = "lint"
    static = "static"
    build = "build"
    runtime = "runtime"
    trace = "trace"
    coderef = "coderef"
    git = "git"
    pr = "pr"
    issue = "issue"
    incident = "incident"
    assumption = "assumption"


class Criticality(str, Enum):
    critical = "critical"
    important = "important"
    nice_to_have = "nice_to_have"


class CriterionStatus(str, Enum):
    verified = "verified"
    partial = "partial"
    unverified = "unverified"
    failed = "failed"
    assumed = "assumed"


class InvariantStatus(str, Enum):
    held = "held"
    violated = "violated"
    unchecked = "unchecked"


class Verdict(str, Enum):
    ship = "ship"
    ship_with_assumptions = "ship_with_assumptions"
    block = "block"
    needs_info = "needs_info"


class ContractStatus(str, Enum):
    draft = "draft"
    approved = "approved"
    active = "active"
    superseded = "superseded"
    discarded = "discarded"


class EvidenceResult(str, Enum):
    pass_ = "pass"
    fail = "fail"
    partial = "partial"
    unknown = "unknown"


class ClaimStatus(str, Enum):
    asserted = "asserted"
    verified = "verified"
    refuted = "refuted"
    assumed = "assumed"


class InvariantRecordStatus(str, Enum):
    active = "active"
    violated = "violated"
    deprecated = "deprecated"


class AssumptionStatus(str, Enum):
    active = "active"
    expired = "expired"
    revoked = "revoked"


class FactType(str, Enum):
    code = "code"
    semantic = "semantic"


# ── Contract-related models ────────────────────────────────────────────────

class AcceptanceCriterion(BaseModel):
    id: str
    ordinal: int
    statement: str
    evidence_type_required: EvidenceKind | None = None
    criticality: Criticality = Criticality.critical


class InvariantRef(BaseModel):
    """A reference to an invariant from within a contract."""
    id: str
    statement: str
    scope: str | None = None
    source_uri: str


class LikelyRegression(BaseModel):
    id: str
    description: str
    source_uri: str


class Contract(BaseModel):
    id: str
    intent_raw: str
    goal: str
    acceptance_criteria: list[AcceptanceCriterion] = Field(default_factory=list)
    non_goals: list[str] = Field(default_factory=list)
    invariants: list[InvariantRef] = Field(default_factory=list)
    affected_surfaces: list[str] = Field(default_factory=list)
    likely_regressions: list[LikelyRegression] = Field(default_factory=list)
    required_evidence: list[EvidenceKind] = Field(default_factory=list)
    status: ContractStatus = ContractStatus.draft
    human_approved: bool = False
    human_approved_by: str | None = None
    human_approved_at: str | None = None
    created_at: str | None = None
    updated_at: str | None = None


# ── Evidence models ────────────────────────────────────────────────────────

class Evidence(BaseModel):
    id: str
    kind: EvidenceKind
    result: EvidenceResult
    payload: dict = Field(default_factory=dict)
    source_uri: str
    content_hash: str
    verifier_id: str
    created_at: str | None = None


class EvidenceRef(BaseModel):
    """A lightweight reference to evidence, used in receipts."""
    evidence_id: str
    kind: EvidenceKind
    result: str
    source_uri: str


# ── Claim models ───────────────────────────────────────────────────────────

class Claim(BaseModel):
    id: str
    contract_id: str | None = None
    outcome_id: str | None = None
    statement: str
    status: ClaimStatus = ClaimStatus.asserted
    confidence_low: float | None = None
    confidence_high: float | None = None
    source_uri: str | None = None
    evidence_ids: list[str] = Field(default_factory=list)
    created_at: str | None = None


# ── Invariant record (full DB record, not just a ref) ──────────────────────

class Invariant(BaseModel):
    id: str
    statement: str
    scope: str | None = None
    source_uri: str
    status: InvariantRecordStatus = InvariantRecordStatus.active
    last_verified_outcome_id: str | None = None
    created_at: str | None = None
    updated_at: str | None = None


# ── Assumption models ──────────────────────────────────────────────────────

class Assumption(BaseModel):
    id: str
    statement: str
    criterion_id: str | None = None
    invariant_id: str | None = None
    approved_by: str
    approved_at: str | None = None
    expires_at: str | None = None
    status: AssumptionStatus = AssumptionStatus.active


class AssumptionNeeded(BaseModel):
    criterion_id: str | None = None
    invariant_id: str | None = None
    statement: str


# ── Verified outcome ───────────────────────────────────────────────────────

class VerifiedOutcome(BaseModel):
    id: str
    contract_id: str
    diff_ref: str
    verdict: Verdict
    confidence_low: float
    confidence_high: float
    approver: str | None = None
    approved_at: str | None = None
    created_at: str | None = None


# ── Receipt models (output of ova verify) ──────────────────────────────────

class CriterionResult(BaseModel):
    criterion_id: str
    statement: str
    status: CriterionStatus
    evidence: list[EvidenceRef] = Field(default_factory=list)
    criticality: Criticality


class InvariantResult(BaseModel):
    invariant_id: str
    statement: str
    status: InvariantStatus
    evidence: list[EvidenceRef] = Field(default_factory=list)


class ScopeCheck(BaseModel):
    affected: list[str] = Field(default_factory=list)
    drifted: list[str] = Field(default_factory=list)


class Question(BaseModel):
    rank: int
    target: str
    decision_flipped: str
    prompt: str


class Receipt(BaseModel):
    outcome_id: str
    contract_id: str
    diff_ref: str
    verdict: Verdict
    criteria_results: list[CriterionResult] = Field(default_factory=list)
    invariant_results: list[InvariantResult] = Field(default_factory=list)
    scope_check: ScopeCheck = Field(default_factory=ScopeCheck)
    assumptions_needed: list[AssumptionNeeded] = Field(default_factory=list)
    confidence_low: float = 0.0
    confidence_high: float = 0.0
    biggest_gap: str = ""
    next_prompt: str | None = None


class CheckResult(BaseModel):
    biggest_gap: str
    next_prompt: str | None = None
    questions: list[Question] = Field(default_factory=list)
    scope_drift: list[str] = Field(default_factory=list)


# ── Memory models ──────────────────────────────────────────────────────────

class FactResult(BaseModel):
    statement: str
    source_uri: str
    fact_type: FactType
    last_seen: str


# ── Context models (passed to verifiers / compiler) ────────────────────────

class RepoContext(BaseModel):
    root: str
    language: str
    test_framework: str | None = None
    file_tree: list[str] = Field(default_factory=list)
    git_log: list[dict] = Field(default_factory=list)


class VerifyContext(BaseModel):
    repo_ctx: RepoContext
    contract: Contract
    diff_ref: str = "HEAD"
    diff_files: list[str] = Field(default_factory=list)
    criteria: list[AcceptanceCriterion] = Field(default_factory=list)
    invariants: list[InvariantRef] = Field(default_factory=list)
