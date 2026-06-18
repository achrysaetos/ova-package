"""Build verifier — npm run build / cargo build / go build."""

from __future__ import annotations

import json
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


def _has_build_script(root: Path) -> bool:
    pkg = root / "package.json"
    if not pkg.exists():
        return False
    try:
        with open(pkg, encoding="utf-8") as f:
            data = json.load(f)
    except (json.JSONDecodeError, OSError):
        return False
    scripts = data.get("scripts", {}) if isinstance(data, dict) else {}
    return isinstance(scripts, dict) and "build" in scripts


class BuildVerifier(VerifierPlugin):
    id = "build"
    kind = EvidenceKind.build

    def _config(self, root: Path) -> tuple[str, list[str]] | None:
        if _has_build_script(root):
            return "command:npm run build", ["npm", "run", "build"]
        if (root / "Cargo.toml").exists():
            return "command:cargo build", ["cargo", "build"]
        if (root / "go.mod").exists():
            return "command:go build ./...", ["go", "build", "./..."]
        return None

    def can_run(self, repo_ctx: RepoContext) -> bool:
        return self._config(Path(repo_ctx.root)) is not None

    def run(self, ctx: VerifyContext) -> list[Evidence]:
        root = Path(ctx.repo_ctx.root)
        cfg = self._config(root)
        if cfg is None:
            return []
        source_uri, cmd = cfg
        try:
            proc = subprocess.run(
                cmd,
                cwd=root,
                capture_output=True,
                text=True,
                check=False,
                timeout=120,
            )
        except subprocess.TimeoutExpired:
            return [
                make_evidence(
                    self.id,
                    self.kind,
                    EvidenceResult.unknown,
                    source_uri,
                    payload={"error": "timeout after 120s", "command": cmd},
                )
            ]
        except Exception as exc:
            return [
                make_evidence(
                    self.id,
                    self.kind,
                    EvidenceResult.unknown,
                    source_uri,
                    payload={"error": str(exc), "command": cmd},
                )
            ]
        result = EvidenceResult.pass_ if proc.returncode == 0 else EvidenceResult.fail
        return [
            make_evidence(
                self.id,
                self.kind,
                result,
                source_uri,
                payload={
                    "command": cmd,
                    "returncode": proc.returncode,
                    "stdout": proc.stdout,
                    "stderr": proc.stderr,
                },
            )
        ]
