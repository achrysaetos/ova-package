"""`ova memory init [--backend sqlite|graphiti]` — memory backend CLI (PRD §11).

For MVP, the SQLite memory backend is initialized as part of `ova init` (the
``memory_facts`` table lives in the ledger DB). This command confirms the
backend is ready and exposes the ``--backend`` switch for the future Graphiti
upgrade path.
"""

from __future__ import annotations

from pathlib import Path

import tomllib
import typer
from rich.console import Console

from ova.config import Config, load_config
from ova.ledger.schema import get_connection, init_db

console = Console()

memory_app = typer.Typer(no_args_is_help=True, help="Memory backend commands.")


def _load_config_safe(repo_root: Path) -> Config:
    """Load .ova/config.toml, falling back to defaults if it is unparseable."""
    try:
        return load_config(repo_root)
    except tomllib.TOMLDecodeError:
        return Config(repo_root=repo_root, ova_dir=repo_root / ".ova")


@memory_app.command()
def init(
    backend: str = typer.Option(
        "sqlite",
        "--backend",
        help="Memory backend to initialize: sqlite or graphiti.",
    ),
) -> None:
    """Initialize the memory backend.

    Exit codes (PRD §11): 0 on success, 1 on backend init failure.
    """
    root = Path.cwd()
    valid_backends = {"sqlite", "graphiti"}
    if backend not in valid_backends:
        console.print(
            f"[red]Error:[/red] unknown backend: {backend}. "
            f"Choose one of: {', '.join(sorted(valid_backends))}."
        )
        raise typer.Exit(code=1)

    if backend == "graphiti":
        # Graphiti (FalkorDB + Ollama) is the future temporal-memory upgrade.
        # Not yet implemented — fall back to sqlite so the command stays useful.
        console.print(
            "[yellow]Warning:[/yellow] graphiti backend not yet implemented — "
            "falling back to sqlite."
        )
        backend = "sqlite"

    # sqlite: the memory_facts table lives in the ledger DB, created by
    # `ova init`. Confirm it exists; create it if `ova init` was skipped.
    config = _load_config_safe(root)
    db_path = config.ledger_path
    if db_path.exists():
        conn = get_connection(db_path)
    else:
        conn = init_db(db_path)
    conn.close()

    console.print(f"Memory backend: [bold]{backend}[/bold]")
    console.print(f"[green]Initialized.[/green] Database: {db_path}")
