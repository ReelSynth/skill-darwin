"""Abstract HarnessAdapter interface for mounting and executing SKILL.md bundles."""

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path
import shutil
from typing import Mapping

from skill_darwin.models import RunTelemetry, SkillBundle


class HarnessAdapter(ABC):
    """Unified interface for running a SKILL.md inside a target coding-agent CLI."""

    name: str
    required_env_vars: tuple[str, ...] = ()

    @abstractmethod
    def skill_root_relpath(self) -> Path:
        """Relative path inside the workspace where this harness discovers skills."""

    def mount_skill(self, bundle: SkillBundle, workspace_dir: Path) -> Path:
        """Install `bundle` into the workspace at the harness's skill discovery path.

        Copies companion subdirectories (`scripts/`, `references/`, `assets/`) if
        `bundle.source_dir` exists, then writes `bundle.content` as `SKILL.md` so
        in-memory evolved mutations always take precedence over on-disk copies.
        """
        target_dir = workspace_dir / self.skill_root_relpath() / bundle.name
        if target_dir.exists():
            shutil.rmtree(target_dir)
        target_dir.mkdir(parents=True, exist_ok=True)

        if bundle.source_dir and bundle.source_dir.is_dir():
            for subdir_name in ("scripts", "references", "assets"):
                src_sub = bundle.source_dir / subdir_name
                if src_sub.is_dir():
                    shutil.copytree(src_sub, target_dir / subdir_name)

        skill_md_path = target_dir / "SKILL.md"
        skill_md_path.write_text(bundle.content, encoding="utf-8")
        return target_dir

    def unmount_skill(self, mounted_dir: Path | None) -> None:
        """Remove a mounted skill directory before computing git/AST diffs."""
        if mounted_dir and mounted_dir.exists():
            shutil.rmtree(mounted_dir, ignore_errors=True)

    @abstractmethod
    def build_command(self, prompt: str, *, model: str | None = None) -> list[str]:
        """Build the non-interactive headless CLI command executed inside the container."""

    def build_env(self, host_env: Mapping[str, str]) -> dict[str, str]:
        """Extract only the API credentials required by this harness from host_env."""
        return {
            key: host_env[key]
            for key in self.required_env_vars
            if key in host_env and host_env[key]
        }

    @abstractmethod
    def parse_telemetry(
        self,
        stdout: str,
        stderr: str,
        exit_code: int,
        *,
        skill_name: str | None = None,
    ) -> RunTelemetry:
        """Parse structured CLI output into normalized RunTelemetry."""
