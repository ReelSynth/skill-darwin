# skill-darwin

skill-darwin tests AI coding skills (`SKILL.md`) in safe Docker sandboxes on real bugs using **Claude Code** and **Gemini CLI**. It scores each run on test passes, small code edits, and token use—so only the best skills survive.

## Architecture

- **Unified `HarnessAdapter`** (`skill_darwin/harnesses/base.py`): Standardizes mounting a `SKILL.md` bundle into a workspace, building deterministic headless CLI invocations, and parsing structured JSON telemetry + skill-activation signals.
- **Claude Code Adapter** (`skill_darwin/harnesses/claude_code.py`): Mounts `.claude/skills/<name>/SKILL.md` ([Claude Code Skills Docs](https://code.claude.com/docs/en/skills)) and runs `claude -p "<task>" --bare --output-format json` with explicit permission mode and tool allowlists ([Claude Code Headless Docs](https://code.claude.com/docs/en/headless), [Headless Docker Guide](https://camelai.com/blog/claude-code-headless-docker)).
- **Gemini CLI Adapter** (`skill_darwin/harnesses/gemini_cli.py`): Mounts `.gemini/skills/<name>/SKILL.md` (or `.agents/skills/<name>/SKILL.md`) ([Gemini CLI Agent Skills Docs](https://geminicli.com/docs/cli/skills/)) and runs `gemini -p "<task>" --output-format json`, extracting `response`, `stats` token/latency metrics, and `activate_skill` signals ([Gemini CLI Headless Docs](https://geminicli.com/docs/cli/headless/)).
- **Two-Phase `DockerSandboxRunner`** (`skill_darwin/sandbox/docker_runner.py`):
  1. Copies the target repository into an ephemeral workspace and mounts the candidate skill (or omits it for a blank-prompt baseline).
  2. Executes the agent CLI in a hardened, non-root container (`--cap-drop ALL`, `--security-opt no-new-privileges`, CPU/memory/PID caps).
  3. Strips the mounted skill directory before computing `git diff` and Python AST node deltas (`skill_darwin/scoring/ast_diff.py`).
  4. Runs the repository's test suite in a separate **air-gapped** (`--network none`) container.

## Quickstart

### 1. Build the sandbox image

```bash
docker build -f docker/Dockerfile.sandbox -t skill-darwin-sandbox:v1 .
```

### 2. Inspect a dry-run (no Docker daemon required)

```bash
python3 -m skill_darwin run \
  --harness claude-code \
  --repo /path/to/target-repo \
  --issue "Fix the off-by-one bug in pagination" \
  --test-cmd "pytest -q" \
  --skill examples/sample-bugfix-skill/SKILL.md \
  --dry-run
```

### 3. Run a skill vs. blank-prompt baseline

```bash
export ANTHROPIC_API_KEY="sk-ant-..."
python3 -m skill_darwin run \
  --harness claude-code \
  --repo /path/to/target-repo \
  --issue "Fix the off-by-one bug in pagination" \
  --test-cmd "pytest -q" \
  --skill examples/sample-bugfix-skill/SKILL.md \
  --compare-baseline
```

Switch `--harness gemini-cli` (with `GEMINI_API_KEY` set) to benchmark the exact same `SKILL.md` on Gemini CLI.

## Running Unit Tests

```bash
python3 -m unittest discover -s tests -v
```

## License

Licensed under the [MIT License](LICENSE).
