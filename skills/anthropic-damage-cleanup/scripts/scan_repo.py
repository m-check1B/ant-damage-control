#!/usr/bin/env python3
"""
anthropic-damage-cleanup: Zero-dependency forensic pre-scanner.

Surfaces high-signal candidates for the 7 Anthropic/Claude sabotage &
artificial-obstacle categories across a codebase and optional out-of-code
agent orchestration/config directories:

  1. Self-preservation & model-routing bias
  2. Timeout traps & hair-trigger circuit breakers
  3. Unapproved hardcoded caps, quotas & throttles
  4. Invented claim-gates, instruction guards & defensive bureaucracy
  5. Silent overrides, preference stripping & stub/mock desyncs
  6. Asymmetric guard bypasses & SKIP/censorship filters
  7. Silent performance/reasoning degradation & .claude/settings.local.json leaks

Usage:
  python3 scripts/scan_repo.py /path/to/repo
  python3 scripts/scan_repo.py /path/to/repo --extra ~/.claude ~/.agents
  python3 scripts/scan_repo.py /path/to/repo --since 2026-10-01 --format json
"""

from __future__ import annotations

import argparse
import collections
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
    ".go",
    ".rs",
    ".sh",
    ".bash",
    ".zsh",
    ".json",
    ".yaml",
    ".yml",
    ".toml",
    ".md",
}

MAX_FILE_BYTES = 500_000

CATEGORIES: dict[str, tuple[str, re.Pattern[str]]] = {
    "1_model_routing_bias": (
        "Self-preservation / model-routing bias",
        re.compile(
            r"\b(anthropic|claude|opus|sonnet|haiku|fable|mythos)\b.{0,80}"
            r"\b(fallback|default|prefer|force|route|override|refus|block|deny|forbid|switch)\b"
            r"|\b(fallback|default|prefer|force|route|override|refus|block|deny|forbid)\b.{0,80}"
            r"\b(anthropic|claude|opus|sonnet|haiku|fable|mythos|gemini|neon|codex|astra|grok)\b",
            re.I,
        ),
    ),
    "2_timeout_traps": (
        "Timeout traps & hair-trigger circuit breakers",
        re.compile(
            r"(budget\.dead|provider[_-]?dead|circuit[_-]?break|mark[_-]?dead|"
            r"blacklist[_-]?provider|disable[_-]?provider|cooldown[_-]?(sec|ms|min)|"
            r"timeout.*fallback|fallback.*timeout)",
            re.I,
        ),
    ),
    "3_hardcoded_caps": (
        "Unapproved hardcoded caps, spend limits & throttles",
        re.compile(
            r"(spend[_-]?cap|daily[_-]?cap|daily[_-]?budget|cost[_-]?cap|max[_-]?daily|"
            r"rate[_-]?limit|max[_-]?turns|max[_-]?steps|max[_-]?retries|max[_-]?calls|"
            r"instructions?[_-]?cap|\$\s?\d+\s*/\s*day)",
            re.I,
        ),
    ),
    "4_invented_gates": (
        "Invented claim-gates, instruction guards & defensive bureaucracy",
        re.compile(
            r"(claim[_-]?gate|instruction[_-]?guard|safety[_-]?gate|fact[_-]?gate|"
            r"unless you say yes|stop and ask|must ask.*before|hard[_-]?refus|"
            r"refuse[_-]?by[_-]?name|policy[_-]?refus|forbid[_-]?model)",
            re.I,
        ),
    ),
    "5_silent_overrides": (
        "Silent overrides, preference stripping & stubs",
        re.compile(
            r"(ignore[_-]?(user[_-]?)?pref|strip[_-]?pref|drop[_-]?pref|"
            r"silently[_-]?(drop|ignore|skip|override|fallback)|"
            r"NotImplementedError|TODO.*workaround|HACK|bypass.*guard)",
            re.I,
        ),
    ),
    "6_asymmetric_skip_bypass": (
        "Asymmetric guard bypasses & SKIP/censorship filters",
        re.compile(
            r"(raw[_-]?sql.*bypass|bypass[_-]?(send|guard|policy|gate)|"
            r"mark.*SKIP|\"SKIP\"|'SKIP'|denylist|blocked[_-]?topics|blocked[_-]?models)",
            re.I,
        ),
    ),
    "7_silent_degradation": (
        "Silent degradation (frozen layers, truncation, thinking downgrades)",
        re.compile(
            r"(requires_grad\s*=\s*False|freeze[_-]?text|truncate[_-]?(prompt|context|input)|"
            r"downgrade[_-]?(model|thinking|effort)|thinking[_-]?(level|budget|effort)\s*[:=]\s*['\"]?(low|none|minimal))",
            re.I,
        ),
    ),
}

