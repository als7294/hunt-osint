#!/usr/bin/env bash
# The offline self-checks, exactly as CI runs them (.github/workflows/checks.yml). Usage: scripts/check.sh [test_x.py ...]  (tests live in tests/)  (no args = all offline checks)
# Each test_*.py is a plain-assert script that prints "ok". Model-backed checks (CLIP/GeoCLIP weights) are excluded: run them by name.
set -u; cd "$(dirname "$0")/.."
SKIP="test_scan.py test_photo.py test_geo.py test_vlm.py test_clues.py"
# HUNT_PY=/path/to/python runs the checks with that interpreter (worktrees share the main checkout's .venv instead of building their own).
# Without HUNT_PY, a worktree uses the main checkout's .venv (uv run would build a new .venv and rewrite uv.lock there).
main_py="$(git rev-parse --path-format=absolute --git-common-dir 2>/dev/null)/../.venv/bin/python"
[ -z "${HUNT_PY:-}" ] && [ -x "$main_py" ] && HUNT_PY="$main_py"
read -r -a PY <<< "${HUNT_PY:-uv run python}"
export PYTHONPATH="$PWD${PYTHONPATH:+:$PYTHONPATH}"  # tests/ imports hunt from the repo root
export HUNT_OFFLINE=1  # offline checks: posts.collect keeps to its mocked fetchers, never the live collect.py chains
tests=(tests/test_*.py); [ $# -gt 0 ] && { tests=(); for a in "$@"; do tests+=("tests/${a#tests/}"); done; }; fail=0
for t in "${tests[@]}"; do case " $SKIP " in *" ${t#tests/} "*) [ $# -eq 0 ] && continue;; esac
  # each test gets its own temp folder (its temp HUNT_HOME, cases, downloads), removed the moment it ends, pass or fail
  tmp=$(mktemp -d "${TMPDIR:-/tmp}/hunt-check.XXXXXX"); out=$(TMPDIR="$tmp" "${PY[@]}" "$t" 2>&1); rc=$?; rm -rf "$tmp"
  [ $rc -eq 0 ] || { echo "FAIL ${t#tests/}"; echo "$out" | tail -5; fail=1; continue; }; echo "ok   ${t#tests/}"; done
[ $fail -eq 0 ] && echo "all checks passed" || { echo "some checks FAILED"; exit 1; }
