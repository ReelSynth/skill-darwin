"""Automated unit tests for HarnessAdapter, Claude Code, Gemini CLI, AST diff, and DockerSandboxRunner."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import tempfile
import unittest

from skill_darwin.cli import main as cli_main
from skill_darwin.harnesses import ClaudeCodeAdapter, GeminiCliAdapter, get_adapter
from skill_darwin.models import BenchmarkTask, SkillBundle
from skill_darwin.sandbox import DockerConfig, DockerSandboxRunner
from skill_darwin.scoring import compute_ast_diff_metrics, compute_fitness


SAMPLE_SKILL_MD = """---
name: minimal-bugfix
description: Reproduce failing tests first and apply minimal AST edits.
---

# Instructions
Fix only the broken line.
"""


class TestHarnessAdapters(unittest.TestCase):
    def test_skill_bundle_frontmatter_and_mount_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            skill_file = tmp_path / "SKILL.md"
            skill_file.write_text(SAMPLE_SKILL_MD, encoding="utf-8")
            bundle = SkillBundle.from_file(skill_file)

            self.assertEqual(bundle.name, "minimal-bugfix")
            self.assertIn("minimal AST edits", bundle.description)

            claude = get_adapter("claude-code")
            gemini = get_adapter("gemini-cli")

            ws = tmp_path / "workspace"
            ws.mkdir()
            c_dir = claude.mount_skill(bundle, ws)
            g_dir = gemini.mount_skill(bundle, ws)

            self.assertEqual(c_dir, ws / ".claude" / "skills" / "minimal-bugfix")
            self.assertTrue((c_dir / "SKILL.md").is_file())
            self.assertEqual(g_dir, ws / ".gemini" / "skills" / "minimal-bugfix")
            self.assertTrue((g_dir / "SKILL.md").is_file())

    def test_claude_code_command_and_telemetry(self) -> None:
        adapter = ClaudeCodeAdapter(permission_mode="acceptEdits", max_turns=10)
        cmd = adapter.build_command("Fix bug #42", model="claude-sonnet-4-5")
        self.assertEqual(cmd[:3], ["claude", "-p", "Fix bug #42"])
        self.assertIn("--bare", cmd)
        self.assertIn("--output-format", cmd)
        self.assertIn("json", cmd)
        self.assertIn("--permission-mode", cmd)
        self.assertIn("--allowedTools", cmd)

        mock_stdout = json.dumps(
            {
                "result": "Patched off-by-one error.",
                "duration_ms": 4200,
                "num_turns": 3,
                "total_cost_usd": 0.042,
                "skills_used": ["minimal-bugfix"],
                "usage": {"input_tokens": 1200, "output_tokens": 350},
            }
        )
        telemetry = adapter.parse_telemetry(mock_stdout, "", 0, skill_name="minimal-bugfix")
        self.assertEqual(telemetry.total_tokens, 1550)
        self.assertEqual(telemetry.duration_ms, 4200)
        self.assertAlmostEqual(telemetry.cost_usd or 0.0, 0.042)
        self.assertTrue(telemetry.skill_activated)

    def test_gemini_cli_command_and_telemetry(self) -> None:
        adapter = GeminiCliAdapter(use_agents_alias=True)
        self.assertEqual(adapter.skill_root_relpath(), Path(".agents") / "skills")
        cmd = adapter.build_command("Fix bug #42")
        self.assertEqual(cmd, ["gemini", "-p", "Fix bug #42", "--output-format", "json"])

        mock_stdout = json.dumps(
            {
                "response": "Fixed pagination index.",
                "tool_calls": [{"name": "activate_skill", "args": {"name": "minimal-bugfix"}}],
                "stats": {
                    "models": {
                        "gemini-2.5-pro": {
                            "tokens": {"prompt": 2000, "candidates": 400, "total": 2400},
                            "api": {"totalLatencyMs": 3100},
                        }
                    }
                },
            }
        )
        telemetry = adapter.parse_telemetry(mock_stdout, "", 0, skill_name="minimal-bugfix")
        self.assertEqual(telemetry.input_tokens, 2000)
        self.assertEqual(telemetry.output_tokens, 400)
        self.assertEqual(telemetry.total_tokens, 2400)
        self.assertEqual(telemetry.duration_ms, 3100)
        self.assertTrue(telemetry.skill_activated)


class TestAstDiffAndFitness(unittest.TestCase):
    def test_ast_diff_ignores_comments_and_whitespace(self) -> None:
        before = {"app.py": "def add(a, b):\n    return a - b\n"}
        after_comment_only = {"app.py": "# helpful comment\ndef add(a, b):\n\n    return a - b\n"}
        after_real_fix = {"app.py": "def add(a, b):\n    return a + b\n"}

        metrics_noop = compute_ast_diff_metrics(before, after_comment_only)
        self.assertEqual(metrics_noop.ast_nodes_delta, 0)

        metrics_fix = compute_ast_diff_metrics(before, after_real_fix)
        self.assertEqual(metrics_fix.files_changed, 1)
        self.assertEqual(metrics_fix.python_files_parsed, 1)
        self.assertGreater(metrics_fix.ast_nodes_delta, 0)
        self.assertLess(metrics_fix.ast_nodes_delta, 5)


class TestDockerSandboxRunner(unittest.TestCase):
    def test_two_phase_docker_runner_mounts_cleans_and_scores(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "demo_repo"
            repo.mkdir()
            (repo / "calc.py").write_text("def inc(x):\n    return x - 1\n", encoding="utf-8")

            skill = SkillBundle(name="minimal-bugfix", content=SAMPLE_SKILL_MD)
            task = BenchmarkTask(
                task_id="demo-1",
                repo_path=repo,
                issue_prompt="Fix inc(x) so it returns x + 1",
                test_command="pytest -q",
            )

            recorded_cmds: list[list[str]] = []

            def fake_run(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
                recorded_cmds.append(cmd)
                # Extract mounted host workspace path from `-v <host>:/workspace:rw`
                vol_idx = cmd.index("-v") + 1
                host_ws = Path(cmd[vol_idx].split(":")[0])

                if "claude" in cmd:
                    # Verify skill was mounted inside the workspace during agent execution
                    self.assertTrue((host_ws / ".claude" / "skills" / "minimal-bugfix" / "SKILL.md").is_file())
                    # Simulate agent applying the minimal fix
                    (host_ws / "calc.py").write_text("def inc(x):\n    return x + 1\n", encoding="utf-8")
                    payload = json.dumps(
                        {
                            "result": "Fixed inc.",
                            "skills_used": ["minimal-bugfix"],
                            "usage": {"input_tokens": 500, "output_tokens": 100},
                        }
                    )
                    return subprocess.CompletedProcess(cmd, 0, stdout=payload, stderr="")

                # Test phase: verify skill was stripped before running tests in --network none
                self.assertFalse((host_ws / ".claude" / "skills" / "minimal-bugfix").exists())
                self.assertIn("--network", cmd)
                self.assertEqual(cmd[cmd.index("--network") + 1], "none")
                return subprocess.CompletedProcess(cmd, 0, stdout="1 passed", stderr="")

            runner = DockerSandboxRunner(
                config=DockerConfig(image="skill-darwin-sandbox:test"),
                command_runner=fake_run,
                host_env={"ANTHROPIC_API_KEY": "sk-test-secret", "UNRELATED_SECRET": "nope"},
            )
            result = runner.evaluate(task, ClaudeCodeAdapter(), skill=skill)

            self.assertEqual(len(recorded_cmds), 2)
            # Only ANTHROPIC_API_KEY should be forwarded, never UNRELATED_SECRET
            agent_cmd_str = " ".join(recorded_cmds[0])
            self.assertIn("ANTHROPIC_API_KEY=sk-test-secret", agent_cmd_str)
            self.assertNotIn("UNRELATED_SECRET", agent_cmd_str)
            self.assertIn("--cap-drop ALL", agent_cmd_str)

            self.assertTrue(result.fitness.passed_tests)
            self.assertTrue(result.fitness.skill_activated)
            self.assertGreater(result.fitness.composite, 0.9)
            # Host repo must remain untouched
            self.assertIn("return x - 1", (repo / "calc.py").read_text(encoding="utf-8"))

    def test_cli_dry_run(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            repo.mkdir()
            skill_file = Path(tmp) / "SKILL.md"
            skill_file.write_text(SAMPLE_SKILL_MD, encoding="utf-8")
            rc = cli_main(
                [
                    "run",
                    "--harness",
                    "gemini-cli",
                    "--repo",
                    str(repo),
                    "--issue",
                    "Fix bug",
                    "--test-cmd",
                    "pytest",
                    "--skill",
                    str(skill_file),
                    "--dry-run",
                ]
            )
            self.assertEqual(rc, 0)


if __name__ == "__main__":
    unittest.main()
