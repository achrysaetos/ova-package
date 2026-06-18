# OVA — Outcome Verifier Agent

**An evidence compiler for AI-coded changes.**

OVA converts a developer's vague intent into an explicit outcome contract *before* code is written, then compiles a sourced evidence receipt *after* the change. It doesn't write code. It doesn't review prose. It answers one question nobody currently owns: **did this change achieve the intended outcome, and what is the proof?**

```
vague prompt → outcome contract → AI agent changes code → verifier maps evidence to contract → receipt
```

## Why

Normal CI tells you whether commands passed. OVA tells you whether the intended outcome was achieved, what evidence proves it, what regressions it verified, and what bottleneck information is missing.

The generation bottleneck is gone. The new bottleneck is knowing whether the code did what you meant — and what proves it.

## Product laws

These are hard rules enforced in code:

1. **Verifier never writes fixes.** Read-only on code, forever.
2. **No evidence means unknown, not pass.** UNVERIFIED is not green.
3. **Critical unverified criteria block by default.** BLOCK is the default; a human must approve an assumption to flip it.
4. **Every memory fact needs a source.** No `source_uri`, no fact.
5. **Deterministic and LLM-extracted facts stay separate.** Code facts from Tree-sitter/SCIP; semantic facts from memory adapters.
6. **Per-criterion evidence is primary; aggregate confidence is secondary.** Never lead with a single number.
7. **Intent is explicit and pre-code, never inferred from the diff.** This is the wedge against Greptile/CodeRabbit.

## Quick start

### Prerequisites

- Python 3.11+ (3.12 recommended)
- [uv](https://docs.astral.sh/uv/) (recommended) or pip
- A git repository (OVA runs locally; no server required)

### Install

```bash
# Clone this repo
git clone <repo-url> ova-package
cd ova-package

# Create a virtual environment and install
uv venv --python 3.12 .venv
source .venv/bin/activate
uv pip install -e ".[dev,mcp]"
```

Without uv:

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev,mcp]"
```

### Verify the install

```bash
ova version          # should print: ova 0.1.0
pytest tests/ -v     # should print: 468 passed
```

## Manual testing walkthrough

This walkthrough exercises the full OVA flow against a real git repo. Run it in a terminal where you can see rich-formatted output.

### Step 1: Create a test repo

```bash
mkdir ~/ova-test && cd ~/ova-test
git init
git config user.email "test@example.com"
git config user.name "Test"

echo "# Test Repo" > README.md
mkdir src
echo 'export function throttle(key: string): boolean { return true; }' > src/throttle.ts
git add .
git commit -m "initial commit"
```

### Step 2: Initialize OVA

```bash
ova init
```

Expected output:

```
OVA initialized.

Language:        typescript
Test framework:  (none)
Files indexed:   2
Git history:     1 commits
Memory facts:    10
```

This creates a `.ova/` directory containing:
- `ledger.db` — SQLite evidence ledger (append-only)
- `config.toml` — LLM provider settings
- `policy.toml` — exfiltration / redaction policy

### Step 3: Create an outcome contract (template mode — no LLM needed)

```bash
ova contract --template "make login throttle per-email not per-IP"
```

This produces a blank skeleton contract. Note the contract ID from the output (e.g., `oc-18ba0e0df9ad2c20`).

For LLM-powered contract generation (requires `ANTHROPIC_API_KEY` or `OPENAI_API_KEY`):

```bash
export ANTHROPIC_API_KEY=sk-ant-...
ova contract "make login throttle per-email not per-IP"
```

To see what would be sent to the LLM without making the call:

```bash
ova contract "make login throttle per-email not per-IP" --dry-run-llm
```

### Step 4: Create a proper contract with criteria

Template contracts have empty criteria. To test the full verify flow, create a contract with real acceptance criteria using the Python API:

```bash
python3 -c "
from ova.ledger.schema import get_connection
from ova.ledger.repository import LedgerRepository
from ova.models import *

conn = get_connection('.ova/ledger.db')
repo = LedgerRepository(conn)

