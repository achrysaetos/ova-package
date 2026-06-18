"""VerifierPlugin protocol + shared helpers.

All verifiers implement the `VerifierPlugin` interface defined in PRD
Appendix E. `make_evidence` is the single factory for Evidence items so
that id / content_hash / created_at are generated consistently.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from abc import ABC, abstractmethod
from datetime import datetime, timezone

from ova.models import Evidence, EvidenceKind, EvidenceResult, RepoContext, VerifyContext


def make_evidence(
    verifier_id: str,
    kind: EvidenceKind,
    result: EvidenceResult,
    source_uri: str,
    payload: dict | None = None,
) -> Evidence:
    """Build an Evidence item with a generated id, content_hash, and timestamp."""
    payload = dict(payload) if payload else {}
    return Evidence(
        id=f"ev-{uuid.uuid4().hex[:12]}",
        kind=kind,
        result=result,
        payload=payload,
        source_uri=source_uri,
        content_hash=_content_hash(verifier_id, kind, result, source_uri, payload),
        verifier_id=verifier_id,
        created_at=datetime.now(timezone.utc).isoformat(),
    )


def _content_hash(
    verifier_id: str,
    kind: EvidenceKind,
    result: EvidenceResult,
    source_uri: str,
    payload: dict,
) -> str:
    """Stable SHA-256 over the semantically-meaningful evidence fields."""
    h = hashlib.sha256()
    h.update(verifier_id.encode("utf-8"))
    h.update(b"\x1f")
    h.update(kind.value.encode("utf-8"))
    h.update(b"\x1f")
    h.update(result.value.encode("utf-8"))
    h.update(b"\x1f")
    h.update(source_uri.encode("utf-8"))
    h.update(b"\x1f")
    h.update(
        json.dumps(payload, sort_keys=True, default=str).encode("utf-8")
    )
    return h.hexdigest()


class VerifierPlugin(ABC):
    """Abstract base for all verifier plugins.

    Concrete plugins set the `id` and `kind` class attributes and implement
    `can_run` (does this verifier apply to the repo?) and `run` (execute it).
    `run` must never raise — on failure, return Evidence with
    `result=EvidenceResult.unknown`.
    """

    id: str
    kind: EvidenceKind

    @abstractmethod
    def can_run(self, repo_ctx: RepoContext) -> bool:
        """Return True if this verifier applies to the repo."""
        ...

    @abstractmethod
    def run(self, ctx: VerifyContext) -> list[Evidence]:
        """Execute the verifier. Never raises."""
        ...
