"""`ova ledger show` — ledger views CLI.

Renders contracts, outcomes, and recent-contract listings from the ledger.
Implemented as a Typer sub-app so the invocation is `ova ledger show [...]`.
"""

from __future__ import annotations

from pathlib import Path

import tomllib
import typer
from rich.console import Console

from ova.config import Config, load_config
from ova.ledger.repository import LedgerRepository
from ova.ledger.schema import get_connection, init_db

console = Console()
ledger_app = typer.Typer(no_args_is_help=True, help="Ledger views.")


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


def _recent_contracts(repo: LedgerRepository, limit: int = 10) -> list:
    rows = repo.conn.execute(
        "SELECT * FROM contracts ORDER BY created_at DESC LIMIT ?", (limit,)
    ).fetchall()
    return [repo._row_to_contract(r, repo.list_criteria(r["id"])) for r in rows]


def _find_outcome(repo: LedgerRepository, outcome_id: str):
    row = repo.conn.execute(
        "SELECT * FROM verified_outcomes WHERE id=?", (outcome_id,)
    ).fetchone()
    if row is None:
        return None
    return LedgerRepository._row_to_outcome(row)


def ledger_command(
    contract: str | None = None,
    outcome: str | None = None,
) -> None:
    """Show ledger data: a contract + its outcomes, a single outcome, or recent contracts."""
    root = Path.cwd()
    repo = _open_ledger(root)

    from ova.cli.render import render_ledger_view

    if contract is not None:
        data = repo.get_contract_with_outcomes(contract)
        if data["contract"] is None:
            console.print(f"[red]Error:[/red] contract not found: {contract}")
            raise typer.Exit(code=1)
        render_ledger_view(data, console=console)
        return

    if outcome is not None:
        found = _find_outcome(repo, outcome)
        if found is None:
            console.print(f"[red]Error:[/red] outcome not found: {outcome}")
            raise typer.Exit(code=1)
        render_ledger_view({"outcome": found}, console=console)
        return

    # No filters: list recent contracts.
    contracts = _recent_contracts(repo, limit=10)
    render_ledger_view({"contracts": contracts}, console=console)


@ledger_app.command("show")
def ledger_show(
    contract: str | None = typer.Option(
        None, "--contract", help="Show a contract and its linked outcomes."
    ),
    outcome: str | None = typer.Option(
        None, "--outcome", help="Show a specific verified outcome."
    ),
) -> None:
    """Show ledger data."""
    ledger_command(contract=contract, outcome=outcome)
