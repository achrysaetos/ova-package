"""Contract compiler — converts a vague intent string into a structured
outcome Contract.

Two modes:
  * **LLM mode** — when a gateway is supplied and ``config.llm.mode != "template"``.
    Builds a schema-instructed system prompt + a redacted user payload, calls
    the gateway, parses the JSON response into a Contract, validates it, and
    stamps a generated id / draft status.
  * **Template mode** — when no gateway is supplied or mode == "template".
    Emits a blank skeleton Contract (empty goal / criteria / invariants) with
    ``affected_surfaces`` seeded from the repo file tree. The true
    zero-dependency path: no LLM, no API key.

The gateway handles redaction; this module never reads file contents and never
puts them in the payload.
"""

from __future__ import annotations

import json
import time

from ova.config import Config
from ova.ledger.repository import LedgerRepository
from ova.llm.gateway import LLMGateway
from ova.models import (
    AcceptanceCriterion,
    Contract,
    ContractStatus,
    Criticality,
    EvidenceKind,
    InvariantRef,
    LikelyRegression,
    RepoContext,
)

# Max git-log entries forwarded to the LLM (spec: last 50 commits).
_MAX_GIT_LOG_ENTRIES = 50


def _new_contract_id() -> str:
    """Generate a unique contract id: ``oc-{timestamp_hex}``.

    Nanosecond resolution makes consecutive calls produce distinct ids without
    needing a random suffix.
    """
    return f"oc-{time.time_ns():x}"


def _top_level_surfaces(file_tree: list[str]) -> list[str]:
    """Sorted, de-duplicated top-level dirs/files from a file tree.

    ``["ova/contract/compiler.py", "README.md"]`` → ``["README.md", "ova"]``.
    Used to seed ``affected_surfaces`` in template mode.
    """
    top: set[str] = set()
    for path in file_tree:
        first = path.split("/", 1)[0]
        if first:
            top.add(first)
    return sorted(top)


def _strip_code_fences(text: str) -> str:
    """Strip a single wrapping ```json ... ``` (or ``` ... ```) fence, if present."""
    text = text.strip()
    if text.startswith("```"):
        nl = text.find("\n")
        if nl != -1:
            text = text[nl + 1 :]
        else:
            text = text[3:]
        trailing = text.rstrip()
        if trailing.endswith("```"):
            text = trailing[:-3]
    return text.strip()


