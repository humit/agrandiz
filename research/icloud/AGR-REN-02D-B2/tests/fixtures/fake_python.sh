#!/usr/bin/env bash
# Test double for the Path B interpreter. Records invocations to FAKE_PY_LOG, then runs
# the REAL probe with the synthetic library (FAKE_LIB) on FAKE_REAL_PY. When
# FAKE_PY_SHORTCIRCUIT is set it prints a synthetic sensitive marker and exits with that
# status instead (used against the reviewed HEAD, whose probe API differs).
[ -n "${FAKE_PY_LOG:-}" ] && printf '%s\n' "$*" >>"$FAKE_PY_LOG"
args=()
for a in "$@"; do [ "$a" = "-I" ] || args+=("$a"); done
case " $* " in *" --self-check "*) is_self_check=1 ;; *) is_self_check=0 ;; esac
if [ -n "${FAKE_PY_SHORTCIRCUIT:-}" ] && [ "$is_self_check" = 0 ]; then
  echo "SENSITIVE-MARKER-PATH-B synthetic raw library output"
  exit "$FAKE_PY_SHORTCIRCUIT"
fi
PYTHONPATH="$FAKE_LIB" PYTHONDONTWRITEBYTECODE=1 exec "$FAKE_REAL_PY" -s "${args[@]}"
