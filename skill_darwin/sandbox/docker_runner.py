"""Two-phase hardened Docker sandbox runner for evaluating SKILL.md bundles."""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from typing import Callable, Mapping

from skill_darwin.harnesses.base import HarnessAdapter
from skill_darwin.models import BenchmarkTask, RunResult, SkillBundle
from skill_darwin.scoring.ast_diff import compute_ast_diff_metrics, compute_fitness

CommandRunner = Callable[..., subprocess.CompletedProcess[str]]

_IGNORED_SNAPSHOT_DIRS = {
    ".git",
    ".claude",
    ".gemini",
    ".agents",
    ".cursor",
    "__pycache__",
    ".pytest_cache",
    "node_modules",
    ".venv",
    "venv",
}


@dataclass(frozen=True)
class DockerConfig:
    """Container hardening and resource-limit settings."""

    image: str = "skill-darwin-sandbox:v1"
    memory: str = "4g"
    cpus: str = "2.0"
    pids_limit: int = 256
    user: str = "1000:1000"
    agent_network: str = "bridge"
    test_network: str = "none"
    test_timeout_seconds: int = 180


class DockerSandboxRunner:
    """Executes an agent skill run and an air-gapped test verification in Docker."""

    def __init__(
        self,
        config: DockerConfig | None = None,
        *,
        command_runner: CommandRunner | None = None,
        host_env: Mapping[str, str] | None = None,
    ) -> None:
        self.config = config or DockerConfig()
        self._run: CommandRunner = command_runner or subprocess.run
        self._host_env: Mapping[str, str] = host_env if host_env is not None else os.environ

    def build_agent_docker_command(
        self,
        workspace_dir: Path,
        adapter: HarnessAdapter,
        prompt: str,
        *,
        model: str | None = None,
    ) -> list[str]:
        """Build the hardened `docker run` invocation for the agent phase."""
        env_vars = adapter.build_env(self._host_env)
        cmd = [
            "docker",
            "run",
            "--rm",
            "--user",
            self.config.user,
            "--network",
            self.config.agent_network,
            "--memory",
            self.config.memory,
            "--cpus",
            self.config.cpus,
            "--pids-limit",
            str(self.config.pids_limit),
            "--cap-drop",
            "ALL",
            "--security-opt",
            "no-new-privileges",
            "-v",
            f"{workspace_dir.resolve()}:/workspace:rw",
            "-w",
            "/workspace",
        ]
        for key, value in sorted(env_vars.items()):
            cmd.extend(["-e", f"{key}={value}"])

        cmd.append(self.config.image)
        cmd.extend(adapter.build_command(prompt, model=model))
        return cmd

    def build_test_docker_command(self, workspace_dir: Path, test_command: str) -> list[str]:
        """Build the air-gapped (`--network none`) `docker run` invocation for verification."""
        return [
            "docker",
            "run",
            "--rm",
            "--user",
            self.config.user,
            "--network",
            self.config.test_network,
            "--memory",
            self.config.memory,
            "--cpus",
            self.config.cpus,
            "--pids-limit",
            str(self.config.pids_limit),
            "--cap-drop",
            "ALL",
            "--security-opt",
            "no-new-privileges",
            "-v",
            f"{workspace_dir.resolve()}:/workspace:rw",
            "-w",
            "/workspace",
            self.config.image,
            "/bin/bash",
            "-lc",
            test_command,
        ]

    def evaluate(
        self,
        task: BenchmarkTask,
        adapter: HarnessAdapter,
        skill: SkillBundle | None = None,
        *,
        model: str | None = None,
        token_budget: int = 50_000,
    ) -> RunResult:
        """Run one isolated benchmark trial (with `skill` or blank-prompt baseline)."""
        with tempfile.TemporaryDirectory(prefix=f"skill-darwin-{task.task_id}-") as tmp:
            workspace = Path(tmp) / "repo"
            shutil.copytree(task.repo_path, workspace, symlinks=True)

            before_snapshot = _snapshot_text_files(workspace)
            mounted_dir: Path | None = None
            if skill is not None:
                mounted_dir = adapter.mount_skill(skill, workspace)

            agent_cmd = self.build_agent_docker_command(
                workspace, adapter, task.issue_prompt, model=model
            )
            agent_proc = self._exec(agent_cmd, timeout=task.timeout_seconds)

            # Strip mounted skill files before diffing or running repo tests
            adapter.unmount_skill(mounted_dir)

            after_snapshot = _snapshot_text_files(workspace)
            git_diff = self._capture_git_diff(workspace)
            ast_metrics = compute_ast_diff_metrics(before_snapshot, after_snapshot)

            test_cmd = self.build_test_docker_command(workspace, task.test_command)
            test_proc = self._exec(test_cmd, timeout=self.config.test_timeout_seconds)

            telemetry = adapter.parse_telemetry(
                agent_proc.stdout,
                agent_proc.stderr,
                agent_proc.returncode,
                skill_name=skill.name if skill else None,
            )
            fitness = compute_fitness(
                test_exit_code=test_proc.returncode,
                telemetry=telemetry,
                ast_metrics=ast_metrics,
                is_baseline=(skill is None),
                token_budget=token_budget,
            )

            return RunResult(
                task_id=task.task_id,
                harness=adapter.name,
                skill_name=skill.name if skill else None,
                agent_telemetry=telemetry,
                test_exit_code=test_proc.returncode,
                test_stdout=test_proc.stdout,
                test_stderr=test_proc.stderr,
                git_diff=git_diff,
                ast_metrics=ast_metrics,
                fitness=fitness,
            )

    def _exec(self, cmd: list[str], *, timeout: int) -> subprocess.CompletedProcess[str]:
        try:
            return self._run(
                cmd,
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            stdout = exc.stdout.decode("utf-8", errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
            stderr = exc.stderr.decode("utf-8", errors="replace") if isinstance(exc.stderr, bytes) else (exc.stderr or "")
            return subprocess.CompletedProcess(
                args=cmd,
                returncode=124,
                stdout=stdout,
                stderr=f"{stderr}\n[skill-darwin] Timed out after {timeout}s".strip(),
            )

    def _capture_git_diff(self, workspace: Path) -> str:
        if not (workspace / ".git").exists():
            return ""
        proc = self._run(
            ["git", "-C", str(workspace), "diff", "--no-color"],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        return proc.stdout if proc.returncode == 0 else ""


def _snapshot_text_files(root: Path, *, max_bytes: int = 512_000) -> dict[str, str]:
    """Capture a lightweight snapshot of source files for AST/line diffing."""
    snapshot: dict[str, str] = {}
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in _IGNORED_SNAPSHOT_DIRS]
        for filename in filenames:
            full_path = Path(dirpath) / filename
            if full_path.is_symlink():
                continue
            try:
                if full_path.stat().st_size > max_bytes:
                    continue
                rel = full_path.relative_to(root).as_posix()
                snapshot[rel] = full_path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
    return snapshot
