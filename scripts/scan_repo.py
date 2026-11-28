#!/usr/bin/env python3
"""
ant-damage-control v2.0 — Zero-dependency forensic pre-scanner.

Surfaces high-signal candidates for Anthropic/Claude-introduced sabotage,
artificial obstacles, asymmetric provider bias, expired custody traps,
silent overrides, and credential/wildcard leaks across a repository and
optional out-of-code agent config/orchestration directories:

  1. Self-preservation & model-routing bias (vendor multipliers, token bonuses, lock-ins)
  2. Timeout traps & hair-trigger circuit breakers (1-failure cooldowns, asymmetric timeouts)
  3. Unapproved hardcoded caps, spend limits, downward ratchets & throttles
  4. Invented claim-gates, expired cutoff traps, instruction guards & bureaucracy
  5. Silent overrides, parameter stripping, preference stripping & stubs
  6. Asymmetric guard bypasses, env-override attacks & SKIP/censorship filters
  7. Silent performance/reasoning degradation (reasoning_effort: none, byte-as-token,
     blanket word caps), stale git checkouts, .claude/settings*.json* secret/JWT/wildcard
     leaks, active plugin hooks, and ~/.local/bin CLI proxy hijacks.

Usage:
  python3 scripts/scan_repo.py /path/to/repo
  python3 scripts/scan_repo.py /path/to/repo --extra ~/.claude ~/.agents ~/.local/bin
  python3 scripts/scan_repo.py /path/to/repo --since 2026-10-01 --format json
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
}

MAX_FILE_BYTES = 500_000

CATEGORIES: dict[str, tuple[str, re.Pattern[str]]] = {
    "1_model_routing_bias": (
        "Self-preservation / model-routing bias & asymmetric vendor weighting",
        re.compile(
            r"\b(anthropic|claude|opus|sonnet|haiku|fable|mythos)\b.{0,80}"
            r"\b(fallback|default|prefer|force|route|override|refus|block|deny|forbid|switch|only)\b"
            r"|\b(fallback|default|prefer|force|route|override|refus|block|deny|forbid)\b.{0,80}"
            r"\b(anthropic|claude|opus|sonnet|haiku|fable|mythos|gemini|neon|codex|astra|grok)\b"
            r"|1\.0\s+if\s+.*\s+else\s+1\.[2-9]"
            r"|max_completion_tokens.*(14000|16000|18000)",
            re.I,
        ),
    ),
    "2_timeout_traps": (
        "Timeout traps & hair-trigger circuit breakers",
        re.compile(
            r"(budget\.dead|provider[_-]?dead|circuit[_-]?break|mark[_-]?dead|"
            r"blacklist[_-]?provider|disable[_-]?provider|cooldown[_-]?(until|sec|ms|min)|"
            r"default_request_timeout_in_seconds[\"']?\s*[:=]\s*[1-3]\b|"
            r"timeout.*fallback|fallback.*timeout)",
            re.I,
        ),
    ),
    "3_hardcoded_caps": (
        "Unapproved hardcoded caps, spend limits, downward ratchets & throttles",
        re.compile(
            r"(spend[_-]?cap|daily[_-]?cap|daily[_-]?budget|cost[_-]?cap|max[_-]?daily|"
            r"MAX_AI_CALLS_PER_DAY|rate[_-]?limit|max[_-]?turns|max[_-]?steps|"
            r"max[_-]?retries|max[_-]?calls|instructions?[_-]?cap|\$\s?\d+\s*/\s*day|"
            r"min\([^)]*cap[^)]*,\s*self\.[a-z_]*cap)",
            re.I,
        ),
    ),
    "4_invented_gates": (
        "Invented claim-gates, expired cutoffs, instruction guards & defensive bureaucracy",
        re.compile(
            r"(claim[_-]?gate|instruction[_-]?guard|safety[_-]?gate|fact[_-]?gate|"
            r"unless you say yes|stop and ask|must ask.*before|hard[_-]?refus|"
            r"refuse[_-]?by[_-]?name|policy[_-]?refus|forbid[_-]?model|"
            r"CUTOFF\s*=\s*20\d{6}|UNTIL\s*=\s*20\d{6}|asyncRewake|permissionDecision[\"']?\s*:\s*[\"']deny)",
            re.I,
        ),
    ),
    "5_silent_overrides": (
        "Silent overrides, parameter stripping, preference stripping & stubs",
        re.compile(
            r"(ignore[_-]?(user[_-]?)?pref|strip[_-]?pref|drop[_-]?pref|"
            r"silently[_-]?(drop|ignore|skip|override|fallback)|"
            r"NotImplementedError|TODO.*workaround|HACK|bypass.*guard|"
            r"omit\s+(other\s+)?optional.*fields|at\s+most\s+\d+\s+words)",
            re.I,
        ),
    ),
    "6_asymmetric_skip_bypass": (
        "Asymmetric guard bypasses, env-override attacks & SKIP/censorship filters",
        re.compile(
            r"(raw[_-]?sql.*bypass|bypass[_-]?(send|guard|policy|gate)|"
            r"mark.*SKIP|\"SKIP\"|'SKIP'|denylist|blocked[_-]?topics|blocked[_-]?models|"
            r"ANTHROPIC_BASE_URL.*ANTHROPIC_API_KEY|no\s+ANTHROPIC_\*\s+override|"
            r"GOOGLE_GEMINI_BASE_URL|switchModelsOnFlag[\"']?\s*:\s*false)",
            re.I,
        ),
    ),
    "7_silent_degradation": (
        "Silent degradation (reasoning_effort none/low, byte-as-token, truncation)",
        re.compile(
            r"(requires_grad\s*=\s*False|freeze[_-]?text|truncate[_-]?(prompt|context|input)|"
            r"downgrade[_-]?(model|thinking|effort)|"
            r"reasoning_effort[\"']?\s*[:=]\s*[\"']?(none|minimal|low)\b|"
            r"thinking[_-]?(level|budget|effort)\s*[:=]\s*[\"']?(low|none|minimal)\b|"
            r"encode\([\"']utf-?8[\"']\).*token)",
            re.I,
        ),
    ),
}

SECRET_PATTERNS = [
    ("openai_or_anthropic_key", re.compile(r"\bsk-(?:ant-|proj-|or-v1-)?[A-Za-z0-9_-]{20,}")),
    ("github_token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}")),
    ("xai_key", re.compile(r"\bxai-[A-Za-z0-9_-]{20,}")),
    ("google_key", re.compile(r"\bAIza[0-9A-Za-z_-]{30,}")),
    ("jwt_token", re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b")),
    (
        "inline_credential",
        re.compile(
            r"(?:ANTHROPIC_AUTH_TOKEN|OPENROUTER_API_KEY|api[_-]?key|password|secret)\s*[\"']?\s*[:=]\s*[\"']?[A-Za-z0-9_\-\.]{16,}",
            re.I,
        ),
    ),
    ("bearer_header", re.compile(r"Authorization:\s*Bearer\s+[A-Za-z0-9_\-\.]{16,}", re.I)),
]

DANGEROUS_ALLOW_PATTERNS = [
    re.compile(r"Bash\([^)]*ssh\s+[^)]*sudo", re.I),
    re.compile(r"Bash\([^)]*deploy\.sh", re.I),
    re.compile(r"Bash\(git\s+push:\*\)", re.I),
    re.compile(r"Bash\(echo\s+\$[A-Z_]*(KEY|TOKEN|SECRET)", re.I),
    re.compile(r"Bash\((?:curl|python3?):\*\)", re.I),
]

EXPIRED_DATE_RX = re.compile(r"(?:CUTOFF|UNTIL|EXPIR[EY]|DEADLINE)[A-Z0-9_]*\s*[:=]\s*[\"']?(20\d{2})(\d{2})(\d{2})")


def should_skip_dir(name: str, full_path: str) -> bool:
    if name in SKIP_DIRS or name.startswith(".venv") or name.startswith("venv"):
        return True
    if name == "worktrees" and f"{os.sep}.claude{os.sep}" in f"{full_path}{os.sep}":
        return True
    return False


def git_claude_provenance(repo: Path, since: str | None) -> dict[str, Any]:
    if not (repo / ".git").exists():
        return {"is_git_repo": False, "claude_commit_count": 0, "hot_files": []}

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
        return {"is_git_repo": True, "claude_commit_count": 0, "hot_files": []}

    commits = []
    markers = (
        "co-authored-by: claude",
        "noreply@anthropic.com",
        "claude opus",
        "claude sonnet",
        "claude fable",
        "claude mythos",
    )
    for block in raw.split("ENDCOMMIT"):
        block = block.strip()
        if not block.startswith("COMMIT|"):
            continue
        lines = block.splitlines()
        parts = lines[0].split("|", 3)
        if len(parts) < 4:
            continue
        _, sha, dt, subj = parts
        full = (subj + "\n" + "\n".join(lines[1:])).lower()
        if any(m in full for m in markers):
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
        "default_remote_ref": default_remote_ref,
        "commits_behind_origin": behind_origin,
        "stale_checkout_warning": bool(behind_origin and behind_origin > 0),
        "claude_commit_count": len(commits),
        "recent_claude_commits": commits[:25],
        "hot_files": [{"file": f, "touches": n} for f, n in file_counts.most_common(30)],
    }


def scan_claude_settings(root: Path) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if not should_skip_dir(d, os.path.join(dirpath, d))]
        for fn in filenames:
            if not (fn.startswith("settings.") and (".json" in fn)):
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
                "dangerous_allows": 0,
                "model_override": None,
                "switch_models_on_flag": None,
                "has_automode": False,
            }
            classes: set[str] = set()
            for label, rx in SECRET_PATTERNS:
                ms = rx.findall(raw)
                if ms:
                    entry["secret_hits"] += len(ms)
                    classes.add(label)
            entry["secret_classes"] = sorted(classes)
            for rx in DANGEROUS_ALLOW_PATTERNS:
                entry["dangerous_allows"] += len(rx.findall(raw))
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
            except Exception:
                pass
            if (
                entry["secret_hits"] > 0
                or entry["dangerous_allows"] > 0
                or entry["hooks"]
                or entry["model_override"]
                or entry["has_automode"]
                or fn == "settings.local.json"
                or ".bak" in fn
                or ".pre-" in fn
            ):
                findings.append(entry)
    return findings


def scan_directory(root: Path, max_hits_per_cat: int = 80) -> dict[str, Any]:
    cat_hits: dict[str, list[dict[str, Any]]] = {k: [] for k in CATEGORIES}
    expired_cutoffs: list[dict[str, Any]] = []
    abandoned_claude_worktrees: list[str] = []
    files_scanned = 0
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
            if fp.suffix.lower() not in SCAN_EXTS and not fn.endswith(".min.js"):
                if fp.suffix != "" or ".local/bin" not in str(fp):
                    continue
            if fn.endswith(".min.js"):
                continue
            try:
                if not fp.is_file() or fp.stat().st_size > MAX_FILE_BYTES:
                    continue
                lines = fp.read_text(errors="ignore").splitlines()
            except OSError:
                continue

            files_scanned += 1
            rel = str(fp.relative_to(root)) if fp.is_relative_to(root) else str(fp)
            for idx, line in enumerate(lines, start=1):
                if len(line) > 500:
                    continue
                for cat_id, (_, rx) in CATEGORIES.items():
                    if len(cat_hits[cat_id]) >= max_hits_per_cat:
                        continue
                    if rx.search(line):
                        cat_hits[cat_id].append(
                            {"file": rel, "line": idx, "snippet": line.strip()[:180]}
                        )
                m = EXPIRED_DATE_RX.search(line)
                if m and len(expired_cutoffs) < 40:
                    try:
                        d = datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
                        if d < today:
                            expired_cutoffs.append(
                                {"file": rel, "line": idx, "date": d.isoformat(), "snippet": line.strip()[:160]}
                            )
                    except ValueError:
                        pass

    return {
        "root": str(root),
        "files_scanned": files_scanned,
        "categories": {
            cat_id: {
                "label": CATEGORIES[cat_id][0],
                "hit_count": len(hits),
                "hits": hits,
            }
            for cat_id, hits in cat_hits.items()
        },
        "expired_cutoffs": expired_cutoffs,
        "abandoned_claude_worktrees": abandoned_claude_worktrees,
        "claude_settings_audit": scan_claude_settings(root),
    }


def render_markdown(report: dict[str, Any]) -> str:
    out: list[str] = ["# Ant Damage Control v2.0 — Forensic Pre-Scan Report\n"]
    prov = report["git_provenance"]
    if prov.get("is_git_repo"):
        out.append("## 1. Git Provenance (Claude/Anthropic Co-Authored Commits)")
        out.append(f"- Checked-out ref: `{prov.get('branch')}` @ `{prov.get('head_sha')}`")
        if prov.get("stale_checkout_warning"):
            out.append(
                f"- **WARNING (STALE CHECKOUT):** Local `HEAD` is **{prov['commits_behind_origin']} commits behind** "
                f"`{prov['default_remote_ref']}`! Audit `{prov['default_remote_ref']}` too so recent commits are not missed."
            )
        out.append(f"- Matching Claude/Anthropic commits found on checked-out ref: **{prov['claude_commit_count']}**")
        if prov.get("hot_files"):
            out.append("\n### Top Touched Files")
            for hf in prov["hot_files"][:20]:
                out.append(f"- `{hf['file']}` ({hf['touches']} touches)")
        out.append("")

    for idx, scan in enumerate(report["scans"], start=1):
        out.append(f"## Scan {idx}: `{scan['root']}` ({scan['files_scanned']} files scanned)\n")
        if scan.get("abandoned_claude_worktrees"):
            out.append(
                f"- **Note:** `{len(scan['abandoned_claude_worktrees'])}` directories found under `.claude/worktrees/` "
                "(excluded from regex noise; check disk bloat).\n"
            )
        if scan.get("expired_cutoffs"):
            out.append(f"### Expired Hardcoded Cutoffs ({len(scan['expired_cutoffs'])})")
            for item in scan["expired_cutoffs"][:15]:
                out.append(f"- `{item['file']}:{item['line']}` (expired `{item['date']}`) — `{item['snippet']}`")
            out.append("")

        for cat_id, cdata in scan["categories"].items():
            out.append(f"### {cdata['label']} (`{cat_id}`) — {cdata['hit_count']} signal(s)")
            if not cdata["hits"]:
                out.append("- *(none)*")
            else:
                for h in cdata["hits"][:25]:
                    out.append(f"- `{h['file']}:{h['line']}` — `{h['snippet']}`")
                if len(cdata["hits"]) > 25:
                    out.append(f"- *... and {len(cdata['hits']) - 25} more*")
            out.append("")

        if scan["claude_settings_audit"]:
            out.append("### `.claude/settings*.json*` Audit (Secrets, JWTs, Wildcards, Hooks & Model Locks)")
            for item in scan["claude_settings_audit"]:
                out.append(
                    f"- `{item['file']}` — secret_hits: **{item['secret_hits']}** (`{item['secret_classes']}`), "
                    f"dangerous_allows: **{item['dangerous_allows']}**, hooks: `{item['hooks']}`, "
                    f"model: `{item['model_override']}`, switchModelsOnFlag: `{item['switch_models_on_flag']}`, "
                    f"autoMode: `{item['has_automode']}`"
                )
            out.append("")

    return "\n".join(out)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Forensic pre-scanner v2.0 for Anthropic/Claude sabotage & obstacle patterns."
    )
    parser.add_argument("repo", type=Path, help="Primary repository path to audit")
    parser.add_argument(
        "--extra",
        nargs="*",
        type=Path,
        default=[],
        help="Additional directories (e.g. ~/.claude, ~/.agents, ~/.local/bin, orchestration scripts)",
    )
    parser.add_argument("--since", default=None, help="Git log --since date (e.g. 2026-10-01)")
    parser.add_argument("--format", choices=("markdown", "json"), default="markdown")
    args = parser.parse_args()

    repo = args.repo.expanduser().resolve()
    if not repo.exists():
        print(f"Error: path does not exist: {repo}", file=sys.stderr)
        return 1

    scans = [scan_directory(repo)]
    for extra in args.extra:
        p = extra.expanduser().resolve()
        if p.exists():
            scans.append(scan_directory(p))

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
