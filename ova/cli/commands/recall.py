"""`ova recall` — query the memory layer for sourced facts.

Loads the ledger, opens a SqliteMemoryBackend against it, and renders matching
facts as a rich table. Every fact surfaced has a ``source_uri`` (law 4).
Exit code is always 0 (advisory, not a gate).
"""

from __future__ import annotations

from pathlib import Path

import tomllib
import typer
from rich.console import Console
from rich.table import Table

from ova.config import Config, load_config
from ova.ledger.schema import get_connection, init_db
from ova.memory.sqlite_backend import SqliteMemoryBackend

console = Console()


def _load_config_safe(repo_root: Path) -> Config:
    """Load .ova/config.toml, falling back to defaults if it is unparseable."""
    try:
        return load_config(repo_root)
    except tomllib.TOMLDecodeError:
        return Config(repo_root=repo_root, ova_dir=repo_root / ".ova")


def _open_backend(repo_root: Path) -> SqliteMemoryBackend:
    config = _load_config_safe(repo_root)
    db_path = config.ledger_path
    if db_path.exists():
        conn = get_connection(db_path)
    else:
        conn = init_db(db_path)
    return SqliteMemoryBackend(conn)


def _render_facts(facts, console: Console) -> None:
    table = Table(show_header=True, header_style="bold")
    table.add_column("Statement", no_wrap=False)
    table.add_column("Source", style="cyan")
    table.add_column("Type", style="magenta")
    table.add_column("Last seen")
    for fact in facts:
        table.add_row(
            fact.statement,
            fact.source_uri,
            fact.fact_type.value,
            fact.last_seen,
        )
    console.print(table)


def recall_command(
    query: str = typer.Argument(..., help="Search query for memory facts."),
    limit: int = typer.Option(10, "--limit", help="Max results to return."),
) -> None:
    """Recall sourced facts from memory."""
    root = Path.cwd()
    backend = _open_backend(root)
    try:
        facts = backend.recall(query, limit=limit)
        if not facts:
            console.print(
                "No facts found. Run [bold]ova init[/bold] to index the repo."
            )
            return
        _render_facts(facts, console)
    finally:
        backend.close()
