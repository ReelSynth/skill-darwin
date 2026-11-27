"""Core typed data models for skill-darwin harness execution and scoring."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import re
from typing import Any


_FRONTMATTER_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n", re.DOTALL)


@dataclass(frozen=True)
class SkillBundle:
    """Represents a portable SKILL.md bundle (and optional companion directory)."""

    name: str
    content: str
    description: str = ""
    source_dir: Path | None = None

    @classmethod
    def from_file(cls, skill_md_path: str | Path) -> "SkillBundle":
        path = Path(skill_md_path).resolve()
        text = path.read_text(encoding="utf-8")
        name, description = _parse_frontmatter(text)
        if not name:
            name = path.parent.name if path.name == "SKILL.md" else path.stem
        sanitized_name = re.sub(r"[^a-zA-Z0-9._-]+", "-", name).strip("-") or "skill"
        source_dir = path.parent if path.name == "SKILL.md" else None
        return cls(
            name=sanitized_name,
            content=text,
            description=description,
            source_dir=source_dir,
        )


def _parse_frontmatter(markdown_text: str) -> tuple[str, str]:
    """Extract `name` and `description` from simple YAML frontmatter without external deps."""
    match = _FRONTMATTER_RE.match(markdown_text)
    if not match:
        return "", ""
    name = ""
    description = ""
    for line in match.group(1).splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or ":" not in stripped:
            continue
        key, value = stripped.split(":", 1)
        key = key.strip().lower()
        value = value.strip().strip('"').strip("'")
        if key == "name":
            name = value
        elif key == "description":
            description = value
    return name, description


@dataclass(frozen=True)
class BenchmarkTask:
    """A concrete repo + issue + test command task to evaluate a skill against."""

    task_id: str
    repo_path: Path
    issue_prompt: str
    test_command: str
    timeout_seconds: int = 300


@dataclass
class RunTelemetry:
    """Normalized execution telemetry parsed from a headless agent CLI run."""

    harness: str
    exit_code: int
    response_text: str = ""
    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0
    cost_usd: float | None = None
    duration_ms: int = 0
    num_turns: int = 0
    skill_activated: bool = False
    raw_output: dict[str, Any] = field(default_factory=dict)


@dataclass
class AstDiffMetrics:
    """Structural patch minimality metrics comparing pre- and post-run files."""

    files_changed: int = 0
    python_files_parsed: int = 0
    ast_nodes_delta: int = 0
    non_python_lines_delta: int = 0
    syntax_errors: int = 0

    @property
    def total_complexity_delta(self) -> int:
        return self.ast_nodes_delta + self.non_python_lines_delta


@dataclass
class FitnessScore:
    """Composite evolutionary fitness score for a single benchmark run."""

    passed_tests: bool
    skill_activated: bool
    ast_minimality: float
    token_efficiency: float
    composite: float


@dataclass
class RunResult:
    """End-to-end result of running one skill (or blank baseline) on one task."""

    task_id: str
    harness: str
    skill_name: str | None
    agent_telemetry: RunTelemetry
    test_exit_code: int
    test_stdout: str
    test_stderr: str
    git_diff: str
    ast_metrics: AstDiffMetrics
    fitness: FitnessScore
