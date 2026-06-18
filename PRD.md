# OVA — Product Requirements Document

**Outcome Verifier Agent for AI-coded changes.**

OVA is an evidence compiler. It converts a developer's vague intent into an explicit outcome contract *before* code is written, then compiles a sourced evidence receipt *after* the change. It does not write code. It does not review prose. It answers one question nobody currently owns: **did this change achieve the intended outcome, and what is the proof?**

---

## 1. Product laws

These are hard rules. They exist to prevent the product from drifting into "another AI code reviewer" or "another agent memory platform." If a future decision violates one, stop.

1. **Verifier never writes fixes.** The verifier is read-only on code. If it also remediated, its verdicts become self-serving and the independence that makes them trustworthy is gone.
2. **No evidence means unknown, not pass.** A criterion with no evidence is UNVERIFIED. UNVERIFIED is not green. This is the anti-CI rule and the product's soul.
3. **Critical unverified criteria block by default.** BLOCK is the default for UNVERIFIED critical criteria. A human can approve an assumption to flip BLOCK to SHIP_WITH_ASSUMPTIONS. This is a hard default, not a config footnote.
4. **Every memory fact needs a source.** Every fact in memory carries a `source_uri` (file:line, PR, issue, incident, outcome). No source, no fact. This is what keeps memory trustworthy instead of hallucinated context.
5. **LLM-extracted semantic facts and deterministic code facts stay separate.** Memory adapters (Graphiti) extract semantic facts via LLM — useful for recall, never for proof. Deterministic code facts (Tree-sitter, SCIP) have no LLM in the loop. The two layers never blur; only the ledger and verifiers determine the verdict.
6. **Aggregate confidence is secondary to per-criterion evidence.** Never lead with a single "87% confident" number. Lead with the per-criterion decomposition (VERIFIED / PARTIAL / UNVERIFIED / FAILED + evidence links). The aggregate range is a summary of the decomposition, never the primary artifact.
7. **Intent is explicit and pre-code, never inferred from the diff.** The outcome contract is authored before the agent writes code. This is the wedge — the one thing Greptile structurally cannot do without becoming a different product.

---

## 2. Thesis & positioning

**One line:** OVA is the independent verification + memory layer for AI-assisted repos. It doesn't write your code; it tells you whether your AI's code did what you asked — and remembers why.

**Thesis:** The generation bottleneck is gone. The new bottleneck is knowing whether the code did what you meant, and what proves it. Normal CI tells you whether commands passed. OVA tells you whether the intended outcome was achieved, what evidence proves it, what regressions it verified, and what bottleneck information is missing.

**The three-word moat:** Outcome + Evidence + Memory. Drop any one and you're just another PR bot.

