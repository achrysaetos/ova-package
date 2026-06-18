"""`ova contract "<intent>"` and `ova contract approve <id>` — contract CLI commands.

Converts a vague intent into a structured outcome Contract, persists it to the
ledger, and renders it for review. Supports `--template` (no LLM), `--approve`
(auto-approve the draft), `--json` (machine-readable output), and
`--dry-run-llm` (preview what would be sent to the LLM without sending it).

`ova contract approve <id>` (PRD §11) approves a draft contract; the older
top-level `ova approve <id>` is kept as an alias.

Exit codes:
    0 on success
    1 on LLM failure (suggests --template)
    2 on schema validation failure
"""

from __future__ import annotations

import json
from pathlib import Path

import tomllib
import typer
from rich.console import Console

from ova.config import Config, load_config
from ova.contract.compiler import ContractCompiler, _SYSTEM_PROMPT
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
    ctx: typer.Context,
    template: bool = typer.Option(
        False, "--template", help="Skip the LLM and emit a blank skeleton contract."
    ),
    dry_run_llm: bool = typer.Option(
        False,
        "--dry-run-llm",
        help="Show what would be sent to the LLM without making the call.",
    ),
    approve: bool = typer.Option(
        False, "--approve", help="Auto-approve the draft (skip human review)."
    ),
    json_output: bool = typer.Option(
        False, "--json", help="Output the contract as JSON."
    ),
) -> None:
    """Compile a vague intent into an explicit outcome contract.

    Also supports the PRD subcommand form `ova contract approve <id>` to
    approve a draft contract.
    """
    extra = list(ctx.args)
    # Subcommand-style invocation: `ova contract approve <id>` (PRD §11).
    if extra and extra[0] == "approve":
        rest = [a for a in extra[1:] if not a.startswith("--")]
        if not rest:
            console.print(
                "[red]Error:[/red] contract id required: `ova contract approve <id>`"
            )
            raise typer.Exit(code=1)
        _run_approve(rest[0])
        return
    # Default: treat the extra args as the intent string to compile.
    intent_parts = [a for a in extra if not a.startswith("--")]
    intent = " ".join(intent_parts).strip()
    if not intent:
        console.print(ctx.get_help())
        raise typer.Exit(code=0)
    _run_compile(intent, template, dry_run_llm, approve, json_output)


def _run_compile(
    intent: str,
    template: bool,
    dry_run_llm: bool,
    approve: bool,
    json_output: bool,
) -> None:
    """Compile a vague intent into a Contract, persist it, and render it."""
    root = Path.cwd()
    config = _load_config_safe(root)
    repo = _open_ledger(root)

    # Decide whether to use the LLM. local_only and unavailable gateways fall
    # back to template mode so the privacy guarantee is enforced without
    # constructing (or calling) an LLM client.
    use_template = template
    gateway: LLMGateway | None = None
    if not use_template:
        if config.policy.exfiltration_mode == "local_only":
            console.print(
                "[yellow]Warning:[/yellow] exfiltration_mode=local_only — "
                "falling back to template mode (no LLM call)."
            )
            use_template = True
        else:
            gateway = LLMGateway(config)
            if not gateway.is_available():
                console.print(
                    "[yellow]Warning:[/yellow] LLM not available "
                    "(no API key or template mode) — falling back to template mode."
                )
                gateway = None
                use_template = True

    compiler = ContractCompiler(config, gateway=None if use_template else gateway)

    repo_ctx = build_repo_context(root)
    past_contracts = _recent_contracts(repo, limit=5)

    # --dry-run-llm: preview the redacted payload that WOULD be sent, then exit
    # without creating a contract. In template mode there is no LLM call to
    # preview, so we announce that and proceed normally.
    if dry_run_llm:
        if use_template or gateway is None:
            console.print("No LLM call in template mode")
        else:
            user_payload = compiler._build_user_payload(intent, repo_ctx, past_contracts)
            preview = gateway.dry_run(_SYSTEM_PROMPT, user_payload)
            console.print("[bold]Dry-run preview[/bold] (no API call made):")
            console.print(f"  Provider:         {preview['provider']}")
            console.print(f"  Model:            {preview['model']}")
            console.print(f"  Estimated tokens: {preview['estimated_tokens']}")
            console.print("  Redacted system prompt:")
            console.print(preview["redacted_system"])
            console.print("  Redacted payload:")
            console.print(json.dumps(preview["redacted_payload"], indent=2))
            raise typer.Exit(code=0)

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
    except TimeoutError as exc:
        console.print(f"[red]Error:[/red] {exc}")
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


def _run_approve(contract_id: str) -> None:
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


def approve_command(
    contract_id: str = typer.Argument(..., help="The contract id to approve."),
) -> None:
    """Approve a draft contract (alias for `ova contract approve <id>`)."""
    _run_approve(contract_id)
