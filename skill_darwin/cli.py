"""CLI entrypoint for running skill-darwin harness evaluations."""

from __future__ import annotations

import argparse
from dataclasses import asdict
import json
from pathlib import Path
import sys

from skill_darwin.harnesses.registry import get_adapter, list_adapters
from skill_darwin.models import BenchmarkTask, SkillBundle
from skill_darwin.sandbox.docker_runner import DockerConfig, DockerSandboxRunner


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="skill-darwin",
        description="Battle-test portable SKILL.md bundles in isolated Docker sandboxes.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    run_p = subparsers.add_parser("run", help="Run a SKILL.md (and optional baseline) on a repo task.")
    run_p.add_argument("--harness", required=True, choices=list_adapters(), help="Target agent CLI harness.")
    run_p.add_argument("--repo", required=True, type=Path, help="Path to the target git repository.")
    run_p.add_argument("--issue", required=True, help="Issue description or task prompt.")
    run_p.add_argument("--test-cmd", required=True, help="Repository test command (e.g. 'pytest -q').")
    run_p.add_argument("--skill", type=Path, default=None, help="Path to candidate SKILL.md file.")
    run_p.add_argument("--task-id", default="task-001", help="Identifier for this benchmark task.")
    run_p.add_argument("--model", default=None, help="Optional model override passed to the harness CLI.")
    run_p.add_argument("--image", default="skill-darwin-sandbox:v1", help="Docker sandbox image tag.")
    run_p.add_argument("--timeout", type=int, default=300, help="Agent container timeout in seconds.")
    run_p.add_argument(
        "--compare-baseline",
        action="store_true",
        help="Also run a blank-prompt baseline (no SKILL.md) and compare fitness.",
    )
    run_p.add_argument(
        "--dry-run",
        action="store_true",
        help="Print the exact Docker and harness commands without invoking Docker.",
    )
    run_p.add_argument("--json", action="store_true", help="Emit machine-readable JSON output.")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "run":
        return _handle_run(args)
    return 1


def _handle_run(args: argparse.Namespace) -> int:
    adapter = get_adapter(args.harness)
    skill = SkillBundle.from_file(args.skill) if args.skill else None
    task = BenchmarkTask(
        task_id=args.task_id,
        repo_path=args.repo.resolve(),
        issue_prompt=args.issue,
        test_command=args.test_cmd,
        timeout_seconds=args.timeout,
    )
    runner = DockerSandboxRunner(config=DockerConfig(image=args.image))

    if args.dry_run:
        plan = {
            "harness": adapter.name,
            "skill_mount_relpath": (
                str(adapter.skill_root_relpath() / skill.name / "SKILL.md") if skill else None
            ),
            "agent_docker_cmd": runner.build_agent_docker_command(
                task.repo_path, adapter, task.issue_prompt, model=args.model
            ),
            "test_docker_cmd": runner.build_test_docker_command(task.repo_path, task.test_command),
        }
        print(json.dumps(plan, indent=2))
        return 0

    results = []
    if args.compare_baseline:
        results.append(runner.evaluate(task, adapter, skill=None, model=args.model))
    results.append(runner.evaluate(task, adapter, skill=skill, model=args.model))

    if args.json:
        print(json.dumps([asdict(r) for r in results], indent=2))
    else:
        for res in results:
            label = res.skill_name or "baseline (blank prompt)"
            print(
                f"[{res.harness}] {label}: "
                f"tests={'PASS' if res.fitness.passed_tests else 'FAIL'} | "
                f"activated={res.fitness.skill_activated} | "
                f"ast_delta={res.ast_metrics.total_complexity_delta} | "
                f"tokens={res.agent_telemetry.total_tokens} | "
                f"fitness={res.fitness.composite:.4f}"
            )
    return 0


if __name__ == "__main__":
    sys.exit(main())
