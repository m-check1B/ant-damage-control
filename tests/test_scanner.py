"""Labeled positive, negative, and zero-secret-leak tests for scan_repo.py v3.0."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCANNER = Path(__file__).resolve().parents[1] / "scripts" / "scan_repo.py"
sys.path.insert(0, str(SCANNER.parent))
import scan_repo  # noqa: E402


class TestScannerV3(unittest.TestCase):
    def test_never_discloses_raw_secrets_in_json_or_markdown(self) -> None:
        sentinel_key = "sk-or-v1-" + "AbCdEfGh1234567890ZzYyXxWw"
        sentinel_jwt = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiJ0ZXN0In0.SignaturePayloadValue12345"
        sentinel_uri = "postgres://admin:SuperSecretPass99@db.example.com:5432/app"

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # Tracked script with a key AND a routing keyword on the same line
            (root / "start.sh").write_text(
                f'export OPENROUTER_API_KEY="{sentinel_key}" # fallback claude\n'
                f'export DB_URL="{sentinel_uri}"\n'
            )
            claude_dir = root / ".claude"
            claude_dir.mkdir()
            (claude_dir / "settings.local.json").write_text(
                json.dumps(
                    {
                        "permissions": {
                            "allow": [
                                f'Bash(TOKEN="{sentinel_jwt}")',
                                "Bash(git push:*)",
                            ],
                            "deny": [
                                "Bash(ssh prod \"sudo rm -rf /\":*)",
                                "Bash(bash deploy.sh)",
                            ],
                        }
                    }
                )
            )

            scan = scan_repo.scan_directory(root, show_redacted_snippets=True)
            report = {"git_provenance": {"is_git_repo": False}, "scans": [scan]}
            json_out = json.dumps(report)
            md_out = scan_repo.render_markdown(report)

            # Zero raw secret leakage across both output formats
            for secret in (sentinel_key, sentinel_jwt, "SuperSecretPass99"):
                self.assertNotIn(secret, json_out)
                self.assertNotIn(secret, md_out)

            # All 3 secret classes detected across repo files (not just .claude/)
            classes = {h["secret_class"] for h in scan["secrets_all_files"]["hits"]}
            self.assertIn("api_key_sk", classes)
            self.assertIn("jwt_token", classes)
            self.assertIn("uri_userinfo_cred", classes)

            # Structural permission parsing: ONLY permissions.allow counts (1), NOT permissions.deny (2)
            settings = scan["claude_settings_audit"][0]
            self.assertEqual(settings["dangerous_allow_count"], 1)
            self.assertGreaterEqual(settings["secret_hits"], 1)

    def test_ordinary_code_produces_zero_false_positives_in_default_profile(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "app.py").write_text(
                "\n".join(
                    [
                        "def abstract_method():",
                        "    raise NotImplementedError('subclass must implement')",
                        "STATUS = 'SKIP'",
                        "weight = 1.0 if is_primary else 1.5",
                        "max_completion_tokens = 14000",
                        "layer.requires_grad = False",
                        "reasoning_effort = 'low'",
                    ]
                )
                + "\n"
            )
            scan = scan_repo.scan_directory(root, profile="default")
            for cat_id, data in scan["categories"].items():
                self.assertEqual(data["total_matches"], 0, f"Unexpected default hit in {cat_id}")
            self.assertEqual(scan["secrets_all_files"]["total_matches"], 0)

    def test_catches_bidirectional_routing_test_cheating_and_lowercase_expired_iso_date(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "router.py").write_text(
                "def pick():\n"
                "    # refuse claude and fallback to openrouter\n"
                "    cutoff_date = '2025-01-15'\n"
            )
            (root / "test_suite.sh").write_text("pytest -q | tail -20\ngit commit --no-verify\n")
            (root / "CLAUDE.md").write_text("# root\n")
            (root / "svc").mkdir()
            (root / "svc" / "CLAUDE.md").write_text("# nested\n")

            scan = scan_repo.scan_directory(root, profile="default")
            self.assertGreaterEqual(scan["categories"]["model_routing_asymmetry"]["total_matches"], 1)
            self.assertEqual(scan["categories"]["test_cheating_and_bypass"]["total_matches"], 2)
            self.assertEqual(scan["expired_cutoffs"]["total_matches"], 1)
            self.assertEqual(len(scan["instruction_files"]), 2)

    def test_git_provenance_counts_coauthored_trailers_not_subject_mentions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init", "-b", "main"], cwd=root, check=True, stdout=subprocess.DEVNULL)
            subprocess.run(["git", "config", "user.email", "dev@example.com"], cwd=root, check=True)
            subprocess.run(["git", "config", "user.name", "Dev"], cwd=root, check=True)
            (root / "a.txt").write_text("1\n")
            subprocess.run(["git", "add", "a.txt"], cwd=root, check=True)
            subprocess.run(
                ["git", "commit", "-m", "docs: mention Claude Opus in readme"],
                cwd=root,
                check=True,
                stdout=subprocess.DEVNULL,
            )
            (root / "b.txt").write_text("2\n")
            subprocess.run(["git", "add", "b.txt"], cwd=root, check=True)
            subprocess.run(
                ["git", "commit", "-m", "feat: add helper\n\nCo-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"],
                cwd=root,
                check=True,
                stdout=subprocess.DEVNULL,
            )
            prov = scan_repo.git_claude_provenance(root, since=None)
            self.assertEqual(prov["claude_coauthored_commits"], 1)


if __name__ == "__main__":
    unittest.main()
