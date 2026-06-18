"""Diff-scope verifier — git diff vs contract.affected_surfaces.

Flags scope drift: any changed file not listed in `affected_surfaces` is
a drift. Applies to any git repo (can_run is always True).
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from ova.models import (
    Evidence,
    EvidenceKind,
    EvidenceResult,
    RepoContext,
    VerifyContext,
)

from ova.verifiers.base import VerifierPlugin, make_evidence


class DiffScopeVerifier(VerifierPlugin):
    id = "diff-scope"
    kind = EvidenceKind.coderef

    SOURCE_URI = "git:diff --name-only"

    def can_run(self, repo_ctx: RepoContext) -> bool:
        return True

    def run(self, ctx: VerifyContext) -> list[Evidence]:
        root = Path(ctx.repo_ctx.root)
        diff_ref = ctx.diff_ref
        try:
            proc = subprocess.run(
                ["git", "diff", "--name-only", diff_ref],
                cwd=root,
                capture_output=True,
                text=True,
                check=False,
            )
        except Exception as exc:
            return [
                make_evidence(
                    self.id,
                    self.kind,
                    EvidenceResult.unknown,
                    self.SOURCE_URI,
                    payload={"error": str(exc), "diff_ref": diff_ref},
                )
            ]

        if proc.returncode != 0:
            return [
                make_evidence(
                    self.id,
                    self.kind,
                    EvidenceResult.unknown,
                    self.SOURCE_URI,
                    payload={
                        "error": proc.stderr.strip() or "git diff failed",
                        "diff_ref": diff_ref,
                        "returncode": proc.returncode,
                    },
                )
            ]

        changed = [line for line in proc.stdout.splitlines() if line.strip()]
        affected = list(ctx.contract.affected_surfaces)
        drifted = [f for f in changed if f not in affected]
        result = EvidenceResult.pass_ if not drifted else EvidenceResult.fail
        return [
            make_evidence(
                self.id,
                self.kind,
                result,
                self.SOURCE_URI,
                payload={
                    "changed_files": changed,
                    "affected_surfaces": affected,
                    "drifted": drifted,
                    "diff_ref": diff_ref,
                },
            )
        ]