_SYSTEM_PROMPT = """\
You are the OVA Contract Compiler. Convert a vague intent into an explicit, \
testable outcome contract. Output STRICT JSON ONLY — no prose, no markdown.

The JSON MUST match this schema:
{
  "goal": string,                          // one-sentence outcome the change must achieve
  "acceptance_criteria": [                  // AT LEAST ONE
    {
      "id": string,                         // optional — generated if omitted
      "ordinal": int,                       // 1-based order
      "statement": string,                  // observable, testable behavior
      "evidence_type_required": "test"|"typecheck"|"lint"|"static"|"build"|"runtime"|"trace"|"coderef"|"git"|"pr"|"issue"|"incident"|"assumption" | null,
      "criticality": "critical"|"important"|"nice_to_have"
    }
  ],
  "non_goals": [string],                    // explicit out-of-scope items
  "invariants": [                           // AT LEAST ONE — must still hold after the change
    {"id": string, "statement": string, "scope": string|null, "source_uri": string}
  ],
  "affected_surfaces": [string],            // AT LEAST ONE — file/dir paths the change touches
  "likely_regressions": [                   // coupling risks to watch
    {"id": string, "description": string, "source_uri": string}
  ],
  "required_evidence": ["test"|"typecheck"|... ]  // evidence kinds the verifier must collect
}

Rules:
- Be explicit about non-goals; they prevent scope creep.
- Every invariant must be something that must STILL hold after the change.
- List likely regressions: shared utils, billing/auth coupling, edge cases.
- required_evidence should include the evidence kinds needed to believe the outcome.

Example 1 — intent: "make login throttle per-email not per-IP"
{
  "goal": "Replace IP-based login throttle with per-email throttle.",
  "acceptance_criteria": [
    {"id":"ac-1","ordinal":1,"statement":"Throttle key derives from email hash, not client IP","evidence_type_required":"test","criticality":"critical"},
    {"id":"ac-2","ordinal":2,"statement":"IPv6 addresses throttle correctly","evidence_type_required":"test","criticality":"critical"}
  ],
  "non_goals": ["Do not change password-rate policy"],
  "invariants": [{"id":"I-1","statement":"/admin still requires auth","scope":"src/admin","source_uri":"src/admin/middleware.ts:12"}],
  "affected_surfaces": ["src/auth/throttle.ts","src/auth/login.ts"],
  "likely_regressions": [{"id":"R-1","description":"billing path coupling (shared util)","source_uri":"PR #123"}],
  "required_evidence": ["typecheck","build","test"]
}

Example 2 — intent: "add retry to the upstream checkout client"
{
  "goal": "Make the checkout client retry transient upstream failures with backoff.",
  "acceptance_criteria": [
    {"id":"ac-1","ordinal":1,"statement":"5xx responses retried up to 3 times with exponential backoff","evidence_type_required":"test","criticality":"critical"},
    {"id":"ac-2","ordinal":2,"statement":"4xx responses are not retried","evidence_type_required":"test","criticality":"critical"}
  ],
  "non_goals": ["Do not change timeout values"],
  "invariants": [{"id":"I-1","statement":"idempotency key still sent on every retry","scope":"src/checkout","source_uri":"src/checkout/client.ts:88"}],
  "affected_surfaces": ["src/checkout/client.ts"],
  "likely_regressions": [{"id":"R-1","description":"thundering herd on upstream recovery","source_uri":"src/checkout/client.ts"}],
  "required_evidence": ["test","runtime"]
}

Output JSON ONLY."""


