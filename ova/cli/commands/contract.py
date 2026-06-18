"""`ova contract "<intent>"` and `ova approve <id>` — contract CLI commands.

Converts a vague intent into a structured outcome Contract, persists it to the
ledger, and renders it for review. Supports `--template` (no LLM), `--approve`
(auto-approve the draft), and `--json` (machine-readable output).

Exit codes:
    0 on success
    1 on LLM failure (suggests --template)
    2 on schema validation failure
"""

from __future__ import annotations

from pathlib import Path

import tomllib
import typer
from rich.console import Console

from ova.config import Config, load_config
from ova.contract.compiler import ContractCompiler
from ova.ledger.repository import LedgerRepository
from ova.ledger.schema import get_connection, init_db
from ova.llm.gateway import LLMGateway
from ova.models import ContractStatus
from ova.repo.detect import build_repo_context

console = Console()


def _load_config_safe(repo_root: Path) -> Config:
    """Load .ova/config.toml, falling back to defaults if it is unparseable.

    ``write_default_config`` emits ``base_url = null`` which is not valid TOML;
    we tolerate that by falling back to a default ``Config`` (spec: "or defaults").
    """
    try:
        return load_config(repo_root)
    except tomllib.TOMLDecodeError:
        return Config(repo_root=repo_root, ova_dir=repo_root / ".ova")


def _open_ledger(repo_root: Path) -> LedgerRepository:
    """Open (or create) the ledger DB and return a repository."""
    config = _load_config_safe(repo_root)
    db_path = config.ledger_path
    if db_path.exists():
        conn = get_connection(db_path)
    else:
        conn = init_db(db_path)
    return LedgerRepository(conn)


def _recent_contracts(repo: LedgerRepository, limit: int = 5) -> list:
    """Return the most recent contracts from the ledger (for LLM context)."""
    rows = repo.conn.execute(
        "SELECT * FROM contracts ORDER BY created_at DESC LIMIT ?", (limit,)
    ).fetchall()
    return [repo._row_to_contract(r, repo.list_criteria(r["id"])) for r in rows]


def contract_command(
    intent: str = typer.Argument(..., help="The vague intent string to compile."),
    template: bool = typer.Option(
        False, "--template", help="Skip the LLM and emit a blank skeleton contract."
    ),
    approve: bool = typer.Option(
        False, "--approve", help="Auto-approve the draft (skip human review)."
    ),
    json_output: bool = typer.Option(
        False, "--json", help="Output the contract as JSON."
    ),
) -> None:
    """Compile a vague intent into an explicit outcome contract."""
    root = Path.cwd()
    config = _load_config_safe(root)
    repo = _open_ledger(root)

    if template:
        compiler = ContractCompiler(config, gateway=None)
    else:
        gateway = LLMGateway(config)
        compiler = ContractCompiler(config, gateway=gateway)

    repo_ctx = build_repo_context(root)
    past_contracts = _recent_contracts(repo, limit=5)

    try:
        contract = compiler.compile_to_ledger(intent, repo_ctx, repo, past_contracts)
    except ValueError as exc:
        msg = str(exc)
        console.print(f"[red]Error:[/red] {msg}")
        if "validation" in msg.lower():
            raise typer.Exit(code=2)
        console.print(
            "Try [bold]--template[/bold] to skip the LLM and emit a skeleton contract."
        )
        raise typer.Exit(code=1)

    if approve:
        repo.update_contract_status(contract.id, ContractStatus.approved, approved_by="cli")
        contract = repo.get_contract(contract.id)

    if json_output:
        typer.echo(contract.model_dump_json(indent=2))
        return

    from ova.cli.render import render_contract

    render_contract(contract, console=console)
    console.print()
    console.print(f"Contract id: [bold]{contract.id}[/bold]")


def approve_command(
    contract_id: str = typer.Argument(..., help="The contract id to approve."),
) -> None:
    """Approve a draft contract: set status='approved', human_approved=true."""
    root = Path.cwd()
    repo = _open_ledger(root)

    existing = repo.get_contract(contract_id)
    if existing is None:
        console.print(f"[red]Error:[/red] contract not found: {contract_id}")
        raise typer.Exit(code=1)

    repo.update_contract_status(contract_id, ContractStatus.approved, approved_by="cli")
    console.print(
        f"[green]Approved.[/green] Contract [bold]{contract_id}[/bold] "
        f"is now status=approved (human_approved=true, approved_by=cli)."
    )
