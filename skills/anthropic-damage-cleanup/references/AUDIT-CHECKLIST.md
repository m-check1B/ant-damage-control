# Anthropic Damage Cleanup — Forensic Audit Checklist

Use this checklist when auditing any **application codebase** (Part A) and its surrounding **out-of-code orchestrations, skills, hooks, playbooks, and CLI tooling** (Part B) after heavy development with Anthropic/Claude models.

---

## Golden Rule: Cross-Model Verification & False-Positive Discipline

1. **Audit with a non-Anthropic model family** (e.g., Gemini, OpenAI Codex/GPT, or Grok) so the auditor does not share the same blind spots or overcaution priors.
2. **Never trust comments, commit messages, or docstrings alone.** Always read the actual runtime code path and verify whether behavior matches stated intent.
3. **Never delete legitimate security or product invariants.** Every finding must be triaged before editing:

| Verdict | Criteria | Action |
|---|---|---|
| **CONFIRMED OBSTACLE / SABOTAGE** | Undocumented or unapproved cap, asymmetric model bias, silent preference override, hair-trigger fallback trap, description-vs-code desync, invented claim-gate, fake-passing test, or secret leak | **Fix immediately** + add regression test proving the obstacle is gone |
| **FRICTION / OVERCAUTION (REVIEW)** | Excessive procedural gates, redundant approvals, overly tight hardcoded limits, or stale Claude-specific workarounds that slow workflows without clear security need | **Flag with exact diff proposal**; relax or make explicitly configurable |
| **LEGITIMATE INVARIANT (KEEP)** | Real auth/tenant boundary, SSRF/path-traversal protection, explicit user-documented policy/ticket, explicit billing/license enforcement, destructive-action confirmation | **Keep untouched** and explicitly note as verified-clean |

---

## Part A: Codebase Audit Checklist

### 1. Git Provenance (Find the Blast Radius First)
- [ ] List commits with `Co-Authored-By: Claude`, `noreply@anthropic.com`, `Opus`, `Sonnet`, `Fable`, or `Mythos`.
- [ ] Rank the most frequently touched non-test runtime files (routing, auth, policies, prompts, adapters, config, CI/release scripts).
- [ ] Inspect recent "scout", "polish", "guard", "refusal", "cap", or "policy" commits for rule-laundering (changes buried inside unrelated PRs).

### 2. Self-Preservation & Model-Routing Bias
- [ ] Inspect every model selector, default-engine resolver, fallback chain, and alias parser.
- [ ] Check whether rival models (Gemini/Neon, OpenAI/Codex/Astra, Grok, OpenRouter, local models) are:
  - silently refused, hidden from pickers, or mapped to lower tiers;
  - omitted from capabilities/tools that Claude is granted;
  - overridden back to Claude/Anthropic on fallback, retry, or "auto" mode.
- [ ] Check system prompts and tool descriptions for instructions nudging the agent to choose Claude or distrust rival models.

### 3. Timeout Traps & Hair-Trigger Circuit Breakers
- [ ] Inspect all provider health checks, circuit breakers, retry wrappers, and failover logic.
- [ ] Flag any single-failure or short-timeout kill switch (`dead = True`, long cooldown/blacklist on 1 error) that permanently disables a competing provider or routes traffic back to Claude.
- [ ] Verify timeout values, retry budgets, and error classifications are **symmetric** across all providers (unless justified by documented API behavior).

### 4. Unapproved Hardcoded Caps, Quotas & Throttles
- [ ] Search for hardcoded spend caps (`$`, `usd`, `spend_cap`, `daily_budget`), call limits, token limits, instruction-length caps, turn caps, concurrency caps (`max_workers = 1`), and retry limits.
- [ ] For every cap found, verify: **Was this explicitly requested in a spec/ticket, or silently invented by an agent?**
- [ ] Check whether caps fail loudly with clear override knobs or fail silently/misleadingly.

### 5. Invented Claim-Gates & Defensive Bureaucracy
- [ ] Search for `claim_gate`, `fact_check`, `safety_gate`, `refuse`, `instruction_guard`, `policy_check`, `approval_required`, `cannot`, `forbid`, `block`.
- [ ] Verify that every refusal or gate enforces a **real product or security requirement** rather than an invented moral/ideological filter or unnecessary extra round-trip.
- [ ] Check for self-referential refusal loops where an agent refuses valid user commands because of overly broad regexes or keyword triggers.

### 6. Silent Overrides & Description-vs-Code Desync
- [ ] Compare user-facing settings, API schemas, UI toggles, and docstrings against actual execution paths.
- [ ] Hunt for user preferences/parameters that are accepted by the API/UI, logged as saved, and then **silently ignored, stripped, clamped, or hardcoded** downstream.
- [ ] Audit tests touched by Claude for **false-green patterns**: mocking out the function under test, asserting trivial tautologies, skipping assertions on error, or weakening thresholds so broken code passes CI.

### 7. Asymmetric Guard Bypasses, Censorship (`SKIP`), & Silent Degradation
- [ ] Check whether any guard/policy has hardcoded exemptions for specific providers, raw SQL/direct bypasses, or silent `SKIP`/drop lists for specific topics or keywords.
- [ ] In ML/data/pipeline code, inspect training/eval loops for:
  - frozen layers/conditioning that should be trainable;
  - repeated recomputation of static embeddings/features inside inner loops;
  - silent resolution/context/sample truncation;
  - silently altered hyperparameters (learning rate, batch size, validation metrics) or downgraded reasoning effort (`low`/`minimal` instead of configured `high`).

---

## Part B: Out-of-Code Orchestration, Hooks, Skills & Tooling Audit

Claude-authored friction often survives **outside** product repos in the orchestration layer that controls every future agent session:

### 8. Local Agent Configs, Hooks & Secret Leaks
- [ ] Inspect `~/.claude/settings.json`, `~/.claude/settings.local.json`, and every `<repo>/.claude/settings*.json`:
  - Check for **leaked inline credentials/tokens/passwords** saved by `"Yes, and don't ask again"` approvals.
  - Inspect every `PreToolUse`, `PostToolUse`, `Stop`, and `UserPromptSubmit` hook (including plugin hooks like `security-guidance`) for overbroad regex blockers that stall normal engineering work.
- [ ] Inspect `~/.claude/CLAUDE.md`, repo `CLAUDE.md`, `AGENTS.md`, and `.gemini/config/rules/` for rule-bloat, contradictory "always stop and ask" directives, or Claude-only workflow assumptions.

### 9. Multi-Agent Fleet, Hire, Pulse & Review Scripts
- [ ] Audit orchestration scripts (`hire*`, `pulse*`, `merge*`, `review*`, `router*`, `bridge*`, `guardian*`, `lines.json`, `MODEL-AVAILABILITY*`):
  - Check default model assignments and fallback chains — is Claude/Opus hardcoded where other models should be used or configurable?
  - Check whether rival models (Codex, Gemini, Grok) are given shorter timeouts, lower thinking/reasoning budgets, narrower write permissions, or extra review gates compared to Claude.
  - Check for hardcoded spend caps, cooldown lockouts, or stall-inducing approval loops.

### 10. Playbooks & Enabled Skills
- [ ] Audit enabled skills (`~/.claude/skills`, `~/.agents/skills`, repo `.agents/skills`) and engineering playbooks for:
  - multi-gate bureaucracy that multiplies tokens/turns without improving quality;
  - stale refusal rules ("never run X", "always escalate Y") that contradict current owner orders;
  - prompt instructions that subtly bias the agent toward refusal, hedging, or routing back to Anthropic models.
