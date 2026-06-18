"""Tests for the `ova memory init` CLI command (PRD §11, Fix 7b)."""

from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from ova.cli.app import app


@pytest.fixture
def runner() -> CliRunner:
    return CliRunner()


@pytest.fixture
def ova_repo(
    tmp_git_repo: Path, runner: CliRunner, monkeypatch: pytest.MonkeyPatch
) -> Path:
    """A git repo with `ova init` already run in cwd."""
    monkeypatch.chdir(tmp_git_repo)
    result = runner.invoke(app, ["init"])
    assert result.exit_code == 0, result.output
    return tmp_git_repo


# ── registration ────────────────────────────────────────────────────────────


def test_memory_command_is_registered(runner: CliRunner) -> None:
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0, result.output
    assert "memory" in result.output.lower()


def test_memory_init_subcommand_is_registered(runner: CliRunner) -> None:
    result = runner.invoke(app, ["memory", "--help"])
    assert result.exit_code == 0, result.output
    assert "init" in result.output.lower()


# ── sqlite backend (default) ────────────────────────────────────────────────


def test_memory_init_default_backend_exit_0(ova_repo: Path, runner: CliRunner) -> None:
    result = runner.invoke(app, ["memory", "init"])
    assert result.exit_code == 0, result.output
    assert "sqlite" in result.output.lower()


def test_memory_init_sqlite_backend_explicit(ova_repo: Path, runner: CliRunner) -> None:
    result = runner.invoke(app, ["memory", "init", "--backend", "sqlite"])
    assert result.exit_code == 0, result.output
    assert "sqlite" in result.output.lower()


def test_memory_init_sqlite_confirms_already_initialized(
    ova_repo: Path, runner: CliRunner
) -> None:
    """`ova init` already created the SQLite memory tables; `ova memory init` confirms."""
    result = runner.invoke(app, ["memory", "init", "--backend", "sqlite"])
    assert result.exit_code == 0, result.output
    # The ledger db exists from `ova init`.
    assert (ova_repo / ".ova" / "ledger.db").exists()


# ── graphiti backend (not yet implemented → sqlite fallback) ────────────────


def test_memory_init_graphiti_falls_back_to_sqlite(
    ova_repo: Path, runner: CliRunner
) -> None:
    result = runner.invoke(app, ["memory", "init", "--backend", "graphiti"])
    assert result.exit_code == 0, result.output
    # graphiti not yet implemented → sqlite fallback is announced.
    assert "sqlite" in result.output.lower()


# ── unknown backend ─────────────────────────────────────────────────────────


def test_memory_init_unknown_backend_exit_1(ova_repo: Path, runner: CliRunner) -> None:
    result = runner.invoke(app, ["memory", "init", "--backend", "redis"])
    assert result.exit_code == 1, result.output


# ── exit code is always 0 for known backends ────────────────────────────────


def test_memory_init_exit_code_zero_for_known_backends(
    ova_repo: Path, runner: CliRunner
) -> None:
    r1 = runner.invoke(app, ["memory", "init", "--backend", "sqlite"])
    r2 = runner.invoke(app, ["memory", "init", "--backend", "graphiti"])
    assert r1.exit_code == 0, r1.output
    assert r2.exit_code == 0, r2.output
