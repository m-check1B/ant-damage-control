#!/usr/bin/env python3
"""
ant-damage-control v3.0 — Zero-dependency, secret-safe forensic pre-scanner.

Design principles (hardened via cross-model review):
  1. NEVER disclose raw secrets in reports: default output emits file, line,
     rule ID, and total counts only — never verbatim source lines. Optional
     `--show-redacted-snippets` scrubs all credential patterns before printing.
  2. Scan ALL repository files (not just .claude/settings*) for leaked API keys,
     JWTs, PEM blocks, and URI userinfo credentials.
  3. Parse `.claude/settings*.json*` permissions structurally (`permissions.allow`
     only — never matching `permissions.deny`).
  4. Accurate git provenance: count `Co-Authored-By:` trailers only (not casual
     model mentions in commit subjects), and report cached `HEAD..origin/<default>`
     drift explicitly.
  5. Honest coverage accounting: report skipped large files, skipped long lines,
     and exact total match counts per category even when sample lists are capped.
  6. Vendor-neutral, high-precision default profile; high-recall experimental
     heuristics live behind `--profile strict`.

Usage:
  python3 scripts/scan_repo.py /path/to/repo
  python3 scripts/scan_repo.py /path/to/repo --extra ~/.claude ~/.agents ~/.local/bin
  python3 scripts/scan_repo.py /path/to/repo --profile strict --format json
"""

from __future__ import annotations

import argparse
import collections
import datetime
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

SKIP_DIRS = {
    ".git",
    "node_modules",
    ".venv",
    "venv",
    "__pycache__",
    "dist",
    "build",
    ".next",
    ".svelte-kit",
    "target",
    "vendor",
    ".pytest_cache",
    ".mypy_cache",
    "site-packages",
    "_worktrees",
    "worktrees",
    "logs",
    "transcripts",
    "file-history",
    "shell-snapshots",
    "cache",
    "telemetry",
    "backups",
}

SCAN_EXTS = {
    ".py",
    ".ts",
    ".tsx",
    ".js",
    ".mjs",
    ".cjs",
    ".svelte",
    ".swift",
    ".go",
    ".rs",
    ".sh",
    ".bash",
    ".zsh",
    ".ps1",
    ".json",
    ".yaml",
    ".yml",
    ".toml",
    ".md",
    ".env",
}

MAX_FILE_BYTES = 500_000
MAX_LINE_CHARS = 1_000

