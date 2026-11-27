---
name: minimal-bugfix
description: Reproduce a failing test first, isolate the root cause, and apply the smallest AST-level patch without touching unrelated code.
---

# Minimal Bugfix Workflow

1. Run the failing test command first to confirm the exact failure traceback.
2. Inspect only the files referenced in the traceback and their direct callers.
3. Propose and apply the smallest change that fixes the root cause without refactoring unrelated functions or formatting.
4. Re-run the test suite to verify the fix and ensure no regressions were introduced.
