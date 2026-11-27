"""Claude Code headless CLI adapter."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from skill_darwin.harnesses.base import HarnessAdapter
from skill_darwin.models import RunTelemetry


class ClaudeCodeAdapter(HarnessAdapter):
    """Adapter for Claude Code headless execution (`claude -p --bare --output-format json`)."""

    name = "claude-code"
    required_env_vars = ("ANTHROPIC_API_KEY",)

    def __init__(
        self,
        *,
        permission_mode: str = "acceptEdits",
        allowed_tools: tuple[str, ...] = ("Bash", "Read", "Edit", "Write", "Glob", "Grep"),
        max_turns: int | None = 25,
    ) -> None:
        self.permission_mode = permission_mode
        self.allowed_tools = allowed_tools
        self.max_turns = max_turns

    def skill_root_relpath(self) -> Path:
        return Path(".claude") / "skills"

    def build_command(self, prompt: str, *, model: str | None = None) -> list[str]:
        cmd = [
            "claude",
            "-p",
            prompt,
            "--bare",
            "--output-format",
            "json",
            "--permission-mode",
            self.permission_mode,
        ]
        if self.allowed_tools:
            cmd.extend(["--allowedTools", ",".join(self.allowed_tools)])
        if self.max_turns is not None:
            cmd.extend(["--max-turns", str(self.max_turns)])
        if model:
            cmd.extend(["--model", model])
        return cmd

    def parse_telemetry(
        self,
        stdout: str,
        stderr: str,
        exit_code: int,
        *,
        skill_name: str | None = None,
    ) -> RunTelemetry:
        payload = _extract_json_payload(stdout)
        usage = payload.get("usage") if isinstance(payload.get("usage"), dict) else {}

        input_tokens = int(usage.get("input_tokens", 0) or 0)
        output_tokens = int(usage.get("output_tokens", 0) or 0)
        cache_read = int(usage.get("cache_read_input_tokens", 0) or 0)
        cache_create = int(usage.get("cache_creation_input_tokens", 0) or 0)
        total_tokens = input_tokens + output_tokens + cache_read + cache_create

        cost_raw = payload.get("total_cost_usd")
        cost_usd = float(cost_raw) if isinstance(cost_raw, (int, float)) else None

        duration_ms = int(payload.get("duration_ms", 0) or 0)
        num_turns = int(payload.get("num_turns", 0) or 0)
        response_text = str(payload.get("result") or payload.get("response") or stdout.strip())

        skill_activated = _detect_claude_skill_activation(payload, stdout, skill_name)

        return RunTelemetry(
            harness=self.name,
            exit_code=exit_code,
            response_text=response_text,
            input_tokens=input_tokens + cache_read + cache_create,
            output_tokens=output_tokens,
            total_tokens=total_tokens,
            cost_usd=cost_usd,
            duration_ms=duration_ms,
            num_turns=num_turns,
            skill_activated=skill_activated,
            raw_output=payload,
        )


def _extract_json_payload(stdout: str) -> dict[str, Any]:
    text = stdout.strip()
    if not text:
        return {}
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            return parsed
        if isinstance(parsed, list) and parsed and isinstance(parsed[-1], dict):
            return {"events": parsed, **parsed[-1]}
    except json.JSONDecodeError:
        pass

    # Fallback: parse last valid JSON object line (JSONL or prefixed logs)
    for line in reversed(text.splitlines()):
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            parsed = json.loads(line)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            continue
    return {}


def _detect_claude_skill_activation(
    payload: dict[str, Any], raw_stdout: str, skill_name: str | None
) -> bool:
    if not skill_name:
        return False
    serialized = json.dumps(payload) if payload else raw_stdout
    markers = (
        f".claude/skills/{skill_name}",
        f"/{skill_name}",
        f'"{skill_name}"',
    )
    if any(m in serialized for m in markers):
        # Confirm a skill or file read/tool event occurred when structured events exist
        if "Skill" in serialized or "SKILL.md" in serialized or "skills_used" in serialized:
            return True
    skills_used = payload.get("skills_used")
    if isinstance(skills_used, list) and skill_name in skills_used:
        return True
    return False