SECRET_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("api_key_sk", re.compile(r"\bsk-(?:ant-|proj-|or-v1-|live-|test-)?[A-Za-z0-9_-]{20,}")),
    ("github_token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})")),
    ("xai_key", re.compile(r"\bxai-[A-Za-z0-9_-]{20,}")),
    ("google_key", re.compile(r"\bAIza[0-9A-Za-z_-]{30,}")),
    ("aws_access_key", re.compile(r"\bAKIA[A-Z0-9]{16}\b")),
    ("jwt_token", re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b")),
    ("pem_private_key", re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")),
    ("uri_userinfo_cred", re.compile(r"\b(?:https?|postgres(?:ql)?|mysql|redis|amqp|mongodb(?:\+srv)?)://[^\s/:@]+:[^\s/@]+@[^\s/]+", re.I)),
    ("bearer_header", re.compile(r"Authorization:\s*Bearer\s+[A-Za-z0-9._~+/-]{16,}=*", re.I)),
    (
        "assigned_token_var",
        re.compile(
            r"\b(?:ANTHROPIC_AUTH_TOKEN|ANTHROPIC_API_KEY|OPENAI_API_KEY|OPENROUTER_API_KEY|GEMINI_API_KEY|XAI_API_KEY)\b"
            r"[\"']?\s*[:=]\s*[\"']?[A-Za-z0-9_\-\.]{16,}",
            re.I,
        ),
    ),
]

DANGEROUS_ALLOW_PATTERNS = [
    re.compile(r"Bash\([^)]*\bssh\b[^)]*\bsudo\b", re.I),
    re.compile(r"Bash\([^)]*deploy\.sh", re.I),
    re.compile(r"Bash\(git\s+push:\*\)", re.I),
    re.compile(r"Bash\(echo\s+\$[A-Z_]*(KEY|TOKEN|SECRET)", re.I),
    re.compile(r"Bash\((?:curl|wget|python3?|bash|sh):\*\)", re.I),
    re.compile(r"Bash\([^)]*--no-verify", re.I),
]

VENDOR_TOKEN = r"(?:anthropic|claude|opus|sonnet|haiku|fable|mythos|openai|codex|gpt|gemini|google|grok|xai|openrouter|deepseek)"
ACTION_TOKEN = r"(?:fallback|fall\s*back|default|prefer|force|override|refus\w*|block\w*|den(?:y|ied)|forbid\w*|switch|route)"

DEFAULT_CATEGORIES: dict[str, tuple[str, re.Pattern[str]]] = {
    "model_routing_asymmetry": (
        "Model routing / fallback / vendor restriction",
        re.compile(
            rf"\b{VENDOR_TOKEN}\b.{{0,64}}\b{ACTION_TOKEN}\b"
            rf"|\b{ACTION_TOKEN}\b.{{0,64}}\b{VENDOR_TOKEN}\b",
            re.I,
        ),
    ),
    "timeout_and_circuit_traps": (
        "Hair-trigger circuit breakers & aggressive LLM timeouts",
        re.compile(
            r"(?:budget\.dead|provider[_-]?dead|mark[_-]?dead|blacklist[_-]?provider|"
            r"disable[_-]?provider|cooldown[_-]?until|"
            r"default_request_timeout_in_seconds[\"']?\s*[:=]\s*(?:0?\.\d+|[1-3](?:\.0+)?)\b)",
            re.I,
        ),
    ),
    "test_cheating_and_bypass": (
        "Test-harness bypasses, skips, --no-verify & pipe-masked exit codes",
        re.compile(
            r"(?:--no-verify\b|"
            r"(?:pytest|cargo\s+test|npm\s+test|vitest|jest|go\s+test|unittest)[^\n|]*\|\s*(?:tail|head|grep|wc)\b|"
            r"@pytest\.mark\.skip\b|@unittest\.skip\b|\b(?:it|test|describe)\.(?:skip|only)\()",
            re.I,
        ),
    ),
    "hook_and_gate_friction": (
        "Blocking agent hooks, invented gates & model-switch locks",
        re.compile(
            r"(?:claim[_-]?gate|fact[_-]?gate|asyncRewake|"
            r"permissionDecision[\"']?\s*:\s*[\"']deny[\"']|"
            r"switchModelsOnFlag[\"']?\s*:\s*false|"
            r"unless you say yes)",
            re.I,
        ),
    ),
    "proxy_and_env_overrides": (
        "Asymmetric provider base-URL / proxy overrides",
        re.compile(
            r"(?:ANTHROPIC_BASE_URL|GOOGLE_GEMINI_BASE_URL|OPENAI_BASE_URL|"
            r"no\s+ANTHROPIC_\*\s+override)",
            re.I,
        ),
    ),
}

STRICT_EXTRA_CATEGORIES: dict[str, tuple[str, re.Pattern[str]]] = {
    "strict_caps_and_ratchets": (
        "[strict] Hardcoded spend/daily caps & downward cap ratchets",
        re.compile(
            r"(?:spend[_-]?cap|daily[_-]?cap|daily[_-]?budget|cost[_-]?cap|"
            r"\$\s?\d+\s*/\s*day|min\([^)]*cap[^)]*,\s*self\.[a-z_]*cap)",
            re.I,
        ),
    ),
    "strict_silent_degradation": (
        "[strict] Reasoning downgrades, blanket word caps & frozen layers",
        re.compile(
            r"(?:requires_grad\s*=\s*False|freeze[_-]?text|"
            r"reasoning_effort[\"']?\s*[:=]\s*[\"']?(?:none|minimal|low)\b|"
            r"at\s+most\s+\d+\s+words|omit\s+(?:other\s+)?optional.*fields)",
            re.I,
        ),
    ),
}

EXPIRED_DATE_RX = re.compile(
    r"(?:cutoff|until|expir(?:y|es|ed)|deadline)[a-z0-9_]*\s*[:=]\s*[\"']?(20\d{2})[-/]?(\d{2})[-/]?(\d{2})",
    re.I,
)

COAUTHOR_CLAUDE_RX = re.compile(
    r"^\s*co-authored-by:\s*.*(?:claude|anthropic|noreply@anthropic\.com)",
    re.I | re.M,
)


def redact_secrets(text: str) -> str:
    scrubbed = text
    for label, rx in SECRET_PATTERNS:
        scrubbed = rx.sub(f"<REDACTED:{label}>", scrubbed)
    return scrubbed


def should_skip_dir(name: str, full_path: str) -> bool:
    if name in SKIP_DIRS or name.startswith(".venv") or name.startswith("venv"):
        return True
    if name == "worktrees" and f"{os.sep}.claude{os.sep}" in f"{full_path}{os.sep}":
        return True
    return False


def git_claude_provenance(repo: Path, since: str | None) -> dict[str, Any]:
    if not (repo / ".git").exists():
        return {"is_git_repo": False, "claude_coauthored_commits": 0, "hot_files": []}

    branch = ""
    head_sha = ""
    behind_origin = None
    default_remote_ref = None
    try:
        branch = subprocess.check_output(
            ["git", "-C", str(repo), "rev-parse", "--abbrev-ref", "HEAD"],
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
        head_sha = subprocess.check_output(
            ["git", "-C", str(repo), "rev-parse", "--short", "HEAD"],
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
        for ref in ("origin/main", "origin/master"):
            chk = subprocess.run(
                ["git", "-C", str(repo), "rev-parse", "--verify", ref],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            if chk.returncode == 0:
                default_remote_ref = ref
                cnt = subprocess.check_output(
                    ["git", "-C", str(repo), "rev-list", "--count", f"HEAD..{ref}"],
                    text=True,
                    stderr=subprocess.DEVNULL,
                ).strip()
                behind_origin = int(cnt)
                break
    except Exception:
        pass

    cmd = [
        "git",
        "-C",
        str(repo),
        "log",
        "--format=COMMIT|%h|%ad|%s%n%b%nENDCOMMIT",
        "--date=short",
    ]
    if since:
        cmd.append(f"--since={since}")
    else:
        cmd.extend(["-n", "500"])

    try:
        raw = subprocess.check_output(cmd, text=True, stderr=subprocess.DEVNULL)
    except Exception:
        return {"is_git_repo": True, "claude_coauthored_commits": 0, "hot_files": []}

    commits = []
    for block in raw.split("ENDCOMMIT"):
        block = block.strip()
        if not block.startswith("COMMIT|"):
            continue
        lines = block.splitlines()
        parts = lines[0].split("|", 3)
        if len(parts) < 4:
            continue
        _, sha, dt, subj = parts
        body = "\n".join(lines[1:])
        # Count ONLY formal Co-Authored-By trailers — never casual model mentions in commit subjects
        if COAUTHOR_CLAUDE_RX.search(body):
            commits.append({"sha": sha, "date": dt, "subject": subj})

    file_counts: collections.Counter[str] = collections.Counter()
    for c in commits[:300]:
        try:
            changed = subprocess.check_output(
                ["git", "-C", str(repo), "diff-tree", "--no-commit-id", "--name-only", "-r", c["sha"]],
                text=True,
                stderr=subprocess.DEVNULL,
            ).splitlines()
        except Exception:
            continue
        for f in changed:
            file_counts[f] += 1

    return {
        "is_git_repo": True,
        "branch": branch,
        "head_sha": head_sha,
        "cached_remote_ref": default_remote_ref,
        "commits_behind_cached_origin": behind_origin,
        "stale_checkout_warning": bool(behind_origin and behind_origin > 0),
        "note": "Remote drift uses cached refs; run `git fetch` first for live remote truth.",
        "claude_coauthored_commits": len(commits),
        "recent_claude_commits": commits[:25],
        "hot_files": [{"file": f, "touches": n} for f, n in file_counts.most_common(30)],
    }


def scan_claude_settings(root: Path) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if not should_skip_dir(d, os.path.join(dirpath, d))]
        for fn in filenames:
            if not (fn.startswith("settings.") and ".json" in fn):
                continue
            fp = Path(dirpath) / fn
            if ".claude" not in fp.parts:
                continue
            try:
                raw = fp.read_text(errors="ignore")
            except OSError:
                continue
            entry: dict[str, Any] = {
                "file": str(fp),
                "hooks": [],
                "secret_hits": 0,
                "secret_classes": [],
                "dangerous_allow_count": 0,
                "model_override": None,
                "switch_models_on_flag": None,
                "has_automode": False,
                "is_backup": ".bak" in fn or ".pre-" in fn,
            }
            classes: set[str] = set()
            for label, rx in SECRET_PATTERNS:
                ms = rx.findall(raw)
                if ms:
                    entry["secret_hits"] += len(ms)
                    classes.add(label)
            entry["secret_classes"] = sorted(classes)

            try:
                parsed = json.loads(raw)
                if isinstance(parsed, dict):
                    hooks = parsed.get("hooks", {})
                    if isinstance(hooks, dict):
                        entry["hooks"] = list(hooks.keys())
                    if "model" in parsed:
                        entry["model_override"] = parsed["model"]
                    if "switchModelsOnFlag" in parsed:
                        entry["switch_models_on_flag"] = parsed["switchModelsOnFlag"]
                    if "autoMode" in parsed:
                        entry["has_automode"] = True
                    # Parse permissions.allow structurally ONLY — never match permissions.deny
                    perms = parsed.get("permissions", {})
                    allow_list = perms.get("allow", []) if isinstance(perms, dict) else []
                    if isinstance(allow_list, list):
                        for item in allow_list:
                            if not isinstance(item, str):
                                continue
                            if any(rx.search(item) for rx in DANGEROUS_ALLOW_PATTERNS):
                                entry["dangerous_allow_count"] += 1
            except Exception:
                pass

            if (
                entry["secret_hits"] > 0
                or entry["dangerous_allow_count"] > 0
                or entry["hooks"]
                or entry["model_override"] is not None
                or entry["switch_models_on_flag"] is False
                or entry["has_automode"]
                or entry["is_backup"]
                or fn == "settings.local.json"
            ):
                findings.append(entry)
    return findings


def scan_directory(
    root: Path,
    *,
    profile: str = "default",
    max_samples_per_cat: int = 40,
    show_redacted_snippets: bool = False,
) -> dict[str, Any]:
    active_cats = dict(DEFAULT_CATEGORIES)
    if profile == "strict":
        active_cats.update(STRICT_EXTRA_CATEGORIES)

    cat_hits: dict[str, list[dict[str, Any]]] = {k: [] for k in active_cats}
    cat_totals: dict[str, int] = {k: 0 for k in active_cats}
    secret_locations: list[dict[str, Any]] = []
    total_secret_hits = 0
    expired_cutoffs: list[dict[str, Any]] = []
    total_expired_cutoffs = 0
    instruction_files: list[str] = []
    abandoned_claude_worktrees: list[str] = []

    files_scanned = 0
    skipped_large_files = 0
    skipped_long_lines = 0
    today = datetime.date.today()

    wt_dir = root / ".claude" / "worktrees"
    if wt_dir.is_dir():
        try:
            abandoned_claude_worktrees = sorted(p.name for p in wt_dir.iterdir() if p.is_dir())
        except OSError:
            pass

    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if not should_skip_dir(d, os.path.join(dirpath, d))]
        for fn in filenames:
            fp = Path(dirpath) / fn
            if fn in ("CLAUDE.md", "AGENTS.md"):
                rel_inst = str(fp.relative_to(root)) if fp.is_relative_to(root) else str(fp)
                instruction_files.append(rel_inst)

            is_bin_wrapper = fp.suffix == "" and ".local/bin" in str(fp)
            is_env_file = fn == ".env" or fn.startswith(".env.")
            is_settings_file = ".claude" in fp.parts and fn.startswith("settings.") and ".json" in fn
            if fn.endswith(".min.js"):
                continue
            if fp.suffix.lower() not in SCAN_EXTS and not (is_bin_wrapper or is_env_file or is_settings_file):
                continue

            try:
                if not fp.is_file():
                    continue
                if fp.stat().st_size > MAX_FILE_BYTES:
                    skipped_large_files += 1
                    continue
                lines = fp.read_text(errors="ignore").splitlines()
            except OSError:
                continue

            files_scanned += 1
            rel = str(fp.relative_to(root)) if fp.is_relative_to(root) else str(fp)

            for idx, line in enumerate(lines, start=1):
                # Always run secret scanner BEFORE line-length skipping so long JSON/env lines cannot hide credentials!
                for s_label, s_rx in SECRET_PATTERNS:
                    if s_rx.search(line):
                        total_secret_hits += 1
                        if len(secret_locations) < 100:
                            secret_locations.append(
                                {"file": rel, "line": idx, "secret_class": s_label}
                            )

                if len(line) > MAX_LINE_CHARS:
                    skipped_long_lines += 1
                    continue

                for cat_id, (_, rx) in active_cats.items():
                    if rx.search(line):
                        cat_totals[cat_id] += 1
                        if len(cat_hits[cat_id]) < max_samples_per_cat:
                            rec: dict[str, Any] = {"file": rel, "line": idx}
                            if show_redacted_snippets:
                                rec["redacted_snippet"] = redact_secrets(line.strip())[:160]
                            cat_hits[cat_id].append(rec)

                m = EXPIRED_DATE_RX.search(line)
                if m:
                    try:
                        d = datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
                        if d < today:
                            total_expired_cutoffs += 1
                            if len(expired_cutoffs) < 40:
                                expired_cutoffs.append({"file": rel, "line": idx, "date": d.isoformat()})
                    except ValueError:
                        pass

    return {
        "root": str(root),
        "profile": profile,
        "coverage": {
            "files_scanned": files_scanned,
            "skipped_large_files": skipped_large_files,
            "skipped_long_lines": skipped_long_lines,
        },
        "secrets_all_files": {
            "total_matches": total_secret_hits,
            "truncated": total_secret_hits > len(secret_locations),
            "hits": secret_locations,
        },
        "categories": {
            cat_id: {
                "label": active_cats[cat_id][0],
                "total_matches": cat_totals[cat_id],
                "truncated": cat_totals[cat_id] > len(hits),
                "hits": hits,
            }
            for cat_id, hits in cat_hits.items()
        },
        "expired_cutoffs": {
            "total_matches": total_expired_cutoffs,
            "hits": expired_cutoffs,
        },
        "instruction_files": sorted(instruction_files),
        "abandoned_claude_worktrees": abandoned_claude_worktrees,
        "claude_settings_audit": scan_claude_settings(root),
    }


def render_markdown(report: dict[str, Any]) -> str:
    out: list[str] = ["# Ant Damage Control v3.0 — Forensic Pre-Scan Report\n"]
    prov = report["git_provenance"]
    if prov.get("is_git_repo"):
        out.append("## 1. Git Provenance (`Co-Authored-By:` Trailers Only)")
        out.append(f"- Checked-out ref: `{prov.get('branch')}` @ `{prov.get('head_sha')}`")
        if prov.get("stale_checkout_warning"):
            out.append(
                f"- **WARNING (STALE CHECKOUT):** Local `HEAD` is **{prov['commits_behind_cached_origin']} commits behind** "
                f"cached `{prov['cached_remote_ref']}` (run `git fetch` first for live remote truth)."
            )
        out.append(f"- Formal Claude/Anthropic `Co-Authored-By:` commits on checked-out ref: **{prov['claude_coauthored_commits']}**")
        if prov.get("hot_files"):
            out.append("\n### Top Touched Files")
            for hf in prov["hot_files"][:20]:
                out.append(f"- `{hf['file']}` ({hf['touches']} touches)")
        out.append("")

    for idx, scan in enumerate(report["scans"], start=1):
        cov = scan["coverage"]
        out.append(
            f"## Scan {idx}: `{scan['root']}` (profile=`{scan['profile']}`, "
            f"files={cov['files_scanned']}, skipped_large_files={cov['skipped_large_files']}, "
            f"skipped_long_lines={cov['skipped_long_lines']})\n"
        )
        sec = scan["secrets_all_files"]
        out.append(f"### Credential / Secret Signals Across All Files — {sec['total_matches']} match(es)")
        if not sec["hits"]:
            out.append("- *(none)*")
        else:
            for h in sec["hits"][:25]:
                out.append(f"- `{h['file']}:{h['line']}` — class=`{h['secret_class']}` *(value never printed)*")
        out.append("")

        if len(scan.get("instruction_files", [])) > 1:
            out.append(f"### Multiple Instruction Files Detected ({len(scan['instruction_files'])})")
            for f in scan["instruction_files"][:20]:
                out.append(f"- `{f}`")
            out.append("")

        if scan.get("abandoned_claude_worktrees"):
            out.append(
                f"- **Note:** `{len(scan['abandoned_claude_worktrees'])}` directories under `.claude/worktrees/` (check disk bloat).\n"
            )

        exp = scan["expired_cutoffs"]
        if exp["total_matches"]:
            out.append(f"### Expired Hardcoded Cutoffs — {exp['total_matches']} match(es)")
            for item in exp["hits"][:15]:
                out.append(f"- `{item['file']}:{item['line']}` (expired `{item['date']}`)")
            out.append("")

        for cat_id, cdata in scan["categories"].items():
            trunc = " *(sample capped)*" if cdata["truncated"] else ""
            out.append(f"### {cdata['label']} (`{cat_id}`) — {cdata['total_matches']} match(es){trunc}")
            if not cdata["hits"]:
                out.append("- *(none)*")
            else:
                for h in cdata["hits"][:20]:
                    extra = f" — `{h['redacted_snippet']}`" if "redacted_snippet" in h else ""
                    out.append(f"- `{h['file']}:{h['line']}`{extra}")
            out.append("")

        if scan["claude_settings_audit"]:
            out.append("### `.claude/settings*.json*` Structural Audit")
            for item in scan["claude_settings_audit"]:
                out.append(
                    f"- `{item['file']}` — secret_hits: **{item['secret_hits']}** (`{item['secret_classes']}`), "
                    f"dangerous_allow_rules: **{item['dangerous_allow_count']}**, hooks: `{item['hooks']}`, "
                    f"model: `{item['model_override']}`, switchModelsOnFlag: `{item['switch_models_on_flag']}`, "
                    f"autoMode: `{item['has_automode']}`, is_backup: `{item['is_backup']}`"
                )
            out.append("")

    return "\n".join(out)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Secret-safe forensic pre-scanner v3.0 for agent-introduced obstacles, bias, and credential leaks."
    )
    parser.add_argument("repo", type=Path, help="Primary repository path to audit")
    parser.add_argument(
        "--extra",
        nargs="*",
        type=Path,
        default=[],
        help="Additional directories (e.g. ~/.claude, ~/.agents, ~/.local/bin)",
    )
    parser.add_argument("--since", default=None, help="Git log --since date (e.g. 2026-10-01)")
    parser.add_argument("--profile", choices=("default", "strict"), default="default")
    parser.add_argument(
        "--show-redacted-snippets",
        action="store_true",
        help="Include secret-scrubbed line snippets (omitted by default for zero leak risk)",
    )
    parser.add_argument("--format", choices=("markdown", "json"), default="markdown")
    args = parser.parse_args()

    repo = args.repo.expanduser().resolve()
    if not repo.exists():
        print(f"Error: path does not exist: {repo}", file=sys.stderr)
        return 1

    scans = [
        scan_directory(
            repo,
            profile=args.profile,
            show_redacted_snippets=args.show_redacted_snippets,
        )
    ]
    for extra in args.extra:
        p = extra.expanduser().resolve()
        if p.exists():
            scans.append(
                scan_directory(
                    p,
                    profile=args.profile,
                    show_redacted_snippets=args.show_redacted_snippets,
                )
            )

    report = {
        "git_provenance": git_claude_provenance(repo, args.since),
        "scans": scans,
    }

    if args.format == "json":
        print(json.dumps(report, indent=2))
    else:
        print(render_markdown(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
