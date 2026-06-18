"""Tests for the `ova init` CLI command."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from typer.testing import CliRunner

from ova.cli.app import app

EXPECTED_TABLES = {
    "contracts",
    "acceptance_criteria",
    "invariants",
    "evidence",
    "claims",
    "claim_evidence",
    "verified_outcomes",
    "assumptions",
    "memory_facts",
    "memory_edges",
    "source_index",
}


@pytest.fixture
def runner() -> CliRunner:
    return CliRunner()


def test_init_creates_ova_dir(
    tmp_git_repo: Path, runner: CliRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_git_repo)
    result = runner.invoke(app, ["init"])
    assert result.exit_code == 0, result.output
    assert (tmp_git_repo / ".ova").is_dir()


def test_init_creates_ledger_db_with_tables(
    tmp_git_repo: Path, runner: CliRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_git_repo)
    result = runner.invoke(app, ["init"])
    assert result.exit_code == 0, result.output

    db_path = tmp_git_repo / ".ova" / "ledger.db"
    assert db_path.is_file()
    conn = sqlite3.connect(str(db_path))
    try:
        rows = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall()
        tables = {r[0] for r in rows}
        assert EXPECTED_TABLES.issubset(tables)
    finally:
        conn.close()


def test_init_creates_config_and_policy(
    tmp_git_repo: Path, runner: CliRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_git_repo)
    result = runner.invoke(app, ["init"])
    assert result.exit_code == 0, result.output
    assert (tmp_git_repo / ".ova" / "config.toml").is_file()
    assert (tmp_git_repo / ".ova" / "policy.toml").is_file()


def test_init_prints_language_and_file_count(
    tmp_git_repo: Path, runner: CliRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_git_repo)
    # Add a language marker so we can assert a concrete language name.
    (tmp_git_repo / "tsconfig.json").write_text("{}")
    (tmp_git_repo / "package.json").write_text('{"devDependencies": {"jest": "^29"}}')
    result = runner.invoke(app, ["init"])
    assert result.exit_code == 0, result.output
    out = result.output
    assert "typescript" in out.lower()
    assert "jest" in out.lower()
    # tmp_git_repo has README.md + src/app.ts tracked → 2 files
    assert "2" in out


def test_init_fails_non_git(
    tmp_path: Path, runner: CliRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    result = runner.invoke(app, ["init"])
    assert result.exit_code == 1
    # No .ova directory should be created on failure.
    assert not (tmp_path / ".ova").exists()


def test_init_prints_git_history_depth(
    tmp_git_repo: Path, runner: CliRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_git_repo)
    result = runner.invoke(app, ["init"])
    assert result.exit_code == 0, result.output
    # tmp_git_repo has 2 commits; summary should mention commit count.
    assert "commit" in result.output.lower()
    assert "2" in result.output
