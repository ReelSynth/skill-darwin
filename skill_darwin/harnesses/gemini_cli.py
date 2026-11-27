"""Gemini CLI headless adapter."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from skill_darwin.harnesses.base import HarnessAdapter
from skill_darwin.models import RunTelemetry


class GeminiCliAdapter(HarnessAdapter):
    """Adapter for Gemini CLI headless execution (`gemini -p --output-format json`)."""

    name = "gemini-cli"
    required_env_vars = ("GEMINI_API_KEY",)

    def __init__(self, *, use_agents_alias: bool = False, stream_json: bool = False) -> None:
        self.use_agents_alias = use_agents_alias
        self.stream_json = stream_json

    def skill_root_relpath(self) -> Path:
        root = ".agents" if self.use_agents_alias else ".gemini"
        return Path(root) / "skills"

    def build_command(self, prompt: str, *, model: str | None = None) -> list[str]:
        output_fmt = "stream-json" if self.stream_json else "json"
        cmd = [
            "gemini",
            "-p",
            prompt,
            "--output-format",
            output_fmt,
        ]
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
        payload, events = _parse_gemini_output(stdout)
        stats = payload.get("stats") if isinstance(payload.get("stats"), dict) else {}

        input_tokens, output_tokens, total_tokens, duration_ms = _extract_gemini_stats(stats)
        response_text = str(payload.get("response") or stdout.strip())
        skill_activated = _detect_gemini_skill_activation(payload, events, stdout, skill_name)

        return RunTelemetry(
            harness=self.name,
            exit_code=exit_code,
            response_text=response_text,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            total_tokens=total_tokens,
            cost_usd=None,
            duration_ms=duration_ms,
            num_turns=len(events) if events else 1,
            skill_activated=skill_activated,
            raw_output=payload,
        )


def _parse_gemini_output(stdout: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    text = stdout.strip()
    if not text:
        return {}, []
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            return parsed, []
    except json.JSONDecodeError:
        pass

    # Fallback: parse newline-delimited JSON (streaming JSONL mode)
    events: list[dict[str, Any]] = []
    merged: dict[str, Any] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            evt = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(evt, dict):
            events.append(evt)
            if "response" in evt:
                merged["response"] = evt["response"]
            if "stats" in evt:
                merged["stats"] = evt["stats"]
    if events:
        merged["events"] = events
    return merged, events


def _extract_gemini_stats(stats: dict[str, Any]) -> tuple[int, int, int, int]:
    """Extract token counts and latency from Gemini CLI's `stats` object."""
    input_tokens = 0
    output_tokens = 0
    total_tokens = 0
    duration_ms = 0

    models = stats.get("models")
    if isinstance(models, dict):
        for model_data in models.values():
            if not isinstance(model_data, dict):
                continue
            tokens = model_data.get("tokens")
            if isinstance(tokens, dict):
                input_tokens += int(tokens.get("prompt", tokens.get("input", 0)) or 0)
                output_tokens += int(tokens.get("candidates", tokens.get("output", 0)) or 0)
                total_tokens += int(tokens.get("total", 0) or 0)
            api = model_data.get("api")
            if isinstance(api, dict):
                duration_ms += int(api.get("totalLatencyMs", 0) or 0)

    # Support flat stats schema as well
    if total_tokens == 0:
        input_tokens = int(stats.get("input_tokens", stats.get("prompt_tokens", 0)) or 0)
        output_tokens = int(stats.get("output_tokens", stats.get("candidates_tokens", 0)) or 0)
        total_tokens = int(stats.get("total_tokens", input_tokens + output_tokens) or 0)
    if duration_ms == 0:
        duration_ms = int(stats.get("latency_ms", stats.get("duration_ms", 0)) or 0)

    return input_tokens, output_tokens, total_tokens, duration_ms


def _detect_gemini_skill_activation(
    payload: dict[str, Any],
    events: list[dict[str, Any]],
    raw_stdout: str,
    skill_name: str | None,
) -> bool:
    if not skill_name:
        return False
    serialized = json.dumps(payload) if payload else raw_stdout
    if "activate_skill" in serialized and skill_name in serialized:
        return True
    for evt in events:
        if evt.get("tool") == "activate_skill" and skill_name in json.dumps(evt):
            return True
    return False