**Anti-position, said loudly:** Not another coding agent. Not a style reviewer. Not "guarantees no regressions" (that's a lie). Not an agent memory platform. *Evidence-backed, not guaranteed.*

---

## 3. Wedge & competitive landscape

### The wedge

Solo devs and small teams using Claude Code, Codex, Cursor, OpenCode, and Hermes who got burned by "tests passed but it broke the thing I actually wanted." That pain is recent, specific, and recurring.

### The durable differentiation

```
Greptile / CodeRabbit: infer intent from the diff after the fact; find bugs in PRs.
OVA: capture explicit intent before code is written; compile evidence against that intent.
```

Greptile now ships TREX (writes + runs tests in a sandbox), an MCP server, a Claude Code plugin, `/greploop` (agent iterates until clean), custom rules, learning from PR comments, and self-hosted enterprise. "We are local" is not a durable moat against that. **Explicit pre-code contracts are.** Greptile would have to become a different product to do this.

### Competitive positioning

| Tool | What it does | Where OVA differs |
|---|---|---|
| Greptile | AI code review + TREX test running + MCP + learned repo context | Infers intent from diff; OVA captures explicit intent before code. OVA owns the outcome contract, not bug-finding. |
| CodeRabbit | Hosted AI PR review (style/correctness prose) | OVA = pre-merge evidence about intent achievement, with ledger + memory. Runs locally / in your CI. |
| Cursor / Claude Code self-review | Agent grades its own work | Conflict of interest. OVA = independent verifier the agent calls, not self-assessment. |
| Semgrep / CodeQL | Pattern matchers | They are verifiers *inside* OVA, not competitors. OVA orchestrates them around outcome contracts. |
| CI (GitHub Actions) | "Tests passed" — binary proxy, no intent | OVA sits on top of CI, reframes "green" as "evidence-covered for this outcome." |
| Codecov | Line/branch coverage % | Coverage != outcome. OVA requires contract tests per criterion, not blanket %. |
| Datadog / Sentry / Honeycomb | What happened in prod after the fact | OVA is pre-merge. Observability is an evidence source for the ledger (incidents, traces) — integration, not competitor. |

**Cleanest position:** OVA is the independent verification + memory layer. It doesn't replace agents, reviewers, linters, CI, coverage, or observability — it orchestrates them around one question nobody currently owns.

---

## 4. Developer workflow

### BEFORE — prompt shaping (the cheapest, highest-leverage moment)

1. Human writes vague intent: "make the rate limiter not break on IPv6."
2. `ova contract` (or agent calls MCP `build_contract`) reads intent + relevant memory slice → returns a full outcome contract.
3. Human reviews / edits the contract. Fixing intent before code is written is the whole game.
4. Contract persisted to ledger as the anchor for this change.

### DURING — guidance + guardrails (agent calls MCP `check` as it works)

5. Agent asks: "given this contract, does my diff still hold invariant X? what evidence do I still owe?" Verifier returns the smallest missing-info prompt.
6. Agent queries memory: `recall "throttle"` → sourced facts only (file:line, PR #123, incident INC-7, invariant I-3).
7. Scope drift guard: agent edits `billing/` → verifier flags "not in affected_surfaces — re-contract, continue, or stop?"

### AFTER — verification + verdict

8. `ova verify --contract <id> --diff HEAD` runs the full verifier suite against diff + contract.
9. Report: per-criterion VERIFIED / PARTIAL / UNVERIFIED / FAILED with evidence; per-invariant HELD / VIOLATED / UNCHECKED; confidence range; the single biggest missing piece.
10. Verdict: SHIP / SHIP_WITH_ASSUMPTIONS / BLOCK / NEEDS_INFO — with the minimal set of human-approved assumptions that flip BLOCK → SHIP.
11. On approval, outcome + evidence written to ledger; memory updates with sourced facts. This is the asset compounding.

---

## 5. Architecture

### Adapter boundary is a trust boundary

The split between core and adapters is not just packaging. The two sides have different trust models:

- **Core** (ledger, verifier, receipt, contract compiler): deterministic, auditable, no LLM in the verification path. A receipt must be reproducible from the diff + contract + repo state alone.
- **Memory adapters** (Graphiti): LLM-mediated extraction, probabilistic, can hallucinate. Useful for recall and suggestion, never for proof.

If you blur this boundary — let adapter-sourced "facts" flow directly into verdicts — the trust guarantee of the core erodes. **Memory informs the contract compiler's suggestions; only the ledger and verifiers determine the verdict.**

### Component layout

```
ova-core:              contract compiler · ledger · verifier runner · scorer · receipt · prompt-bottleneck detector
ova-memory:            memory interface + sqlite fallback (zero external deps, always works)
ova-memory-graphiti:   Graphiti adapter (opt-in, temporal semantic recall)
ova-code-index:        Tree-sitter (v1) / SCIP (v2) adapters (opt-in, per-language)
ova-mcp:               MCP server wrapping ova-core (build_contract · check · recall · verify)
```

### Install posture

- `uvx ova init` works in 5 minutes with zero external services. Core loop + sqlite memory fallback.
- `ova memory init --backend graphiti` is the upgrade for teams who want compounding temporal context and are willing to run the stack.
- Heavy deps (Graphiti, Neo4j/FalkorDB, Ollama) are lazy-imported only when the user opts into the adapter. Standard `pip install ova` vs `pip install ova[graphiti]` pattern.

### What core gets without any adapter

- Past contracts / outcomes / invariants from the ledger (already in sqlite)
- Git log → churn, bug-pattern frequency
- File tree → module structure, affected-surface suggestions

### What Graphiti adds when opted in

- Temporal semantic recall ("what was true about throttle.ts before the last refactor")
- Cross-referenced incidents ↔ invariants ↔ decisions
- Hybrid retrieval (semantic + BM25 + graph traversal)

### What Tree-sitter / SCIP add when opted in

- **Tree-sitter (v1):** syntax, files, declarations, rough symbols. Cheap, universal.
- **SCIP (v2):** definitions, references, implementations, the call graph. Needed for `blast_radius(dependents)` and `likely_regressions`. Use `scip-typescript` and `scip-python`. Note: SCIP gives code-intelligence relationships, not a perfect semantic call graph, especially in dynamic code.

Right sequencing: Tree-sitter in v1 (cheap, universal, file/symbol facts), SCIP in v2 (real blast radius).

---

## 6. Data model

### Principle

The ledger is the foundation; the graph is a derived, sourced projection. If the graph rots, rebuild from ledger + repo. Every fact has a `source_uri` — no fact enters memory without a citable source.

### Core entities

- `OutcomeContract { id, intent_raw, goal, acceptance_criteria[], non_goals[], invariants[], affected_surfaces[], likely_regressions[], required_evidence[], status, human_approved, created_at }`
- `AcceptanceCriterion { id, contract_id, statement, evidence_type_required, criticality }`
- `Invariant { id, statement, scope, source_uri, last_verified_outcome_id, status }`
- `Evidence { id, kind, payload, source_uri, content_hash, timestamp, verifier_id, result(pass|fail|partial|unknown) }`
- `Claim { id, statement, evidence_ids[], confidence, status(asserted|verified|refuted|assumption), outcome_id, source_uri }`
- `VerifiedOutcome { id, contract_id, diff_ref, verdict, claim_ids[], evidence_ids[], assumption_ids[], confidence_range, approver, approved_at }`
- `Assumption { id, statement, approved_by, approved_at, expires? }`

### Evidence kinds

`test | typecheck | lint | static | build | runtime | trace | coderef | git | pr | issue | incident | assumption`

### Sqlite schema (sketch)

```
contracts | acceptance_criteria | invariants | evidence | claims
verified_outcomes | assumptions
memory_facts(id, statement, source_uri, content_hash, facts_json, last_seen)
memory_edges(src, dst, type, weight, source_uri, since)
source_index(uri → content_hash, last_indexed)
```

---

## 7. Verifier types

Grouped by what they prove. All emit the same Evidence schema; the runner picks which to run from `required_evidence` + auto-detected repo language.

**MVP verifiers:**
1. Typecheck (tsc, mypy, pyright, go vet)
2. Build (cargo build, npm run build)
3. Lint / style (eslint, ruff, biome) — low weight alone
4. Unit / contract tests — existing suite
5. Diff-scope check — `git diff --name-only` vs `affected_surfaces` (custom)

**Post-MVP verifiers:**
6. Static analysis (semgrep, codeql) — proves absence of known patterns
7. Contract test generation — one new contract test per acceptance criterion
8. Property / fuzz — for invariants expressible as properties
9. Integration / E2E
10. Invariant checks — assertions derived from the contract
11. Regression-radar check — re-runs tests tagged to `likely_regressions`
12. Runtime trace — for behavioral outcomes: run it, assert on the trace
13. API / contract diff (openapi diff etc.) — proves no breaking changes outside non-goals
14. Git history / blame — supports "this invariant exists because of incident X" claims
15. Human assumption — explicitly weak evidence, tagged, can expire

Verifiers are plugins: `verifiers/<name>` implements `canRun(repo) → bool` and `run(ctx) → Evidence[]`.

---

## 8. Scoring

### Never fake a single number

Decompose, and report a range. Lead with the per-criterion decomposition; the aggregate is a summary.

### Evidence strength (per claim)

= f(verifier weight, freshness, directness, independence).

Default weights (tunable config, documented):

```
human assumption   .10
lint               .15
typecheck          .25
static analysis    .30
unit test          .50
contract test      .70
property / fuzz    .80
E2E / runtime      .90
multiple independent 1.00
```

- **Directness:** did the test assert THIS claim, or just an adjacent one?
- **Independence:** two different verifiers > one verifier twice.

### Confidence (per outcome)

= weighted aggregation of claim strengths, **discounted by** (UNVERIFIED criteria count, UNCHECKED invariants count, scope drift, staleness of memory used). Reported as a bounded range [low, high] — epistemic honesty is the trust mechanism.

### Uncertainty (explicit, the complement)

Decomposed:
- *evidence uncertainty* — we didn't check
- *model uncertainty* — we checked but the check is weak
- *assumption uncertainty* — we relied on a human assumption

This decomposition is what the prompt-bottleneck detector consumes.

### Regression risk

= affected module's `churn_rate × coverage_gap × historical_bug_density × blast_radius(dependents)`. Ranks `likely_regressions`. Requires SCIP for `blast_radius`; degrades to file-level without it.

### Output is a scorecard, not a number

The scorecard is the primary artifact. The aggregate range is secondary. Always show the decomposition so every number is explainable. Avoid magic confidence.

---

## 9. Prompt-bottleneck detector

### Principle

Most bad AI outcomes come from underspecified intent, not bad code. The verifier finds the **smallest** missing information that materially changes the solution — information-theoretic parsimony. Never ask for "more details"; ask for the specific bit that flips a decision.

### Mechanism

- After contract build, run bottleneck analysis: for each criterion / invariant, "could I verify this with 0 more questions from the human?" If no, what's the minimal question?
- Categorize missing info: ambiguity / constraint / preference / context / evidence-availability.
- Rank by expected value of information (EVI): which answer most changes the expected outcome score or most reduces uncertainty? Surface only the top 1–3.
- Output a tight prompt amendment, not a questionnaire.
- Same engine runs during work via `ova check`: "your diff assumes X; the contract doesn't authorize X. Confirm X or revert."

This is part of the core contract→verify loop, not a later feature. If OVA only verifies after the agent is done, it misses the cheapest moment to improve the outcome.

---

## 10. Proactive radar (post-MVP)

The failure mode: "add more tests," "refactor this," "improve error handling." To avoid generic slop, five rules:

1. **Every suggestion cites the graph + ledger.** No source, no suggestion.
2. **Every suggestion is an adoptable outcome-contract stub**, not editorial. `ova adopt <id>` turns it into a real contract.
3. **Transparent ranking:** `impact × confidence × urgency × strategic_fit × evidence_strength ÷ implementation_risk` — each factor shown.
4. **Dedup against history.** Dismissed suggestions don't resurface unless new evidence changes the score.
5. **Cap volume. Top 5/week per repo.** Scarcity = signal.

**Suggestion types, all sourced:**
- High-churn low-test area → git log + coverage
- Repeated bug pattern → incidents ledger (3 bugs, one pattern → property test / semgrep rule)
- Missing contract test for a known invariant → ledger (invariant only ever verified by assumption)
- Architectural drift → graph snapshots (module imports N new modules in 90d)
- Duplicated logic → symbol index (88% similar, diverged in PR #200)
- Weak prompt → contract history (last 3 contracts omitted the auth invariant; add to template)
- High-leverage perf → runtime traces + graph (cache here kills an N+1 in a top-3 slow endpoint)

Taste = only surface what the ledger can prove, ranked transparently, delivered as an adoptable contract.

---

## 11. CLI commands & example outputs

### Commands

`init · contract · verify · check · recall · ask · radar · adopt · ledger · memory · config`

### `ova contract`

```
$ ova contract "make login throttle per-email not per-IP"

Draft outcome contract oc-104 — review before coding:

Goal: Replace IP-based login throttle with per-email throttle so shared-network users aren't blocked.

Acceptance criteria
  1. Throttle key derives from email hash, not client IP       [evidence: unit test]
  2. IPv6 addresses throttle correctly (incl. CGNAT)           [evidence: contract test]
  3. IPv4 throttle window semantics unchanged                  [evidence: regression test]

Non-goals
  - Do not change password-rate policy
  - Do not touch billing throttle

Invariants (must still hold)
  I-1: /admin still requires auth
  I-3: throttle window <= 60s

Affected surfaces
  src/auth/throttle.ts, src/auth/throttle.test.ts, src/auth/login.ts
  (flag if diff leaves these)

Likely regressions (from memory)
  R-1: billing path coupling (shared util) — CHECKED
  R-2: CGNAT double-count — last broke in INC-7 — NEEDS TEST

Required evidence
  typecheck · build · unit · 1 new contract test (#2) · 1 regression test (#3)

Approve / edit / discard?  ova contract approve oc-104
```

### `ova verify`

```
$ ova verify --contract oc-104 --diff HEAD

Outcome: "Throttle per-email instead of per-IP"   [oc-104]
Verdict: SHIP_WITH_ASSUMPTIONS   confidence: 0.62–0.78

Acceptance criteria
  [VERIFIED]     1. Throttle key is email-hash, not IP            ev: throttle.test.ts:42
  [PARTIAL]      2. IPv6 handled correctly                         ev: none; branch untested
  [UNVERIFIED]   3. IPv4 window semantics unchanged               ev: none

Invariants
  [HELD]         I-1: /admin still requires auth                  ev: e2e/admin.spec.ts:8
  [UNCHECKED]    I-3: throttle window <= 60s                       no verifier ran

Likely regressions (from memory)
  [CHECKED]      R-1: billing path unaffected                      diff-scope clean
  [NOT CHECKED]  R-2: CGNAT double-count (INC-7)                   no test

Scope
  affected: src/auth/throttle.ts, throttle.test.ts   drifted: none

Assumptions needed to SHIP
  [ ] A-1: "IPv4 semantics unchanged" (approve -> flips criterion 3 to ASSUMED)

Biggest gap: no test asserts the IPv6 branch (criterion #2).
Next prompt: "Should CGNAT IPv6 prefixes count as one client? (affects I-3 and test for #2)"

Ledger: oc-104 -> 6 claims, 9 evidence items.   ova ledger show --outcome oc-104
```

### `ova radar` (post-MVP)

```
$ ova radar

Top 3 opportunities (week of Jun 17)

#1  Add contract test for throttle IPv6 branch
    impact .82 · confidence .9 · urgency .7 · risk low
    src/auth/throttle.ts changed 14x in 30d, 22% coverage; IPv6 branch UNVERIFIED in oc-104; matches incident INC-7
    -> ova adopt s-201

#2  Consolidate duplicated normalizeEmail() (auth vs billing)
    impact .6 · confidence .8 · urgency .4 · risk medium
    88% similar, diverged in PR #200; touches 4 dependents
    -> ova adopt s-202

#3  Add invariant test I-3 (throttle window <= 60s)
    impact .5 · confidence .95 · urgency .3 · risk low
    invariant only ever verified by human assumption (oc-98, oc-104)
    -> ova adopt s-203
```

---

## 12. MVP scope

### The loop that delivers an "oh shit, useful" moment in under 5 minutes

vague intent + a diff → outcome contract → evidence-mapped verdict.

### Required (zero infrastructure services — see Appendix B for LLM policy)

- SQLite ledger (content-addressed evidence / claims / outcomes)
- Git diff parser
- Test / typecheck / build / lint verifier runner
- Contract compiler (LLM + Pydantic schema + repo context; `--template` fallback for no-LLM mode)
- Redaction / exfiltration policy layer (runs before every LLM call, from day 1)
- Receipt output (per-criterion decomposition + verdict + biggest gap)
- Prompt-bottleneck detector ("biggest gap" + minimal next prompt)
- `ova check` for during-work use
- Minimal MCP server (`build_contract` · `check` · `verify`)

### Optional experimental (non-blocking spikes, see Appendix F)

- `ova-memory-graphiti` adapter (FalkorDB-Lite + local Ollama spike)
- `ova-code-index` Tree-sitter (TS/JS) → basic `ova recall` with citations

### Cut from first 30 days

- daemon
- radar
- SaaS
- GitHub App / GitHub Action
- custom vector index
- graph Q&A
- multi-language support (TS/JS first)
- API endpoint indexer
- property / fuzz verifier
- auto-remediation (ever — violates law 1)
- IDE plugin (MCP + CLI; editors already speak both)
- team features (shared contracts, RBAC)
- Windows polish (macOS / Linux first)
- analytics dashboard (CLI output is the dashboard)
- fine-tuned model (frontier models + structured output; memory lives in the graph, not weights)

---

## 13. 30-day build plan

### Week 1 — spine, redaction & contract loop

- D1: scaffold Python CLI (`typer` + `rich`) + `ova init` (indexes file tree + git log, detects language / verifiers, creates `.ova/` + sqlite ledger)
- D2: **redaction layer + exfiltration policy** (`.ova/policy.toml`) — BEFORE any LLM call; `--dry-run-llm` flag (see Appendix B)
- D3–4: ledger schema v0 (see Appendix C) + repository API; `ova ledger show`
- D5: contract compiler v1 (LLM + Pydantic schema + redacted repo context); `ova contract "<intent>"` → draft; `ova contract approve <id>`
- D6: `ova contract --template` fallback (no LLM needed — blank skeleton for manual fill)
- D7: integration tests for contract lifecycle (draft → approve → supersede / discard)

### Week 2 — verifiers, verdict & prompt guidance

- D8–10: verifier plugin system + 5 built-ins (typecheck, build, lint, unit, diff-scope); `ova verify` maps results to criteria / invariants
- D11–12: scorer v1 (evidence weights, confidence range, verdict enum); receipt output
- D13–14: prompt-bottleneck detector v1 (EVI ranking, "biggest gap" + "next prompt"); `ova check` for during-work use

### Week 3 — memory, MCP & non-blocking spikes

- D15–17: `ova-memory` interface + sqlite fallback; `ova recall` with citations (past contracts + git churn + file structure)
- D18–19: MCP server (`build_contract` / `check` / `recall` / `verify`) via FastMCP; end-to-end test with Claude Code + OpenCode
- D20–21: **non-blocking spikes** (do not gate launch on either):
  - Tree-sitter adapter (TS/JS): file + symbol facts with `source_uri`. Validate `ova recall` improvement. If it works, include; if not, defer.
  - Graphiti adapter (FalkorDB-Lite + local Ollama): validate feasibility — schema extraction reliability with local models, install friction, latency. If too heavy, defer to post-MVP.

### Week 4 — dogfood, polish, publish

- D22–24: dogfood on 5 real agent-created diffs (tool's own repo + 1 external OSS); fix top 10 rough edges
- D25–26: security pass (verify redaction in practice, audit no-secret-leak paths); docs, 5-minute `ova init` onboarding README
- D27–30: publish (`uvx ova`); launch post: "the merge button asks for evidence, not vibes."

---

## 14. Risks

### Technical

- **Graph rot / stale memory → false confidence.** Mitigation: `source_uri` + `content_hash` on every fact; re-validate against repo on use; never assert "held" from stale memory without re-checking.
- **Wrong contract → verification theatre.** Mitigation: mandatory human approval in MVP; structured output + few-shot templates; show affected surfaces so scope errors are caught fast.
- **"No test → green" regression** (the core anti-CI move eroding). Mitigation: BLOCK by default on UNVERIFIED critical criteria; hard rule, not a config.
- **Latency** (full verify = typecheck + build + E2E). Mitigation: parallel runner, incremental, `content_hash` caching, `--quick` mode.
- **Hallucinated citations** (memory invents file:line). Mitigation: every cited ref validated against the index before display; drop if not found.
- **Graphiti operational cost for local-first.** LLM-extracted facts need structured output; local / small models can fail schema. Mitigation: Graphiti is optional adapter, not core; spike before committing; sqlite memory fallback always works.
- **Polyglot long tail.** Mitigation: 1–2 languages first; degrade to file-level facts elsewhere.

### Product

- **Tool fatigue** ("another thing in the loop"). Mitigation: integrate via MCP so agents call it transparently + CLI for power moments; ride the existing agent habit, don't demand a new one.
- **Conflict of interest if it writes fixes.** Don't. Read-only on code, forever (law 1).
- **Positioning drift into "AI reviewer."** Mitigation: relentless emphasis on outcome contract + evidence ledger + memory; refuse the review-prose framing.
- **Cold-start** (memory empty day 1). Mitigation: contract + verify useful from minute 0; seed the graph from git history on `ova init` so recall isn't empty; memory compounds as a byproduct.
- **Free-PR-bot pricing pressure.** Mitigation: local-first + memory + outcome-orientation aren't replicated by hosted bots; charge later for team memory + cross-repo + SaaS.
- **Verification theatre** (fancy report that says "Confidence: 0.78" without proving anything). Mitigation: lead with per-criterion evidence decomposition; weights are tunable config with documented defaults; aggregate is secondary (law 6).

---

## 15. The most valuable version

The verify + memory loop, compounded across a team and repos, becomes something nobody can copy without the whole stack: **the canonical, sourced, ever-current model of what your code is supposed to do — and whether it currently does it.**

- Every change carries an outcome contract + ledger entry. Merge decisions are evidence-based. Onboarding = "read the ledger for this module."
- The ledger is the org's institutional memory: invariants, decisions, incidents, risky modules — sourced, current, queryable by humans and agents. People quit; their knowledge stays.
- Every agent (Claude Code, Codex, Cursor, OpenCode, Hermes) calls OVA as the shared, neutral verification + memory substrate. Agent-agnostic is the moat — you don't compete with the agents; you're the layer they all need.
- The radar matures into an engineering-strategy copilot that knows where code is rotting, where intent is weakest, where the next incident will be — and proposes contracts to fix it before it breaks.
- The ledger becomes an auditable AI-governance record (increasingly required): "show me the evidence this change was verified" is a one-command answer.
- Long arc: the substrate generalizes beyond code — verifying AI agent outcomes in any domain (data pipelines, IaC, design files) where "did it do what I meant" is the bottleneck.

**The prize isn't a feature — it's the compound asset:** a sourced, agent-agnostic memory of outcomes + evidence that gets more valuable every change, owned by whoever runs the verifier.

---

## 16. Stack

- **Language:** Python. Reasons: FastMCP is the most mature MCP server framework (MCP is the distribution strategy); `scip-python` and `scip-typescript` bindings are Python-native; the AI-agent tooling ecosystem (Graphiti, Cognee, DSPy) is Python-native; `uvx` makes Python CLI distribution clean (`uvx ova verify`).
- **CLI:** `typer` + `rich`.
- **MCP:** FastMCP.
- **Ledger:** SQLite (content-addressed).
- **Memory fallback:** SQLite.
- **Memory adapter:** Graphiti (optional, FalkorDB-Lite + local Ollama for local-first).
- **Code index:** Tree-sitter (v1) → SCIP (v2).
- **LLM:** Frontier models via structured output; provider routing in core, redaction before any call.
- **Distribution:** `uvx ova` / `pip install ova` / `pip install ova[graphiti]`.

The risk of "a Python CLI that drags in graph / database / LLM dependencies" is real only if Graphiti is a core dependency. With the adapter split, `ova-core` + `ova-memory` (sqlite) is lightweight. Heavy deps are lazy-imported on opt-in.

---

## Appendix A — MVP acceptance criteria

Five testable criteria. Each is observable. MVP has exactly these five; everything else is v1+.

### AC-1: Contract generation

**Given** a natural-language intent string and a repo where `ova init` has been run (language detected, git log indexed),
**when** `ova contract "<intent>"` executes,
**then** it persists a contract to the ledger with: a unique id, `goal` (non-empty), at least 1 `AcceptanceCriterion` with `criticality` set, at least 1 `Invariant` referenced, `affected_surfaces` populated from repo context, `required_evidence` populated, and `status='draft'`.

**Failure mode:** if the LLM call fails or no API key is configured, `ova contract --template` emits a blank skeleton contract (all fields present but empty, `status='draft'`) and prints "fill in manually or set an LLM API key."

### AC-2: Verification mapping

**Given** an approved contract (`status='approved'`) and a git diff ref,
**when** `ova verify --contract <id> --diff <ref>` executes,
**then** every `AcceptanceCriterion` is mapped to exactly one of `{VERIFIED, PARTIAL, UNVERIFIED, FAILED, ASSUMED}` with either at least one `EvidenceRef` (for VERIFIED/PARTIAL/FAILED) or an explicit "no evidence" marker (for UNVERIFIED). Every `Invariant` is mapped to `{HELD, VIOLATED, UNCHECKED}`.

### AC-3: Unknown-is-not-pass (law 2 + law 3)

**Given** a contract where at least one `critical` acceptance criterion has no matching evidence (UNVERIFIED) and no approved assumption,
**when** `ova verify` completes,
**then** the verdict is `BLOCK` — not `SHIP`, not `SHIP_WITH_ASSUMPTIONS`.

**Given** the same situation but with a human-approved assumption (`status='active'`) covering that criterion,
**when** `ova verify` completes,
**then** the verdict is `SHIP_WITH_ASSUMPTIONS` — never `SHIP` (assumptions are weak evidence; law 6).

### AC-4: Receipt output

**Given** a completed `ova verify` run,
**when** the receipt is rendered,
**then** it includes: per-criterion status with evidence links (`source_uri`), per-invariant status, the verdict, a `confidence_range` (low, high), a `biggest_gap` string, and a `next_prompt` string (or null if none needed). The same data is available as `--json` output with the `Receipt` schema (Appendix E).

### AC-5: Prompt-bottleneck detection

**Given** a contract with at least one UNVERIFIED or PARTIAL criterion,
**when** `ova check --contract <id>` executes,
**then** it emits at most 3 ranked questions, where each question names: the specific criterion or invariant it would resolve, the decision it would flip (e.g. "flips criterion 2 from UNVERIFIED to VERIFIED"), and a one-sentence prompt amendment. Questions are ranked by expected value of information (EVI) — highest-impact first.

---

## Appendix B — LLM / privacy policy for MVP

### The contradiction, resolved

"Zero infrastructure services" means OVA spins up no databases, no daemons, no graph engines. An LLM API key is a developer-supplied secret, not a service OVA operates. The user is already using Claude Code / Cursor / OpenCode — they already have an API key.

### Three modes

| Mode | Requires | What leaves the machine | Use when |
|---|---|---|---|
| `llm` (default) | `ANTHROPIC_API_KEY` or `OPENAI_API_KEY` | Redacted repo context (see below) | Normal use — user already has a key |
| `local` | Ollama running locally | Nothing leaves the machine | Privacy-maximal, slower, lower schema reliability |
| `template` | Nothing | Nothing | Zero-dependency fallback; human fills contract manually |

Configured in `.ova/config.toml`:
```toml
[llm]
mode = "llm"              # "llm" | "local" | "template"
provider = "anthropic"    # "anthropic" | "openai" | "ollama"
model = "claude-sonnet-4-20250514"
base_url = null           # set for Ollama or OpenAI-compatible
```

### Redaction policy (runs before every LLM call, from D2)

**Default allowlist** (sent to LLM after redaction):
- File paths, file names, directory structure
- Git log metadata: commit messages, authors, dates, SHAs
- Symbol names (from Tree-sitter, if available)
- Test names and test results
- Contract fields the user has approved

**Default blocklist** (never sent):
- File contents of files outside `affected_surfaces` — only paths are sent
- Contents of `.env`, `*.key`, `*.pem`, `secrets.*`, `.credentials.*`
- Anything matching common secret patterns (API keys, tokens, private keys) — detected via regex patterns, scrubbed to `[REDACTED:api_key]` before sending
- Contents of files in `.gitignore` (unless explicitly in `affected_surfaces`)

**Exfiltration mode** in `.ova/policy.toml`:
```toml
[policy]
exfiltration_mode = "redacted"  # "local_only" | "redacted" | "full"
# local_only: no LLM calls at all; forces template mode
# redacted:   LLM calls with scrubbing (default)
# full:       LLM calls with no scrubbing (user opts in, warned)
```

**`--dry-run-llm` flag** on every command that calls an LLM: prints exactly what would be sent (redacted payload, token count, provider) without making the call. This is auditable and testable.

### What the contract compiler sends to the LLM

```
System prompt: contract schema instructions + few-shot examples
User payload:
  - intent_raw (user's string, verbatim)
  - repo context:
    - file tree (paths only, no contents)
    - git log (last 50 commits: message, author, date, sha)
    - detected language + test framework
    - past contracts from ledger (goal + criteria text only)
    - past invariants (statement + scope only)
  - NO file contents unless the user explicitly references a file in the intent
```

### What `ova verify` sends to the LLM

Nothing, unless the prompt-bottleneck detector runs. The verifier runner itself is deterministic — it runs test/typecheck/build/lint commands and parses output. No LLM in the verification path (law: core is deterministic). The prompt-bottleneck detector (`ova check`) sends the contract + criterion statuses (no file contents) to the LLM to generate ranked questions.

---

## Appendix C — SQLite schema v0

### Enums (CHECK constraints)

```
contract_status:     draft | approved | active | superseded | discarded
criticality:         critical | important | nice_to_have
evidence_kind:       test | typecheck | lint | static | build | runtime | trace | coderef | git | pr | issue | incident | assumption
evidence_result:     pass | fail | partial | unknown
claim_status:        asserted | verified | refuted | assumed
verdict:             ship | ship_with_assumptions | block | needs_info
invariant_status:    active | violated | deprecated
assumption_status:   active | expired | revoked
fact_type:           code | semantic    -- law 5 separation
```

### Lifecycle / status transitions

```
contract:    draft → approved (human) → active (verify starts) → superseded (new contract replaces) | discarded
evidence:    created with result; IMMUTABLE (append-only ledger — no updates, no deletes)
claim:       asserted → verified (evidence supports) | refuted (evidence contradicts) | assumed (human assumption)
outcome:     created with verdict; IMMUTABLE
assumption:  active → expired (auto when expires_at passes) | revoked (human)
invariant:   active → violated (evidence shows violation) | deprecated (no longer relevant)
```

### Schema

```sql
-- Contracts
CREATE TABLE contracts (
    id                  TEXT PRIMARY KEY,           -- "oc-104"
    intent_raw          TEXT NOT NULL,
    goal                TEXT NOT NULL,
    non_goals           TEXT NOT NULL DEFAULT '[]',  -- JSON array of strings
    affected_surfaces   TEXT NOT NULL DEFAULT '[]',  -- JSON array of file paths
    likely_regressions  TEXT NOT NULL DEFAULT '[]',  -- JSON array of {id, description, source_uri}
    required_evidence   TEXT NOT NULL DEFAULT '[]',  -- JSON array of evidence_kind
    status              TEXT NOT NULL DEFAULT 'draft'
        CHECK (status IN ('draft','approved','active','superseded','discarded')),
    human_approved      INTEGER NOT NULL DEFAULT 0,  -- boolean (0/1)
    human_approved_by   TEXT,
    human_approved_at   TEXT,                        -- ISO 8601
    created_at          TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    updated_at          TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);
CREATE INDEX idx_contracts_status ON contracts(status);

-- Acceptance criteria
CREATE TABLE acceptance_criteria (
    id                      TEXT PRIMARY KEY,       -- "ac-104-1"
    contract_id             TEXT NOT NULL REFERENCES contracts(id) ON DELETE CASCADE,
    ordinal                 INTEGER NOT NULL,
    statement               TEXT NOT NULL,
    evidence_type_required  TEXT,                    -- evidence_kind or NULL
    criticality             TEXT NOT NULL DEFAULT 'critical'
        CHECK (criticality IN ('critical','important','nice_to_have')),
    created_at              TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);
CREATE INDEX idx_criteria_contract ON acceptance_criteria(contract_id);

-- Invariants
CREATE TABLE invariants (
    id                      TEXT PRIMARY KEY,       -- "I-3"
    statement               TEXT NOT NULL,
    scope                   TEXT,                    -- file path | module | "global"
    source_uri              TEXT NOT NULL,           -- file:line | PR #123 | INC-7
    status                  TEXT NOT NULL DEFAULT 'active'
        CHECK (status IN ('active','violated','deprecated')),
    last_verified_outcome_id TEXT REFERENCES verified_outcomes(id),
    created_at              TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    updated_at              TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);
CREATE INDEX idx_invariants_scope ON invariants(scope);

-- Evidence (append-only — no UPDATE, no DELETE)
CREATE TABLE evidence (
    id              TEXT PRIMARY KEY,
    kind            TEXT NOT NULL
        CHECK (kind IN ('test','typecheck','lint','static','build','runtime','trace','coderef','git','pr','issue','incident','assumption')),
    result          TEXT NOT NULL
        CHECK (result IN ('pass','fail','partial','unknown')),
    payload         TEXT NOT NULL DEFAULT '{}',     -- JSON: verifier-specific output
    source_uri      TEXT NOT NULL,                  -- file:line | test name | command | etc.
    content_hash    TEXT NOT NULL,                  -- sha256 of payload for dedup/integrity
    verifier_id     TEXT NOT NULL,                  -- which verifier produced this
    created_at      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);
CREATE INDEX idx_evidence_kind ON evidence(kind);
CREATE INDEX idx_evidence_hash ON evidence(content_hash);

-- Claims
CREATE TABLE claims (
    id              TEXT PRIMARY KEY,
    contract_id     TEXT REFERENCES contracts(id),
    outcome_id      TEXT REFERENCES verified_outcomes(id),
    statement       TEXT NOT NULL,
    status          TEXT NOT NULL DEFAULT 'asserted'
        CHECK (status IN ('asserted','verified','refuted','assumed')),
    confidence_low  REAL,                           -- bounded range [low, high]
    confidence_high REAL,
    source_uri      TEXT,
    created_at      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);
CREATE INDEX idx_claims_contract ON claims(contract_id);
CREATE INDEX idx_claims_outcome ON claims(outcome_id);

-- Claim ↔ Evidence (many-to-many)
CREATE TABLE claim_evidence (
    claim_id    TEXT NOT NULL REFERENCES claims(id) ON DELETE CASCADE,
    evidence_id TEXT NOT NULL REFERENCES evidence(id) ON DELETE RESTRICT,
    PRIMARY KEY (claim_id, evidence_id)
);
CREATE INDEX idx_ce_evidence ON claim_evidence(evidence_id);

-- Verified outcomes (immutable after creation)
CREATE TABLE verified_outcomes (
    id              TEXT PRIMARY KEY,
    contract_id     TEXT NOT NULL REFERENCES contracts(id),
    diff_ref        TEXT NOT NULL,                  -- git SHA or ref
    verdict         TEXT NOT NULL
        CHECK (verdict IN ('ship','ship_with_assumptions','block','needs_info')),
    confidence_low  REAL NOT NULL,
    confidence_high REAL NOT NULL,
    approver        TEXT,
    approved_at     TEXT,
    created_at      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);
CREATE INDEX idx_outcomes_contract ON verified_outcomes(contract_id);

-- Assumptions
CREATE TABLE assumptions (
    id              TEXT PRIMARY KEY,
    statement       TEXT NOT NULL,
    criterion_id    TEXT REFERENCES acceptance_criteria(id),
    invariant_id    TEXT REFERENCES invariants(id),
    approved_by     TEXT NOT NULL,
    approved_at     TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    expires_at      TEXT,                           -- NULL = never expires
    status          TEXT NOT NULL DEFAULT 'active'
        CHECK (status IN ('active','expired','revoked'))
);
CREATE INDEX idx_assumptions_criterion ON assumptions(criterion_id);
CREATE INDEX idx_assumptions_status ON assumptions(status);

-- Memory facts (sqlite fallback — law 5: fact_type separates deterministic from LLM-extracted)
CREATE TABLE memory_facts (
    id              TEXT PRIMARY KEY,
    statement       TEXT NOT NULL,
    source_uri      TEXT NOT NULL,                  -- law 4: every fact needs a source
    content_hash    TEXT NOT NULL,
    facts_json      TEXT NOT NULL DEFAULT '{}',     -- structured fact data
    fact_type       TEXT NOT NULL
        CHECK (fact_type IN ('code','semantic')),   -- code = deterministic, semantic = LLM-extracted
    last_seen       TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);
CREATE INDEX idx_memory_facts_type ON memory_facts(fact_type);
CREATE INDEX idx_memory_facts_source ON memory_facts(source_uri);

-- Memory edges
CREATE TABLE memory_edges (
    src         TEXT NOT NULL REFERENCES memory_facts(id) ON DELETE CASCADE,
    dst         TEXT NOT NULL REFERENCES memory_facts(id) ON DELETE CASCADE,
    edge_type   TEXT NOT NULL,
    weight      REAL NOT NULL DEFAULT 1.0,
    source_uri  TEXT NOT NULL,
    since       TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    PRIMARY KEY (src, dst, edge_type)
);

-- Source freshness index (validate facts against repo on use)
CREATE TABLE source_index (
    uri             TEXT PRIMARY KEY,
    content_hash    TEXT NOT NULL,
    last_indexed    TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);
```

### Notes

- **Append-only tables:** `evidence` and `verified_outcomes` are never UPDATEd or DELETEd. This is the ledger's integrity guarantee. If a verify run changes, create a new `verified_outcomes` row; the old one remains as history.
- **Soft delete:** contracts use `status='discarded'` / `status='superseded'`, not DELETE. Invariants use `status='deprecated'`. Everything else is hard delete (CASCADE from parent).
- **Timestamps:** SQLite `TEXT` storing ISO 8601 with timezone (`strftime` produces UTC `Z` format). Not `timestamptz` because SQLite, but same principle.
- **Foreign keys:** `PRAGMA foreign_keys = ON;` must be set on every connection (SQLite doesn't enforce by default).
- **No polymorphic FKs.** `assumptions` has two nullable FK columns (`criterion_id`, `invariant_id`) rather than `target_id + target_type`. An assumption covers either a criterion or an invariant, never both.

---

## Appendix D — Verdict state machine

### Per-criterion status determination (deterministic)

```
For each AcceptanceCriterion, given its mapped Evidence items:

  if any evidence.result == 'fail':
      status = FAILED

  else if any evidence.result == 'pass' AND evidence is direct
          (the verifier's output explicitly references this criterion):
      status = VERIFIED

  else if any evidence exists (result == 'pass' but indirect, OR result == 'partial'):
      status = PARTIAL

  else if an approved assumption (status='active', not expired) covers this criterion:
      status = ASSUMED

  else:
      status = UNVERIFIED
```

### Per-invariant status determination

```
For each Invariant:

  if a verifier ran against it:
      if evidence.result == 'pass':  HELD
      if evidence.result == 'fail':  VIOLATED

  else:
      UNCHECKED
```

### Verdict decision tree (deterministic)

```
PRE-CONDITION: contract.status must be 'approved'
  if contract.status != 'approved':
      verdict = NEEDS_INFO
      (contract not ready for verification)

  else:
      run verifiers → collect evidence → map to criteria + invariants

      # Hard blocks (law 1 + law 2)
      if any criterion.status == FAILED:
          verdict = BLOCK
          reason = "criterion {id} FAILED"

      else if any invariant.status == VIOLATED:
          verdict = BLOCK
          reason = "invariant {id} VIOLATED"

      # Law 3: critical unverified block by default
      else:
          critical_unresolved = [
              c for c in criteria
              if c.criticality == 'critical'
              and c.status in ('UNVERIFIED', 'PARTIAL')
              and not has_active_assumption(c)
          ]

          if critical_unresolved is non-empty:
              verdict = BLOCK
              reason = "critical criteria without evidence or assumption: {ids}"

          # All critical criteria resolved (VERIFIED or ASSUMED)
          else:
              assumptions_used = any(c.status == 'ASSUMED' for c in criteria)
              non_critical_gaps = [
                  c for c in criteria
                  if c.criticality != 'critical'
                  and c.status in ('UNVERIFIED', 'PARTIAL')
              ]

              if assumptions_used:
                  verdict = SHIP_WITH_ASSUMPTIONS
              elif non_critical_gaps:
                  # Non-critical gaps are warned but not blocking
                  verdict = SHIP_WITH_ASSUMPTIONS  # if we want to flag, or SHIP
                  # DECISION: ship_with_assumptions to surface that not everything was verified
              else:
                  verdict = SHIP
```

### Criticality defaults

- **Default: `critical`.** When the contract compiler emits a criterion without explicit criticality, it is `critical`. This enforces law 3: block by default.
- User can downgrade to `important` or `nice_to_have` during contract review.
- `important` UNVERIFIED → warning in receipt, not blocking.
- `nice_to_have` UNVERIFIED → noted in receipt, not warned prominently.

### How assumptions affect verdicts

- An `Assumption` is created for a specific `criterion_id` or `invariant_id`.
- When `assumption.status == 'active'` and not expired (`expires_at` is NULL or in the future):
  - The covered criterion is treated as `ASSUMED` (flips UNVERIFIED/PARTIAL → ASSUMED)
  - `ASSUMED` counts as "resolved but weak" — it flips BLOCK → SHIP_WITH_ASSUMPTIONS, never to SHIP
- When `assumption.status == 'expired'` (auto-checked: `expires_at < now`) or `revoked`:
  - The assumption is treated as nonexistent
  - The criterion reverts to its evidence-based status (UNVERIFIED / PARTIAL)
- Expired assumptions are checked at verify time, not lazily — the verdict reflects current assumption state.

### Receipt verdict summary

```
SHIP:                all critical criteria VERIFIED, all invariants HELD, no assumptions
SHIP_WITH_ASSUMPTIONS: critical criteria resolved but at least one via ASSUMPTION
BLOCK:               any FAILED, any VIOLATED, or critical criteria unresolved without assumption
NEEDS_INFO:          contract not approved, or contract missing required fields
```

---

## Appendix E — CLI / MCP input-output schemas

### CLI commands

#### `ova init`
```
Input:  (none — operates on cwd)
Output: creates .ova/ directory, .ova/ledger.db, .ova/config.toml, .ova/policy.toml
        prints detected language, test framework, file count, git history depth
Exit:   0 on success, 1 if not a git repo
```

#### `ova contract "<intent>" [--template] [--approve]`
```
Input:  intent: str (positional)
        --template: flag → skip LLM, emit blank skeleton
        --approve: flag → auto-approve the draft (skip human review)

Output: Contract (rendered as formatted terminal output, or --json)
        persisted to ledger with status='draft' (or 'approved' if --approve)

Exit:   0 on success, 1 on LLM failure (suggests --template), 2 on schema validation failure
```

#### `ova contract approve <id>`
```
Input:  id: str (contract id)
Output: confirms approval, sets status='approved', human_approved=true
Exit:   0 on success, 1 if contract not found, 1 if already approved
```

#### `ova verify --contract <id> [--diff <ref>] [--quick] [--json]`
```
Input:  --contract: str (required, contract id, must be status='approved')
        --diff: str (git ref, default "HEAD")
        --quick: flag → run only fast verifiers (typecheck, lint, diff-scope; skip build, tests)
        --json: flag → output Receipt as JSON

Output: Receipt (terminal formatted, or JSON with --json)
        persists VerifiedOutcome to ledger

Exit:   0 if verdict is SHIP or SHIP_WITH_ASSUMPTIONS
        1 if verdict is BLOCK or NEEDS_INFO
        2 on verifier infrastructure failure (e.g. test runner crashed)
```

#### `ova check --contract <id> [--diff <ref>]`
```
Input:  --contract: str (required)
        --diff: str (git ref, default "HEAD")

Output: CheckResult:
        - biggest_gap: str
        - next_prompt: str | null
        - questions: list[Question] (max 3, ranked by EVI)
        - scope_drift: list[str] (files changed outside affected_surfaces)

Exit:   0 always (this is advisory, not a gate)
```

#### `ova recall "<query>" [--limit N]`
```
Input:  query: str (positional)
        --limit: int (default 10)

Output: list[FactResult]:
        - statement: str
        - source_uri: str
        - fact_type: "code" | "semantic"
        - last_seen: timestamp
        (empty list if no memory backend configured or no facts found)

Exit:   0
```

#### `ova ledger show [--outcome <id>] [--contract <id>]`
```
Input:  --outcome: str (show a specific verified outcome + its claims + evidence)
        --contract: str (show contract + criteria + linked outcomes)

Output: formatted ledger view (terminal table or --json)
Exit:   0, 1 if id not found
```

#### `ova memory init [--backend sqlite|graphiti]`
```
Input:  --backend: str (default "sqlite")
Output: initializes memory backend; for graphiti, validates FalkorDB/Ollama connectivity
Exit:   0, 1 on backend init failure
```

### MCP tools (FastMCP server)

```python
# Tool: build_contract
# Called by agents (Claude Code, OpenCode, Cursor) before writing code
@tool
def build_contract(
    intent: str,               # the developer's vague intent string
    repo_context: dict | None, # optional: agent may pass additional context
) -> Contract:
    """Convert a vague intent into an explicit outcome contract.
    Returns a draft contract for human approval."""

# Tool: check
# Called by agents during implementation to check drift + get next prompt
@tool
def check(
    contract_id: str,          # the contract being worked against
    diff_ref: str | None,      # current diff (default HEAD)
) -> CheckResult:
    """Check current diff against contract. Returns scope drift,
    biggest evidence gap, and the smallest missing-info prompt."""

# Tool: verify
# Called by agents (or humans) after implementation is complete
@tool
def verify(
    contract_id: str,          # must be status='approved'
    diff_ref: str | None,      # default HEAD
    quick: bool = False,       # skip slow verifiers
) -> Receipt:
    """Run full verification suite against the contract + diff.
    Returns per-criterion evidence mapping and verdict."""

# Tool: recall
# Called by agents to query memory for sourced facts
@tool
def recall(
    query: str,
    limit: int = 10,
) -> list[FactResult]:
    """Retrieve sourced facts from memory. Every fact has a source_uri."""
```

### Core data structures (Pydantic models)

```python
from enum import Enum
from pydantic import BaseModel

class EvidenceKind(str, Enum):
    test = "test"; typecheck = "typecheck"; lint = "lint"; static = "static"
    build = "build"; runtime = "runtime"; trace = "trace"; coderef = "coderef"
    git = "git"; pr = "pr"; issue = "issue"; incident = "incident"; assumption = "assumption"

class Criticality(str, Enum):
    critical = "critical"; important = "important"; nice_to_have = "nice_to_have"

class CriterionStatus(str, Enum):
    verified = "verified"; partial = "partial"; unverified = "unverified"
    failed = "failed"; assumed = "assumed"

class InvariantStatus(str, Enum):
    held = "held"; violated = "violated"; unchecked = "unchecked"

class Verdict(str, Enum):
    ship = "ship"; ship_with_assumptions = "ship_with_assumptions"
    block = "block"; needs_info = "needs_info"

class AcceptanceCriterion(BaseModel):
    id: str
    ordinal: int
    statement: str
    evidence_type_required: EvidenceKind | None
    criticality: Criticality = Criticality.critical

class InvariantRef(BaseModel):
    id: str
    statement: str
    scope: str | None
    source_uri: str

class Contract(BaseModel):
    id: str
    intent_raw: str
    goal: str
    acceptance_criteria: list[AcceptanceCriterion]
    non_goals: list[str]
    invariants: list[InvariantRef]
    affected_surfaces: list[str]
    likely_regressions: list[dict]      # {id, description, source_uri}
    required_evidence: list[EvidenceKind]
    status: str                         # contract_status enum
    human_approved: bool

class EvidenceRef(BaseModel):
    evidence_id: str
    kind: EvidenceKind
    result: str                         # evidence_result enum
    source_uri: str

class CriterionResult(BaseModel):
    criterion_id: str
    statement: str
    status: CriterionStatus
    evidence: list[EvidenceRef]
    criticality: Criticality

class InvariantResult(BaseModel):
    invariant_id: str
    statement: str
    status: InvariantStatus
    evidence: list[EvidenceRef]

class AssumptionNeeded(BaseModel):
    criterion_id: str | None
    invariant_id: str | None
    statement: str                      # the assumption text to approve

class Question(BaseModel):
    rank: int                           # 1 = highest EVI
    target: str                         # criterion_id or invariant_id
    decision_flipped: str               # "flips criterion 2 from UNVERIFIED to VERIFIED"
    prompt: str                         # one-sentence prompt amendment

class Receipt(BaseModel):
    outcome_id: str
    contract_id: str
    diff_ref: str
    verdict: Verdict
    criteria_results: list[CriterionResult]
    invariant_results: list[InvariantResult]
    scope_check: dict                   # {affected: [...], drifted: [...]}
    assumptions_needed: list[AssumptionNeeded]
    confidence_range: tuple[float, float]
    biggest_gap: str
    next_prompt: str | None

class CheckResult(BaseModel):
    biggest_gap: str
    next_prompt: str | None
    questions: list[Question]           # max 3, ranked by EVI
    scope_drift: list[str]             # files changed outside affected_surfaces

class FactResult(BaseModel):
    statement: str
    source_uri: str
    fact_type: str                      # "code" | "semantic"
    last_seen: str                      # ISO 8601
```

### Verifier plugin interface

```python
from typing import Protocol

class VerifierPlugin(Protocol):
    """All verifiers implement this interface. The runner discovers plugins
    via entry points (ova.verifiers group) and calls can_run() to decide
    which to execute for a given repo."""

    id: str                             # e.g. "typecheck", "unit-test"

    def can_run(self, repo_ctx: RepoContext) -> bool:
        """Return True if this verifier applies to the repo
        (e.g. typecheck returns True if tsconfig.json exists)."""
        ...

    def run(self, ctx: VerifyContext) -> list[Evidence]:
        """Execute the verifier. Returns Evidence items with
        result, source_uri, payload. Never raises — on failure,
        return Evidence with result='unknown' and payload containing error."""
        ...

class RepoContext(BaseModel):
    root: str                           # repo root path
    language: str                       # detected primary language
    test_framework: str | None
    file_tree: list[str]
    git_log: list[dict]                 # last N commits

class VerifyContext(BaseModel):
    repo_ctx: RepoContext
    contract: Contract
    diff_ref: str                       # git ref to verify
    diff_files: list[str]               # files changed in diff
    criteria: list[AcceptanceCriterion]
    invariants: list[InvariantRef]
```

---

## Appendix F — Week 1 implementation spec (trimmed)

### D1: scaffold + init

- Python project scaffold: `pyproject.toml` (uv), `ova/` package, `ova.cli` module with `typer` app
- `ova init` command:
  - detect git repo (fail if not)
  - detect language: check for `tsconfig.json` (TS/JS), `pyproject.toml` / `setup.py` (Python), `go.mod` (Go) — MVP supports TS/JS + Python
  - detect test framework: `package.json` scripts containing "test", `pytest.ini`, etc.
  - index file tree (paths only, respect `.gitignore`)
  - index git log (last 100 commits: sha, message, author, date)
  - create `.ova/` directory, `.ova/ledger.db` (schema from Appendix C), `.ova/config.toml`, `.ova/policy.toml`
  - print summary: language, test framework, file count, git history depth

### D2: redaction + policy (BEFORE any LLM call)

- Implement `Redactor` class:
  - load allowlist / blocklist from `.ova/policy.toml`
  - `redact(payload: str) -> str`: scrub secrets via regex patterns, redact file contents outside allowlist
  - `validate_source(uris: list[str]) -> list[str]`: drop any `source_uri` not found in file tree / git index
- Implement `LLMGateway` class:
  - single chokepoint for all LLM calls
  - calls `Redactor.redact()` on every payload before sending
  - `--dry-run-llm` support: print redacted payload + token count without calling
  - provider routing: Anthropic / OpenAI / Ollama based on config
- `.ova/policy.toml` defaults: `exfiltration_mode = "redacted"`, secret patterns, file blocklist
- Tests: redactor scrubs known secret patterns; dry-run produces no API call

### D3–4: ledger schema + repository API

- Apply schema from Appendix C via migration script
- Implement `LedgerRepository` class:
  - `create_contract(data) -> Contract`
  - `get_contract(id) -> Contract | None`
  - `update_contract_status(id, status)`
  - `list_criteria(contract_id) -> list[AcceptanceCriterion]`
  - `create_evidence(data) -> Evidence` (immutable — insert only)
  - `create_outcome(data) -> VerifiedOutcome` (immutable — insert only)
  - `create_assumption(data) -> Assumption`
  - `get_active_assumptions(criterion_id) -> list[Assumption]` (filters expired/revoked)
  - `list_outcomes(contract_id) -> list[VerifiedOutcome]`
- `ova ledger show` command (basic — contract + linked outcomes)
- `PRAGMA foreign_keys = ON;` on every connection
- Tests: CRUD for each entity; cascade deletes; append-only enforcement (evidence/outcome UPDATE fails)

### D5: contract compiler (LLM mode)

- `ContractCompiler` class:
  - input: `intent_raw` + `RepoContext` (file tree, git log, past contracts from ledger)
  - redacts context via `LLMGateway`
  - calls LLM with system prompt (schema instructions + few-shot) + redacted user payload
  - parses structured output into `Contract` Pydantic model
  - validates: `goal` non-empty, ≥1 criterion, ≥1 invariant, `affected_surfaces` populated
  - persists to ledger with `status='draft'`
- `ova contract "<intent>"` command
- `ova contract approve <id>"` command
- Failure mode: LLM error → print "LLM call failed. Use --template for manual entry, or set ANTHROPIC_API_KEY."
- Tests: mock LLM returns valid schema → contract persisted; mock LLM returns invalid schema → error, no persistence

### D6: contract template fallback (no LLM)

- `ova contract --template "<intent>"`:
  - emits blank `Contract` skeleton: `goal=""`, empty criteria/invariants, `affected_surfaces` from file tree, `status='draft'`
  - human fills in fields manually (edit `.ova/contracts/<id>.json` or use `ova contract edit <id>`)
  - no LLM call, no API key needed
  - this is the true zero-dependency path

### D7: integration tests

- Test contract lifecycle: draft → approve → (verify later in Week 2)
- Test: template mode works with no API key
- Test: redaction runs before LLM call in contract mode
- Test: `--dry-run-llm` makes no API call
- Test: ledger show displays contract + criteria

### Week 1 deliverable

A user can run `ova init`, then `ova contract "fix the login throttle"` and get a structured draft contract persisted to the local ledger — either via LLM (with redaction) or via `--template` (no LLM). They can `ova contract approve <id>` and `ova ledger show --contract <id>`. No verification yet (Week 2). No memory recall yet (Week 3).
