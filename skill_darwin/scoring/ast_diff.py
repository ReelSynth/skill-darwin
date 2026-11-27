"""AST diff minimality scorer and composite evolutionary fitness function."""

from __future__ import annotations

import ast
from collections import Counter
import difflib
from pathlib import Path
from typing import Mapping

from skill_darwin.models import AstDiffMetrics, FitnessScore, RunTelemetry


def _ast_node_histogram(source: str) -> Counter[tuple[str, str]]:
    """Build a multiset of (node_type, signature) tokens ignoring comments/whitespace."""
    tree = ast.parse(source)
    counts: Counter[tuple[str, str]] = Counter()
    for node in ast.walk(tree):
        node_type = type(node).__name__
        detail = ""
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            detail = node.name
        elif isinstance(node, ast.Name):
            detail = node.id
        elif isinstance(node, ast.Attribute):
            detail = node.attr
        elif isinstance(node, ast.Constant):
            detail = repr(node.value)[:40]
        counts[(node_type, detail)] += 1
    return counts


def _python_ast_delta(before: str, after: str) -> tuple[int, bool]:
    """Return (symmetric_node_delta, had_syntax_error)."""
    try:
        before_hist = _ast_node_histogram(before) if before.strip() else Counter()
        after_hist = _ast_node_histogram(after) if after.strip() else Counter()
    except SyntaxError:
        return _line_diff_delta(before, after), True

    all_keys = set(before_hist) | set(after_hist)
    delta = sum(abs(before_hist[k] - after_hist[k]) for k in all_keys)
    return delta, False


def _line_diff_delta(before: str, after: str) -> int:
    """Count added/removed non-empty lines for non-Python files."""
    before_lines = [ln.strip() for ln in before.splitlines() if ln.strip()]
    after_lines = [ln.strip() for ln in after.splitlines() if ln.strip()]
    diff = difflib.unified_diff(before_lines, after_lines, n=0)
    return sum(
        1
        for line in diff
        if (line.startswith("+") or line.startswith("-"))
        and not line.startswith("+++")
        and not line.startswith("---")
    )


def compute_ast_diff_metrics(
    before_files: Mapping[str, str], after_files: Mapping[str, str]
) -> AstDiffMetrics:
    """Compute structural AST deltas across all modified, added, or deleted files."""
    metrics = AstDiffMetrics()
    all_paths = sorted(set(before_files) | set(after_files))

    for rel_path in all_paths:
        before = before_files.get(rel_path, "")
        after = after_files.get(rel_path, "")
        if before == after:
            continue

        metrics.files_changed += 1
        if Path(rel_path).suffix == ".py":
            delta, syntax_err = _python_ast_delta(before, after)
            if syntax_err:
                metrics.syntax_errors += 1
                metrics.non_python_lines_delta += delta
            else:
                metrics.python_files_parsed += 1
                metrics.ast_nodes_delta += delta
        else:
            metrics.non_python_lines_delta += _line_diff_delta(before, after)

    return metrics


def compute_fitness(
    *,
    test_exit_code: int,
    telemetry: RunTelemetry,
    ast_metrics: AstDiffMetrics,
    is_baseline: bool = False,
    token_budget: int = 50_000,
) -> FitnessScore:
    """Compute a 0.0–1.0 evolutionary fitness score.

    Weighting:
    - Test pass gate (0.65): hard requirement for high fitness; failing runs cap at <= 0.15.
    - AST patch minimality (0.20): rewards minimal structural edits (1 / (1 + delta / 25)).
    - Token efficiency (0.10): penalizes token-amplification bloat relative to `token_budget`.
    - Skill activation bonus (0.05): rewards non-baseline runs where the skill actually triggered.
    """
    passed_tests = test_exit_code == 0

    delta = ast_metrics.total_complexity_delta
    if delta == 0:
        ast_minimality = 1.0 if passed_tests else 0.0
    else:
        ast_minimality = round(1.0 / (1.0 + (delta / 25.0)), 4)

    if telemetry.total_tokens <= 0:
        token_efficiency = 1.0
    else:
        ratio = telemetry.total_tokens / max(token_budget, 1)
        token_efficiency = round(max(0.0, 1.0 / (1.0 + max(0.0, ratio - 1.0))), 4)

    activated = True if is_baseline else telemetry.skill_activated

    if not passed_tests:
        composite = round(0.10 * token_efficiency + (0.05 if activated else 0.0), 4)
    else:
        activation_score = 0.05 if activated else 0.0
        composite = round(
            0.65 + (0.20 * ast_minimality) + (0.10 * token_efficiency) + activation_score,
            4,
        )

    return FitnessScore(
        passed_tests=passed_tests,
        skill_activated=telemetry.skill_activated,
        ast_minimality=ast_minimality,
        token_efficiency=token_efficiency,
        composite=composite,
    )
