"""Adapter registry mapping CLI harness names to concrete HarnessAdapter instances."""

from __future__ import annotations

from typing import Callable

from skill_darwin.harnesses.base import HarnessAdapter
from skill_darwin.harnesses.claude_code import ClaudeCodeAdapter
from skill_darwin.harnesses.gemini_cli import GeminiCliAdapter

_ADAPTER_FACTORIES: dict[str, Callable[[], HarnessAdapter]] = {
    "claude-code": ClaudeCodeAdapter,
    "gemini-cli": GeminiCliAdapter,
}


def get_adapter(name: str) -> HarnessAdapter:
    normalized = name.strip().lower()
    if normalized not in _ADAPTER_FACTORIES:
        supported = ", ".join(sorted(_ADAPTER_FACTORIES))
        raise ValueError(f"Unsupported harness '{name}'. Supported harnesses: {supported}")
    return _ADAPTER_FACTORIES[normalized]()


def list_adapters() -> list[str]:
    return sorted(_ADAPTER_FACTORIES)