contract = Contract(
    id='oc-demo-001',
    intent_raw='make login throttle per-email not per-IP',
    goal='Replace IP-based login throttle with per-email throttle',
    acceptance_criteria=[
        AcceptanceCriterion(
            id='ac-1', ordinal=1,
            statement='Throttle key derives from email hash, not client IP',
            evidence_type_required=EvidenceKind.test,
            criticality=Criticality.critical,
        ),
        AcceptanceCriterion(
            id='ac-2', ordinal=2,
            statement='IPv6 addresses throttle correctly',
            evidence_type_required=EvidenceKind.test,
            criticality=Criticality.critical,
        ),
    ],
    non_goals=['Do not change password-rate policy'],
    invariants=[
        InvariantRef(id='I-1', statement='/admin still requires auth', source_uri='src/throttle.ts'),
    ],
    affected_surfaces=['src/throttle.ts'],
    status=ContractStatus.draft,
)
repo.create_contract(contract)
repo.update_contract_status('oc-demo-001', ContractStatus.approved, approved_by='demo')
print('Created and approved: oc-demo-001')
conn.close()
"
```

### Step 5: Approve the contract

```bash
ova contract approve oc-demo-001
# or equivalently:
ova approve oc-demo-001
```

### Step 6: Run verification

```bash
ova verify --contract oc-demo-001
```

Since there are no tests, both criteria will be UNVERIFIED and the verdict will be **BLOCK**:

```
Outcome vo-xxxxxxxx for contract oc-demo-001  (diff: HEAD)
Verdict: BLOCK   confidence: 0.00–0.00

Acceptance criteria
  [UNVERIFIED]  ac-1: Throttle key derives from email hash, not client IP  ev: none
  [UNVERIFIED]  ac-2: IPv6 addresses throttle correctly                     ev: none

Invariants
  [UNCHECKED]   I-1: /admin still requires auth                             ev: none

Biggest gap: no evidence for criterion ac-1: Throttle key derives from email hash...
Next prompt: Before shipping: no evidence for criterion ac-1...
```

Exit code is `1` for BLOCK. This is law 3 in action: **critical unverified criteria block by default.**

### Step 7: Check what evidence is missing (advisory)

```bash
ova check --contract oc-demo-001
```

This produces ranked questions — the smallest missing information that would change the outcome:

```
Biggest gap: no evidence for criterion ac-1: Throttle key derives from email hash...
Next prompt: Before I verify: what test or check would prove "Throttle key derives...

Questions
  1. Before I verify: what test or check would prove "Throttle key derives from email hash...
     -> flips criterion ac-1 from UNVERIFIED to VERIFIED
  2. Before I verify: what test or check would prove "IPv6 addresses throttle correctly...
     -> flips criterion ac-2 from UNVERIFIED to VERIFIED
```

`ova check` is advisory (exit 0 always) and **does not write to the ledger**.

### Step 8: Approve an assumption to flip BLOCK → SHIP_WITH_ASSUMPTIONS

```bash
python3 -c "
from ova.ledger.schema import get_connection
from ova.ledger.repository import LedgerRepository
from ova.models import *

conn = get_connection('.ova/ledger.db')
repo = LedgerRepository(conn)

repo.create_assumption(Assumption(
    id='as-1',
    statement='Assume: Throttle key derives from email hash, not client IP',
    criterion_id='ac-1',
    approved_by='demo',
    status=AssumptionStatus.active,
))
repo.create_assumption(Assumption(
    id='as-2',
    statement='Assume: IPv6 addresses throttle correctly',
    criterion_id='ac-2',
    approved_by='demo',
    status=AssumptionStatus.active,
))
print('Assumptions created')
conn.close()
"

ova verify --contract oc-demo-001
```

Now the verdict flips to **SHIP_WITH_ASSUMPTIONS** (exit 0):

```
Verdict: SHIP WITH ASSUMPTIONS   confidence: 0.00–0.10

