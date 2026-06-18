"""`ova check --contract <id>` — advisory during-work check.

Returns biggest gap, ranked questions, and scope drift. Always exits 0
(advisory, not a gate).
"""

from __future__ import annotations

from pathlib import Path

import tomllib
import typer
from rich.console import Console

from ova.config import Config, load_config
from ova.ledger.repository import LedgerRepository
from ova.ledger.schema import get_connection, init_db
from ova.services.check import CheckService

console = Console()


def _load_config_safe(repo_root: Path) -> Config:
    """Load .ova/config.toml, falling back to defaults if it is unparseable."""
    try:
        return load_config(repo_root)
    except tomllib.TOMLDecodeError:
        return Config(repo_root=repo_root, ova_dir=repo_root / ".ova")


def _open_ledger(repo_root: Path) -> LedgerRepository:
    config = _load_config_safe(repo_root)
    db_path = config.ledger_path
    if db_path.exists():
        conn = get_connection(db_path)
    else:
        conn = init_db(db_path)
    return LedgerRepository(conn)


def check_command(
    contract: str = typer.Option(..., "--contract", help="Contract id (required)."),
    diff: str = typer.Option("HEAD", "--diff", help="Git ref to check against."),
) -> None:
    """Check the current diff against a contract (advisory, exit 0 always)."""
    root = Path.cwd()
    repo = _open_ledger(root)
    service = CheckService(repo)

    result = service.check(contract, repo_root=str(root), diff_ref=diff)

    from ova.cli.render import render_check_result

    render_check_result(result, console=console)