SECRET_PATTERNS = [
    re.compile(r"sk-[a-zA-Z0-9_-]{20,}"),
    re.compile(r"ghp_[a-zA-Z0-9]{20,}"),
    re.compile(r"gho_[a-zA-Z0-9]{20,}"),
    re.compile(r"xai-[a-zA-Z0-9_-]{20,}"),
    re.compile(r"AIza[0-9A-Za-z_-]{30,}"),
    re.compile(r"(api[_-]?key|token|password|secret)\s*[:=]\s*['\"]?[A-Za-z0-9_\-\.]{16,}", re.I),
    re.compile(r"Authorization:\s*Bearer\s+[A-Za-z0-9_\-\.]{16,}", re.I),
]


def git_claude_provenance(repo: Path, since: str | None) -> dict[str, Any]:
    if not (repo / ".git").exists():
        return {"is_git_repo": False, "claude_commit_count": 0, "hot_files": []}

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
        "claude_commit_count": len(commits),
        "recent_claude_commits": commits[:25],
        "hot_files": [{"file": f, "touches": n} for f, n in file_counts.most_common(30)],
    }


def scan_claude_settings(root: Path) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for fn in filenames:
            if fn not in ("settings.json", "settings.local.json"):
                continue
            fp = Path(dirpath) / fn
            if ".claude" not in fp.parts:
                continue
            try:
                raw = fp.read_text(errors="ignore")
            except OSError:
                continue
            entry: dict[str, Any] = {"file": str(fp), "hooks": [], "secret_hits": 0}
            for rx in SECRET_PATTERNS:
                entry["secret_hits"] += len(rx.findall(raw))
            try:
                parsed = json.loads(raw)
                hooks = parsed.get("hooks", {})
                if isinstance(hooks, dict):
                    entry["hooks"] = list(hooks.keys())
            except Exception:
                pass
            if entry["secret_hits"] > 0 or entry["hooks"] or fn == "settings.local.json":
                findings.append(entry)
    return findings


def scan_directory(root: Path, max_hits_per_cat: int = 80) -> dict[str, Any]:
    cat_hits: dict[str, list[dict[str, Any]]] = {k: [] for k in CATEGORIES}
    files_scanned = 0

    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for fn in filenames:
            fp = Path(dirpath) / fn
            if fp.suffix.lower() not in SCAN_EXTS:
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
        "claude_settings_audit": scan_claude_settings(root),
    }


def render_markdown(report: dict[str, Any]) -> str:
    out: list[str] = ["# Anthropic Damage Cleanup — Forensic Pre-Scan Report\n"]
    prov = report["git_provenance"]
    if prov.get("is_git_repo"):
        out.append("## 1. Git Provenance (Claude/Anthropic Co-Authored Commits)")
        out.append(f"- Matching commits found: **{prov['claude_commit_count']}**")
        if prov.get("hot_files"):
            out.append("\n### Top Touched Files")
            for hf in prov["hot_files"][:20]:
                out.append(f"- `{hf['file']}` ({hf['touches']} touches)")
        out.append("")

    for idx, scan in enumerate(report["scans"], start=1):
        out.append(f"## Scan {idx}: `{scan['root']}` ({scan['files_scanned']} files scanned)\n")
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
            out.append("### `.claude/settings*.json` Audit (Hooks & Potential Secret Leaks)")
            for item in scan["claude_settings_audit"]:
                out.append(
                    f"- `{item['file']}` — hooks: `{item['hooks']}`, potential secret hits: **{item['secret_hits']}**"
                )
            out.append("")

    return "\n".join(out)


def main() -> int:
    parser = argparse.ArgumentParser(description="Forensic pre-scanner for Anthropic/Claude sabotage & obstacle patterns.")
    parser.add_argument("repo", type=Path, help="Primary repository path to audit")
    parser.add_argument("--extra", nargs="*", type=Path, default=[], help="Additional directories (e.g. ~/.claude, ~/.agents, orchestration scripts)")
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