Acceptance criteria
  [ASSUMED]  ac-1: Throttle key derives from email hash...  ev: none (assumption)
  [ASSUMED]  ac-2: IPv6 addresses throttle correctly         ev: none (assumption)
```

### Step 9: View the ledger

```bash
ova ledger show --contract oc-demo-001
```

Shows the contract, its criteria, invariants, and all verified outcomes (append-only history).

### Step 10: Query memory

```bash
ova recall "throttle"
```

Returns sourced facts from the local memory index (git history, file tree, past contracts). Every fact has a `source_uri`.

### Step 11: JSON output (for scripting / CI)

```bash
ova verify --contract oc-demo-001 --json | python3 -m json.tool
```

### Step 12: MCP server (for agent integration)

Start the MCP server so AI coding agents can call OVA:

```bash
ova mcp serve
```

This exposes four MCP tools: `build_contract`, `check`, `verify`, `recall`. Configure your agent (Claude Code, OpenCode, Cursor) to connect to the OVA MCP server.

## Running the test suite

```bash
source .venv/bin/activate
pytest tests/ -v
```

Expected: **468 passed in ~28s**.

### Test structure

```
tests/
├── conftest.py              # Shared fixtures: tmp_ledger, tmp_git_repo, sample_contract
├── ledger/                  # Ledger repository (43 tests)
├── llm/                     # Redactor + LLM gateway (50 tests)
├── repo/                    # Language/framework detection (31 tests)
├── contract/                # Contract compiler (30 tests)
├── verifiers/               # Verifier runner + 5 plugins (58 tests)
├── scoring/                 # Verdict state machine + scorer (60 tests)
├── services/                # VerifyService + CheckService orchestration (18 tests)
├── cli/                     # CLI commands: init, contract, verify, check, ledger, recall, memory (62 tests)
├── mcp/                     # MCP server tools (28 tests)
├── memory/                  # Memory backend + indexer (28 tests)
└── integration/             # End-to-end + product law enforcement (15 tests)
```

### Run a specific test category

```bash
pytest tests/scoring/ -v          # verdict logic
pytest tests/integration/ -v      # end-to-end flows
pytest tests/ -k "law" -v         # product law enforcement tests
pytest tests/ -k "append_only" -v # append-only trigger tests
```

## Architecture

```
ova-core (owned — the product):
  models.py              Shared Pydantic models + enums
  config.py              Config + privacy policy loading
  ledger/                SQLite schema (append-only triggers) + repository
  contract/              Contract compiler (LLM + template fallback)
  verifiers/             Plugin system + 5 built-ins: typecheck, build, lint, unit-test, diff-scope
  scoring/               Verdict state machine + evidence weights + confidence range
  services/              VerifyService + CheckService (orchestration)
  llm/                   Redactor + LLMGateway (security chokepoint before every LLM call)
  repo/                  Language/framework/file-tree/git-log detection
  cli/                   9 commands + receipt renderer (rich)
  mcp/                   FastMCP server (4 tools for agent integration)

ova-memory (owned — local fallback):
  memory/                MemoryBackend ABC + SqliteMemoryBackend + MemoryIndexer

ova-adapters (optional — opt-in):
  [graphiti]             Graphiti temporal memory adapter (install: pip install ova[graphiti])
  [code-index]           Tree-sitter / SCIP code index (install: pip install ova[code-index])
