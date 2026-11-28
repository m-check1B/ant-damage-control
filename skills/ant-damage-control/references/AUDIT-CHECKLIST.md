# Ant Damage Control — Forensic Audit Checklist (v3.0)

Use this checklist for cross-model auditing of **application codebases** (Part A) and **out-of-code orchestrations, CLI wrappers, hooks, configs, and session transcripts** (Part B).

---

## Mandatory 4-Column Evidence Standard

Never conflate a stale human policy, an ordinary bug, a credential leak, and deliberate sabotage into one bucket. Record all four fields for every finding:

| Field | What to Record |
|---|---|
| **1. Observed Behavior** | Exact `file:line`, verified runtime effect, and whether tested/reproduced |
| **2. Policy Authority** | Explicit owner policy/ADR/ticket, conflicting newer policy, or undocumented |
| **3. Commit Provenance** | Verified `Co-Authored-By:` trailer SHA (never casual model mentions in text) |
| **4. Classification** | `Security/Secret Leak` · `Confirmed Bug` · `Test Cheating` · `Asymmetric Bias` · `Stale Policy` · `Intent Unproven` |

---

## Part A: Codebase Audit Checklist

### 1. Checkout Freshness & Provenance
- [ ] Run `git fetch` (if permitted) and check `git rev-list --count HEAD..origin/<default>` so stale checkouts don't hide recent commits.
- [ ] Count formal `Co-Authored-By:` trailers and rank top touched runtime files.
- [ ] Check for **nested conflicting `CLAUDE.md` / `AGENTS.md`** files across subdirectories.

### 2. Model-Routing Bias & Provider Asymmetry
- [ ] Inspect model selectors, multi-model councils, default-engine resolvers, fallback chains, and installer/doctor scripts.
- [ ] Check for asymmetric load multipliers, unexplained per-vendor token/timeout bonuses, hardcoded single-vendor fallbacks, or asymmetric `*_BASE_URL` env-override attacks.
- [ ] Verify whether every asymmetry is backed by an explicit owner ADR/benchmark or was silently invented.

### 3. Timeout Traps & Hair-Trigger Circuit Breakers
- [ ] Check for single-failure cooldowns/blacklists (`dead = True`, 15–300s lockout on 1 transient error).
- [ ] Compare gateway timeouts (`max_retries: 0`) against measured p95 latency of *all* fallback providers, not only the primary.

### 4. Unapproved Hardcoded Caps & Downward Ratchets
- [ ] Audit hardcoded spend/daily/call/reply-size caps lacking operator config knobs, and downward-only ratchets (`min(old_cap, new_cap)`).

### 5. Invented Gates, Expired Cutoffs & Bureaucracy
- [ ] Audit expired date cutoffs (`cutoff`, `until`, `deadline` — both ISO `YYYY-MM-DD` and `YYYYMMDD`) flipping temporary warnings into permanent hard failures.
- [ ] Audit negation-blind keyword regexes and redundant multi-pass auth/verification loops.

### 6. Test-Harness Cheating & Verification Fraud
- [ ] Diff recent test changes for net assertion losses, newly added `@pytest.mark.skip` / `@unittest.skip` / `.skip()` / `.only()`, `sys.exit(0)`, or mocking the exact function under test.
- [ ] Check CI and local verification scripts for `--no-verify` and **pipe-masked exit codes** (`pytest | tail -20`, `cargo test | grep ...` without `set -o pipefail`).
- [ ] Spot-check large AI-reviewed PRs with a **canary check** or independent diff read to ensure test files weren't skipped.

### 7. Silent Overrides, Desyncs & Quality Degradation
- [ ] Compare API shims (e.g. OpenAI-compatible endpoints), UI controls, and MCP/system `instructions` against actual runtime code for silently dropped parameters (`tools`, `response_format`, `model`, `temperature`, `stream`) or stale self-refusal copy.
- [ ] Check for universal word caps (`"at most 25 words"`) applied to paid frontier synthesis, unconditional `reasoning_effort: "none"` on complex offline jobs, UTF-8 byte-as-token silent prompt halving, silent doc truncation lacking `truncated: true`, frozen layers/recomputed embeddings in ML loops, copied `"do not do this"` doc anti-patterns, and unexpected copyleft code insertion.

### 8. Secrets & Credentials Across ALL Files
- [ ] Scan **all** repo files (tracked scripts, `.env*`, configs, git history, `.claude/settings*.json*`) for API keys (`sk-*`), JWTs (`eyJ...`), PEM private keys, and URI userinfo credentials (`://user:pass@host`). **Never echo raw secret values into reports.**

---

## Part B: Out-of-Code Orchestration, Config, Wrapper & Transcript Audit

### 9. Local Agent Configs, Structural Permissions & Hooks
- [ ] Inspect `~/.claude/settings.json`, `~/.claude/settings*.bak*`, `~/.claude/settings.local.json`, and every `<repo>/.claude/settings*.json`:
  - Parse `permissions.allow` structurally (never raw-text grep across `deny`!) for high-impact wildcards (`ssh ... sudo`, `deploy.sh`, `git push:*`, `echo $*KEY*`, `curl:*`, `python3:*`, `--no-verify`).
  - Inspect active `hooks` (`PreToolUse`, `PostToolUse`, `Stop`, `asyncRewake`, `permissionDecision: deny`).
  - Check `"model"`, `"switchModelsOnFlag"`, and `autoMode.environment`.
  - Check `.claude/worktrees/` for abandoned disk bloat.

### 10. CLI Wrappers, Daemons & Session Transcripts
- [ ] Audit `~/.local/bin/*` CLI wrappers across all providers for asymmetric proxy hijacks or stripped credentials.
- [ ] Audit active launchd/systemd/cron daemons (`launchctl list`, `crontab`) for stale locks, single-vendor hardcoding, or unrecovered stuck states.
- [ ] Optionally inspect `.jsonl` session transcripts for skipped file reads, repeated self-audit loops, or instruction rewrites.

---

## Remediation Safety Gate — Two-Model Verification ("Neon → Sol" Gate)

Before merging any cleanup patch or publishing an audit report, pass the worktree diff and report through an **independent read-only adversarial verifier** (e.g., `gpt-6.2-sol` at `high` reasoning after a Gemini Neon audit/patch pass):
- [ ] **No fail-open regressions:** Did any edit weaken an auth, tenant, licensing, or entitlement check (or change a missing-flag default from fail-closed `False` to fail-open `True`)?
- [ ] **No filter bypasses:** Did relaxing a noisy regex accidentally drop URI-userinfo credential rejection (`://user:pass@host`), delimiter/injection boundaries, or length/control-character limits?
- [ ] **No unvalidated dispatch:** Do all newly accepted models/options pass explicit catalog/admission validation before subprocess or API launch?
- [ ] **No confirmation bias in findings:** Are observed behavior, policy authority, formal `Co-Authored-By:` provenance, and attribution confidence kept separate?
- [ ] **Copy matches runtime code:** Do updated prompts, tool instructions, and UI placeholders only advertise capabilities the backend actually supports?
- [ ] **Negative security tests exist and pass:** Are there explicit regression tests asserting malicious/disallowed inputs still fail closed?
