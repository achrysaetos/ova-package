"""`ova verify --contract <id>` — run the full verifier suite and print a receipt.

Exit codes:
    0 if verdict is SHIP or SHIP_WITH_ASSUMPTIONS
    1 if verdict is BLOCK or NEEDS_INFO (including contract not found)
"""

from __future__ import annotations

from pathlib import Path

import tomllib
import typer
from rich.console import Console

from ova.config import Config, load_config
from ova.ledger.repository import LedgerRepository
from ova.ledger.schema import get_connection, init_db
from ova.models import Verdict
from ova.services.verify import VerifyService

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


def verify_command(
    contract: str = typer.Option(..., "--contract", help="Contract id (required)."),
    diff: str = typer.Option("HEAD", "--diff", help="Git ref to verify."),
    quick: bool = typer.Option(False, "--quick", help="Skip slow verifiers."),
    json_output: bool = typer.Option(False, "--json", help="Output receipt as JSON."),
) -> None:
    """Run full verification against the contract + diff and print a receipt."""
    root = Path.cwd()
    repo = _open_ledger(root)
    service = VerifyService(repo)

    receipt = service.verify(contract, repo_root=str(root), diff_ref=diff, quick=quick)

    if json_output:
        typer.echo(receipt.model_dump_json(indent=2))
    else:
        from ova.cli.render import render_receipt

        render_receipt(receipt, console=console)

    if receipt.verdict in (Verdict.ship, Verdict.ship_with_assumptions):
        return
    raise typer.Exit(code=1)