class ContractCompiler:
    """Converts a vague intent string into a structured outcome Contract."""

    def __init__(self, config: Config, gateway: LLMGateway | None = None) -> None:
        self.config = config
        self.gateway = gateway

    # ── public API ───────────────────────────────────────────────────────────

    def compile(
        self,
        intent: str,
        repo_ctx: RepoContext,
        past_contracts: list[Contract] | None = None,
    ) -> Contract:
        """Compile an intent into a draft Contract.

        Uses template mode when no gateway is configured or
        ``config.llm.mode == "template"``; otherwise calls the LLM gateway.
        """
        if self.gateway is None or self.config.llm.mode == "template":
            return self._compile_template(intent, repo_ctx)
        return self._compile_llm(intent, repo_ctx, past_contracts or [])

    def compile_to_ledger(
        self,
        intent: str,
        repo_ctx: RepoContext,
        repo: LedgerRepository,
        past_contracts: list[Contract] | None = None,
    ) -> Contract:
        """Compile and persist the result to the ledger. Returns the persisted Contract."""
        contract = self.compile(intent, repo_ctx, past_contracts)
        return repo.create_contract(contract)

    def validate_contract(self, contract: Contract) -> list[str]:
        """Return a list of validation error strings (empty list = valid)."""
        errors: list[str] = []
        if not contract.goal.strip():
            errors.append("goal must be non-empty")
        if not contract.acceptance_criteria:
            errors.append("at least one acceptance criterion is required")
        if not contract.invariants:
            errors.append("at least one invariant ref is required")
        if not contract.affected_surfaces:
            errors.append("affected_surfaces must be populated")
        for i, crit in enumerate(contract.acceptance_criteria, start=1):
            if not crit.statement.strip():
                errors.append(f"criterion {i} has an empty statement")
            if crit.criticality is None:
                errors.append(f"criterion {i} has no criticality set")
        return errors

    # ── template mode ────────────────────────────────────────────────────────

    def _compile_template(self, intent: str, repo_ctx: RepoContext) -> Contract:
        return Contract(
            id=_new_contract_id(),
            intent_raw=intent,
            goal="",
            acceptance_criteria=[],
            non_goals=[],
            invariants=[],
            affected_surfaces=_top_level_surfaces(repo_ctx.file_tree),
            likely_regressions=[],
            required_evidence=[],
            status=ContractStatus.draft,
            human_approved=False,
        )

    # ── LLM mode ─────────────────────────────────────────────────────────────

    def _compile_llm(
        self,
        intent: str,
        repo_ctx: RepoContext,
        past_contracts: list[Contract],
    ) -> Contract:
        user_payload = self._build_user_payload(intent, repo_ctx, past_contracts)
        raw = self.gateway.call(_SYSTEM_PROMPT, user_payload)
        if not isinstance(raw, str):
            raise ValueError(
                "LLM gateway did not return a string response; use --template mode"
            )
        data = self._parse_llm_response(raw)
        contract = self._build_contract(intent, data)
        errors = self.validate_contract(contract)
        if errors:
            raise ValueError(
                "compiled contract failed validation: " + "; ".join(errors)
            )
        return contract

    def _build_user_payload(
        self,
        intent: str,
        repo_ctx: RepoContext,
        past_contracts: list[Contract],
    ) -> dict:
        git_log = [
            {
                "sha": c.get("sha"),
                "message": c.get("message"),
                "author": c.get("author"),
                "date": c.get("date"),
            }
            for c in repo_ctx.git_log[:_MAX_GIT_LOG_ENTRIES]
        ]
        return {
            "intent_raw": intent,
            "repo_context": {
                "language": repo_ctx.language,
                "test_framework": repo_ctx.test_framework,
                "file_tree": list(repo_ctx.file_tree),
                "git_log": git_log,
            },
            "past_contracts": [
                {
                    "goal": pc.goal,
                    "criteria": [c.statement for c in pc.acceptance_criteria],
                }
                for pc in past_contracts
            ],
        }

    def _parse_llm_response(self, raw: str) -> dict:
        text = _strip_code_fences(raw)
        try:
            data = json.loads(text)
        except json.JSONDecodeError as e:
            raise ValueError(
                f"LLM response was not parseable JSON ({e.msg}). "
                "Use --template mode for manual entry."
            ) from e
        if not isinstance(data, dict):
            raise ValueError(
                "LLM response parsed to a non-object JSON value. "
                "Use --template mode for manual entry."
            )
        return data

    def _build_contract(self, intent: str, data: dict) -> Contract:
        contract_id = _new_contract_id()
        criteria: list[AcceptanceCriterion] = []
        for i, crit in enumerate(data.get("acceptance_criteria", []), start=1):
            ordinal = crit.get("ordinal", i)
            cid = crit.get("id") or f"{contract_id}-{ordinal}"
            etr = crit.get("evidence_type_required")
            criteria.append(
                AcceptanceCriterion(
                    id=cid,
                    ordinal=ordinal,
                    statement=crit.get("statement", ""),
                    evidence_type_required=EvidenceKind(etr) if etr else None,
                    criticality=Criticality(crit.get("criticality", "critical")),
                )
            )
        invariants = [InvariantRef.model_validate(i) for i in data.get("invariants", [])]
        regressions = [
            LikelyRegression.model_validate(r) for r in data.get("likely_regressions", [])
        ]
        required = [EvidenceKind(e) for e in data.get("required_evidence", [])]
        return Contract(
            id=contract_id,
            intent_raw=intent,
            goal=data.get("goal", ""),
            acceptance_criteria=criteria,
            non_goals=list(data.get("non_goals", [])),
            invariants=invariants,
            affected_surfaces=list(data.get("affected_surfaces", [])),
            likely_regressions=regressions,
            required_evidence=required,
            status=ContractStatus.draft,
            human_approved=False,
        )
