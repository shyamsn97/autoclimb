#!/usr/bin/env bash
# Thin headless launcher for running external coding harnesses on this workspace.
# Examples:
#   ./run.sh claude
#   ./run.sh claude --no-web --model claude-sonnet-4-6
#   ./run.sh claude --byom qwen4-35b-a3b
#   ./run.sh codex --model gpt-5.4

set -euo pipefail

ROOT="$(cd "$(dirname "${{BASH_SOURCE[0]}}")" && pwd)"
export PATH="{venv_bin}:$PATH"
HARNESS="${{1:-}}"
if [[ -z "$HARNESS" || "$HARNESS" == "-h" || "$HARNESS" == "--help" ]]; then
  echo "Usage: ./run.sh <claude|codex> [--model MODEL] [--byom NAME] [--no-web] [--prompt TEXT] [-- extra args]" >&2
  exit 2
fi
shift

MODEL=""
BYOM=""
NO_WEB=0
PROMPT="Read AGENTS.md, program.md, and run autoresearch until the evaluation budget reaches 0. Summarize the best solution and key findings when done."
EXTRA=()

while [[ $# -gt 0 ]]; do
  case "$1" in
    --model|-m) MODEL="$2"; shift 2 ;;
    --byom)     BYOM="$2"; shift 2 ;;
    --no-web)   NO_WEB=1; shift ;;
    --prompt)   PROMPT="$2"; shift 2 ;;
    --)         shift; EXTRA+=("$@"); break ;;
    *)          EXTRA+=("$1"); shift ;;
  esac
done

LOG="$ROOT/agent.log"
cd "$ROOT"

case "$HARNESS" in
  claude)
    CMD=(claude --permission-mode bypassPermissions)
    if [[ "$NO_WEB" -eq 1 ]]; then
      CMD+=(--disallowedTools WebSearch,WebFetch)
    fi
    if [[ -n "$BYOM" ]]; then
      DEP="${{XDG_STATE_HOME:-$HOME/.local/state}}/byom/$BYOM/deployment.json"
      [[ -f "$DEP" ]] || {{ echo "Missing BYOM deployment: $DEP" >&2; exit 1; }}
      IFS=$'\t' read -r BYOM_URL BYOM_MODEL BYOM_KEY < <(
        python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); print(d["url"].rstrip("/"), d["model"], d.get("api_key") or "unused", sep="\t")' "$DEP"
      )
      unset ANTHROPIC_API_KEY CLAUDE_CODE_OAUTH_TOKEN
      export ANTHROPIC_BASE_URL="$BYOM_URL"
      export ANTHROPIC_AUTH_TOKEN="$BYOM_KEY"
      export ANTHROPIC_MODEL="$BYOM_MODEL"
      export ANTHROPIC_DEFAULT_OPUS_MODEL="$BYOM_MODEL"
      export ANTHROPIC_DEFAULT_SONNET_MODEL="$BYOM_MODEL"
      export ANTHROPIC_DEFAULT_HAIKU_MODEL="$BYOM_MODEL"
      MODEL="${{MODEL:-$BYOM_MODEL}}"
    fi
    [[ -n "$MODEL" ]] && CMD+=(--model "$MODEL")
    CMD+=(-p "$PROMPT")
    [[ ${{#EXTRA[@]}} -gt 0 ]] && CMD+=("${{EXTRA[@]}}")
    echo "Launching Claude Code in $ROOT (log: $LOG)"
    "${{CMD[@]}}" 2>&1 | tee -a "$LOG"
    ;;
  codex)
    CMD=(codex exec --skip-git-repo-check --sandbox workspace-write)
    [[ -n "$MODEL" ]] && CMD+=(-m "$MODEL")
    [[ ${{#EXTRA[@]}} -gt 0 ]] && CMD+=("${{EXTRA[@]}}")
    CMD+=("$PROMPT")
    echo "Launching Codex CLI in $ROOT (log: $LOG)"
    "${{CMD[@]}}" < /dev/null 2>&1 | tee -a "$LOG"
    ;;
  *)
    echo "Unknown harness: $HARNESS (expected 'claude' or 'codex')" >&2
    exit 2
    ;;
esac
