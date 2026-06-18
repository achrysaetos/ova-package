"""Shared test fixtures for OVA."""

from __future__ import annotations

import json
import sqlite3
import subprocess
from pathlib import Path
from typing import Iterator

import pytest

from ova.ledger.schema import init_db
from ova.models import (
    AcceptanceCriterion,
    Contract,
    ContractStatus,
    Criticality,
    EvidenceKind,
    InvariantRef,
    LikelyRegression,
)


@pytest.fixture
def tmp_ova_dir(tmp_path: Path) -> Path:
    """A temporary .ova/ directory."""
    ova_dir = tmp_path / ".ova"
    ova_dir.mkdir(parents=True, exist_ok=True)
    return ova_dir


@pytest.fixture
def tmp_ledger(tmp_ova_dir: Path) -> Iterator[sqlite3.Connection]:
    """A fresh ledger database with all tables created."""
    db_path = tmp_ova_dir / "ledger.db"
    conn = init_db(db_path)
    yield conn
    conn.close()


@pytest.fixture
def tmp_git_repo(tmp_path: Path) -> Path:
    """A temporary git repo with a couple of commits and some files."""
    repo = tmp_path / "repo"
    repo.mkdir()

    subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.email", "test@ova.dev"],
        cwd=repo,
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "config", "user.name", "Test"],
        cwd=repo,
        check=True,
        capture_output=True,
    )

    (repo / "README.md").write_text("# Test Repo\n")
    subprocess.run(["git", "add", "."], cwd=repo, check=True, capture_output=True)
    subprocess.run(
        ["git", "commit", "-m", "initial commit"],
        cwd=repo,
        check=True,
        capture_output=True,
    )

    (repo / "src").mkdir()
    (repo / "src" / "app.ts").write_text("export function main() {}\n")
    subprocess.run(["git", "add", "."], cwd=repo, check=True, capture_output=True)
    subprocess.run(
        ["git", "commit", "-m", "add app.ts"],
        cwd=repo,
        check=True,
        capture_output=True,
    )

    return repo


@pytest.fixture
def sample_contract_data() -> dict:
    """Raw dict for a sample contract, as would come from the contract compiler."""
    return {
        "id": "oc-test-001",
        "intent_raw": "make login throttle per-email not per-IP",
        "goal": "Replace IP-based login throttle with per-email throttle.",
        "acceptance_criteria": [
            {
                "id": "ac-test-001-1",
                "ordinal": 1,
                "statement": "Throttle key derives from email hash, not client IP",
                "evidence_type_required": "test",
                "criticality": "critical",
            },
            {
                "id": "ac-test-001-2",
                "ordinal": 2,
                "statement": "IPv6 addresses throttle correctly",
                "evidence_type_required": "test",
                "criticality": "critical",
            },
        ],
        "non_goals": ["Do not change password-rate policy"],
        "invariants": [
            {
                "id": "I-1",
                "statement": "/admin still requires auth",
                "scope": "src/admin",
                "source_uri": "src/admin/middleware.ts:12",
            },
        ],
        "affected_surfaces": ["src/auth/throttle.ts", "src/auth/login.ts"],
        "likely_regressions": [
            {
                "id": "R-1",
                "description": "billing path coupling (shared util)",
                "source_uri": "PR #123",
            }
        ],
        "required_evidence": ["typecheck", "build", "test"],
        "status": "draft",
        "human_approved": False,
    }


@pytest.fixture
def sample_contract(sample_contract_data: dict) -> Contract:
    """A sample Contract model instance."""
    return Contract.model_validate(sample_contract_data)
