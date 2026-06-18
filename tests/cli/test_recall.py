"""Tests for the `ova recall` CLI command."""

from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from ova.cli.app import app
from ova.memory.sqlite_backend import SqliteMemoryBackend
from ova.ledger.schema import get_connection
from ova.models import FactType


@pytest.fixture
def runner() -> CliRunner:
    return CliRunner()


@pytest.fixture
def ova_repo(tmp_git_repo: Path, runner: CliRunner, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(tmp_git_repo)
    result = runner.invoke(app, ["init"])
    assert result.exit_code == 0, result.output
    return tmp_git_repo


def _seed_fact(repo_path: Path, statement: str, source_uri: str, fact_type: FactType = FactType.code) -> str:
    db = repo_path / ".ova" / "ledger.db"
    conn = get_connection(db)
    try:
        backend = SqliteMemoryBackend(conn)
        fact_id = backend.store_fact(statement, source_uri, fact_type)
        return fact_id
    finally:
        conn.close()


# ── recall with matching facts ─────────────────────────────────────────────────


def test_recall_returns_matching_facts(
    ova_repo: Path, runner: CliRunner
) -> None:
    _seed_fact(ova_repo, "login throttle is per-email", "src/auth/throttle.ts")
    _seed_fact(ova_repo, "totally unrelated fact about docs", "docs/README.md")
    result = runner.invoke(app, ["recall", "throttle"])
    assert result.exit_code == 0, result.output
    assert "throttle" in result.output.lower()
    assert "src/auth/throttle.ts" in result.output


def test_recall_renders_table_with_columns(
    ova_repo: Path, runner: CliRunner
) -> None:
    _seed_fact(ova_repo, "per-email throttle", "src/auth/throttle.ts")
    result = runner.invoke(app, ["recall", "throttle"])
    assert result.exit_code == 0, result.output
    out = result.output.lower()
    # the table should surface the key FactResult fields
    assert "statement" in out
    assert "source" in out
    assert "type" in out


def test_recall_respects_limit(
    ova_repo: Path, runner: CliRunner
) -> None:
    for i in range(5):
        _seed_fact(ova_repo, f"throttle fact {i}", f"src/throttle{i}.ts")
    result = runner.invoke(app, ["recall", "throttle", "--limit", "3"])
    assert result.exit_code == 0, result.output
    # exactly 3 rows of throttle facts (count "throttle fact" occurrences in body,
    # excluding any header / hint text)
    assert result.output.count("throttle fact") == 3


# ── recall with no matches ──────────────────────────────────────────────────────


def test_recall_no_results_prints_hint(
    ova_repo: Path, runner: CliRunner
) -> None:
    _seed_fact(ova_repo, "some fact", "src/x.ts")
    result = runner.invoke(app, ["recall", "nonexistent"])
    assert result.exit_code == 0, result.output
    assert "no facts found" in result.output.lower()
    assert "ova init" in result.output.lower()


def test_recall_empty_memory_prints_hint(
    ova_repo: Path, runner: CliRunner
) -> None:
    result = runner.invoke(app, ["recall", "anything"])
    assert result.exit_code == 0, result.output
    assert "no facts found" in result.output.lower()


# ── exit code ───────────────────────────────────────────────────────────────────


def test_recall_exit_code_always_zero(
    ova_repo: Path, runner: CliRunner
) -> None:
    _seed_fact(ova_repo, "throttle fact", "src/auth/throttle.ts")
    # with a match
    r1 = runner.invoke(app, ["recall", "throttle"])
    assert r1.exit_code == 0
    # without a match
    r2 = runner.invoke(app, ["recall", "nothing-matches"])
    assert r2.exit_code == 0


# ── command registered on app ───────────────────────────────────────────────────


def test_recall_command_is_registered(runner: CliRunner) -> None:
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0, result.output
    assert "recall" in result.output.lower()