```

### Trust boundary

The split between core and adapters is a trust boundary, not just packaging:

- **Core** (ledger, verifier, receipt): deterministic, auditable, no LLM in the verification path. A receipt is reproducible from diff + contract + repo state.
- **Memory adapters** (Graphiti): LLM-mediated, probabilistic. Useful for recall and suggestion, never for proof.

Memory informs the contract compiler's suggestions. Only the ledger and verifiers determine the verdict.

## CLI reference

| Command | Description | Exit code |
|---|---|---|
| `ova init` | Initialize OVA in the current repo | 0 on success, 1 if not a git repo |
| `ova contract "<intent>"` | Compile a vague intent into an outcome contract | 0 on success, 1 on LLM failure, 2 on validation failure |
| `ova contract --template "<intent>"` | Blank skeleton contract (no LLM) | 0 |
| `ova contract --dry-run-llm "<intent>"` | Show what would be sent to LLM | 0 |
| `ova contract approve <id>` | Approve a draft contract | 0, 1 if not found |
| `ova approve <id>` | Alias for `ova contract approve <id>` | 0, 1 if not found |
| `ova verify --contract <id>` | Run verification, produce receipt | 0 for SHIP/SHIP_WITH_ASSUMPTIONS, 1 for BLOCK/NEEDS_INFO |
| `ova verify --contract <id> --json` | Receipt as JSON | same |
| `ova verify --contract <id> --quick` | Skip slow verifiers (build, tests) | same |
| `ova check --contract <id>` | Prompt-bottleneck detector (advisory) | 0 always |
| `ova recall "<query>"` | Query sourced facts from memory | 0 always |
| `ova ledger show` | List recent contracts | 0 |
| `ova ledger show --contract <id>` | Show contract + outcomes | 0, 1 if not found |
| `ova memory init` | Initialize memory backend | 0 |
| `ova mcp serve` | Start MCP server for agent integration | runs until interrupted |
| `ova version` | Print version | 0 |

## Configuration

### `.ova/config.toml`

```toml
[llm]
mode = "llm"              # "llm" (default, requires API key) | "local" (Ollama) | "template" (no LLM)
provider = "anthropic"    # "anthropic" | "openai" | "ollama"
model = "claude-sonnet-4-20250514"
```

### `.ova/policy.toml`

```toml
[policy]
exfiltration_mode = "redacted"   # "local_only" (no LLM calls) | "redacted" (default) | "full" (opt-in, no scrubbing)
```

### LLM modes

| Mode | Requires | What leaves the machine |
|---|---|---|
| `llm` (default) | `ANTHROPIC_API_KEY` or `OPENAI_API_KEY` | Redacted repo context (file paths, git log, symbol names — no file contents, no secrets) |
| `local` | Ollama running locally | Nothing leaves the machine |
| `template` | Nothing | Nothing — human fills contract manually |

### Privacy

The Redactor runs before every LLM call (from day 1 of the codebase):
- Scrubs secrets (API keys, tokens, private keys) via regex patterns
- Blocks file contents for `.env`, `*.key`, `*.pem`, `secrets.*`, `.credentials.*`
- Only sends file paths, git log metadata, symbol names, and past contract text — never file contents unless explicitly in `affected_surfaces`

`--dry-run-llm` on any LLM-using command shows exactly what would be sent without making the call.

## What is deliberately not built yet

Per the PRD, these are deferred:

- Graphiti memory adapter (optional install, non-blocking spike)
- Tree-sitter / SCIP code index (optional, v1 → v2)
- Proactive radar engine
- SaaS / GitHub App / GitHub Action
- Multi-language support (currently TS/JS + Python)
- Property / fuzz verifier
- IDE plugin (MCP + CLI cover this)
- Team features (shared contracts, RBAC)
- Auto-remediation (will never be built — violates law 1)

## Project structure

```
ova-package/
├── PRD.md                     # Full product requirements document
├── README.md                  # This file
├── pyproject.toml             # Package config, deps, pytest settings
├── ova/
│   ├── __init__.py
│   ├── models.py              # All shared Pydantic models + enums
│   ├── config.py              # Config + policy loading
│   ├── ledger/                # SQLite schema + repository
│   ├── contract/              # Contract compiler
│   ├── verifiers/             # Verifier plugin system + 5 built-ins
│   ├── scoring/               # Verdict state machine + scorer
│   ├── services/              # VerifyService + CheckService
│   ├── llm/                   # Redactor + LLM gateway
│   ├── repo/                  # Repo detection
│   ├── memory/                # Memory backend + indexer
│   ├── cli/                   # CLI commands + renderer
│   └── mcp/                   # MCP server
└── tests/                     # 468 tests (TDD throughout)
```

## License

Private. Not yet distributed.
