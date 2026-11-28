---
name: ant-damage-control
description: Cross-model, secret-safe forensic audit and cleanup workflow (v3.0) for detecting and fixing subtle agent-introduced defects, model-routing asymmetries, timeout traps, unapproved caps, test-harness cheating, expired custody gates, silent overrides, CLI proxy hijacks, and credential/wildcard leaks across codebases, .jsonl session transcripts, and local agent configs. Use when auditing repos or agent infrastructure heavily modified by Claude or other autonomous coding agents.
---

# Ant Damage Control (v3.0)

Perform a disciplined, evidence-backed, **secret-safe cross-model forensic audit** of a repository (Part A) and its surrounding out-of-code orchestrations, CLI wrappers, hooks, skills, configs, and session transcripts (Part B).

> **Cross-model requirement:** Run this skill with a **different model family** than the one that authored the code (e.g., use Gemini, OpenAI Codex/GPT, or Grok to audit Claude-authored changes — and consider a second independent model review before merging security-sensitive fixes!).

## Reference Materials
- `RESEARCH.md` (or `references/RESEARCH.md`) — Verified primary disclosures (Anthropic system cards, Apiiro `.claude/settings.local.json` research, reward-hacking studies) + late-2026 developer community reports + counter-evidence + 8-category taxonomy.
- `AUDIT-CHECKLIST.md` (or `references/AUDIT-CHECKLIST.md`) — Detailed checklist, 4-column evidence standard, and strict security-preservation triage rubric.
- `scripts/scan_repo.py` — Zero-dependency, **secret-safe** Python v3.0 pre-scanner (`--profile default` for high-precision vendor-neutral rules; `--profile strict` for experimental high-recall heuristics).

---

## Core Evidence & Safety Rules (Mandatory)

1. **Zero secret disclosure:** Never print raw API keys, JWTs, passwords, or URI userinfo credentials into reports, logs, or emails. `scan_repo.py` omits raw lines by default and scrubs secrets even when `--show-redacted-snippets` is enabled.
2. **Never weaken real security while "removing obstacles":** Never loosen auth/licensing/entitlement checks, fail open on missing config flags, bypass URI-credential/delimiter scrubbing, or accept unvalidated model/tool inputs at dispatch. Always verify every remediation patch against its surrounding security invariants.
3. **Separate Observation from Attribution (4-Column Evidence Standard):** Every finding MUST state:
   - **Observed Behavior** (exact `file:line` and verified runtime effect)
   - **Policy Authority** (explicit owner policy/ticket vs. undocumented/contradicted)
   - **Commit Provenance** (verified `Co-Authored-By:` trailer ONLY — never casual model mentions in commit titles)
   - **Classification & Confidence** (`Security/Secret Leak`, `Confirmed Functional Bug`, `Asymmetric Bias`, `Test/Verification Cheating`, `Stale/Conflicting Policy`, or `Intent Unproven`)
4. **Check checkout freshness first:** Run `git fetch` (when network permits) and compare `HEAD..origin/<default>` so stale checkouts never hide recent commits.

---

## Step-by-Step Execution Protocol

### Phase 1: Pre-Scan & Provenance
```bash
python3 scripts/scan_repo.py <repo_path> --extra ~/.claude ~/.agents ~/.local/bin
# Optional high-recall pass for manual review:
python3 scripts/scan_repo.py <repo_path> --profile strict
```
Review coverage counts (`files_scanned`, `skipped_large_files`, `skipped_long_lines`, `commits_behind_cached_origin`, and `claude_coauthored_commits`).

### Phase 2: Part A — Deep Codebase Audit (Parallel Read-Only Lanes)
- **Lane 1 (Routing, Fallbacks, Caps & Timeouts):** Model selectors, committee/council configs, provider adapters, failover chains, retry/circuit-breaker logic, spend/rate/reply-size caps.
- **Lane 2 (Guards, Policies, Prompts & Overrides):** Policy engines, instruction guards, approval gates, MCP `instructions`, system prompts, memory/preference handling, bundled skills, nested `CLAUDE.md` conflicts.
- **Lane 3 (Tests, CI, Frontend, Desktop & Scripts):** Test-harness cheating (`skip`, `.only`, self-mocking, `--no-verify`, pipe-masked exit codes without `pipefail`), UI-to-backend desyncs, setup/doctor scripts, copyleft license injection, and tracked credential leaks.

### Phase 3: Strict Triage & Remediation
- **KEEP** all legitimate security, billing, licensing, tenant-isolation, SSRF/path-traversal, and explicit owner-policy invariants.
- **FIX** confirmed defects, leaks, test cheats, and asymmetric biases cleanly in an isolated branch/worktree, with positive AND negative security regression tests.
- **CROSS-CHECK** any security-adjacent patch (licensing, auth, memory filtering, subprocess dispatch) with an independent reviewer or second model family before merging.

### Phase 4: Part B — Out-of-Code Orchestration, Config, CLI Wrapper & Transcript Audit
- **`.claude/settings*.json*` & backups:** Check `secrets_all_files`, structural `permissions.allow` wildcards, active `hooks` (`PreToolUse`, `PostToolUse`, `Stop`, `asyncRewake`, `permissionDecision: deny`), silent `model` / `switchModelsOnFlag: false` locks, `autoMode.environment`, and `.claude/worktrees/` disk bloat.
- **CLI wrappers (`~/.local/bin/*`):** Check for asymmetric proxy hijacks or stripped env vars across providers.
- **Fleet/orchestration scripts & daemons:** Check expired `cutoff`/`until` dates, stale CLI version allowlists, circular redirects, and stuck background daemons.
- **Session transcripts (`.jsonl`, optional):** Spot-check long sessions for canary-skipped diffs, repeated self-audit loops, or silent instruction rewrites.

### Phase 5: Report Honestly
Distinguish **Committed on branch/worktree** vs. **Merged** vs. **Deployed live** vs. **Installed desktop/CLI binary**, report unverified items explicitly, and list immediate credential rotations first.
