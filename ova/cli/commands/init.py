"""`ova init` — set up OVA in the current repository.

Detects language / test framework, indexes the file tree and git log,
creates the `.ova/` directory, the SQLite ledger, and default config files.
"""

from __future__ import annotations

from pathlib import Path

import typer
from rich.console import Console

from ova.config import write_default_config
from ova.ledger.schema import init_db
from ova.ledger.repository import LedgerRepository
from ova.memory.sqlite_backend import SqliteMemoryBackend
from ova.memory.indexer import MemoryIndexer
from ova.repo.detect import (
    detect_language,
    detect_test_framework,
    get_file_tree,
    get_git_log,
    is_git_repo,
)

console = Console()


def init_command() -> None:
    """Initialize OVA in the current repository."""
    root = Path.cwd()

    if not is_git_repo(root):
        console.print(
            "[red]Error:[/red] not a git repository. "
            "Run `ova init` from inside a git repo."
        )
        raise typer.Exit(code=1)

    language = detect_language(root)
    test_framework = detect_test_framework(root, language)
    file_tree = get_file_tree(root)
    git_log = get_git_log(root)

    ova_dir = root / ".ova"
    ova_dir.mkdir(parents=True, exist_ok=True)

    db_path = ova_dir / "ledger.db"
    conn = init_db(db_path)

    write_default_config(ova_dir)

    repo = LedgerRepository(conn)
    backend = SqliteMemoryBackend(conn)
    indexer = MemoryIndexer(backend, repo)
    facts_count = indexer.index_all(root)
    conn.close()

    framework_label = test_framework if test_framework else "(none)"
    console.print()
    console.print("[green]OVA initialized.[/green]")
    console.print()
    console.print(f"Language:        [bold]{language}[/bold]")
    console.print(f"Test framework:  {framework_label}")
    console.print(f"Files indexed:   {len(file_tree)}")
    console.print(f"Git history:     {len(git_log)} commits")
    console.print(f"Memory facts:    {facts_count}")
    console.print()
