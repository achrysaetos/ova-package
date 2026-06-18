"""OVA CLI — minimal Typer app.

Commands are registered as subagents implement them.
The app starts with just `init`; other commands are added incrementally.
"""

from __future__ import annotations

import typer

app = typer.Typer(
    name="ova",
    help="Outcome verifier agent — evidence compiler for AI-coded changes.",
    no_args_is_help=True,
)


@app.callback()
def _main() -> None:
    """OVA — evidence compiler for AI-coded changes."""
    pass


@app.command()
def version() -> None:
    """Print OVA version."""
    from ova import __version__

    typer.echo(f"ova {__version__}")


from ova.cli.commands.init import init_command
app.command(name="init")(init_command)

from ova.cli.commands.contract import contract_command, approve_command
from ova.cli.commands.verify import verify_command
from ova.cli.commands.check import check_command
from ova.cli.commands.ledger import ledger_app
from ova.cli.commands.memory import memory_app

# `ova contract "<intent>"` compiles an intent; `ova contract approve <id>`
# (PRD §11) approves a draft. allow_extra_args lets the free-form intent ride
# alongside the approve subcommand-style invocation.
app.command(
    name="contract",
    context_settings={"allow_extra_args": True, "ignore_unknown_options": True},
)(contract_command)
# Backward-compat alias for `ova contract approve <id>`.
app.command(name="approve")(approve_command)
app.command(name="verify")(verify_command)
app.command(name="check")(check_command)
app.add_typer(ledger_app, name="ledger")
app.add_typer(memory_app, name="memory")

from ova.cli.commands.recall import recall_command
app.command(name="recall")(recall_command)

mcp_app = typer.Typer(help="MCP server commands.")
app.add_typer(mcp_app, name="mcp")


@mcp_app.command()
def serve() -> None:
    """Start the OVA MCP server for agent integration."""
    from ova.mcp.server import run as run_mcp

    run_mcp()


if __name__ == "__main__":
    app()
