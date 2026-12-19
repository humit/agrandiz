#!/usr/bin/env bash
# AGR-REN-02D-B2 Path B — isolated, repository-local icloudpd 1.36.2 library venv.
#
# Installs into $AGRANDIZ_HOME/.agrandiz/runtime/icloudpd-lib/1.36.2, where
# AGRANDIZ_HOME is the root of the Git checkout that contains this script,
# whatever directory you call it from. .agrandiz/ is gitignored.
#
# No sudo, no apt, no PATH/shell-rc change; the standalone icloudpd binary,
# Rclone, and any session/cookie directory are not touched. Every wheel is
# pinned by SHA-256 (pip --require-hashes) and installed with --no-index.
# Needs CPython 3.12 with working venv/ensurepip; if missing it stops.
# The receipt is shown in the terminal and copied with local xclip.

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
LOCK="${LOCK:-$SCRIPT_DIR/requirements-icloudpd-1.36.2-cp312.lock.txt}"
EXPECTED_LOCK_SHA256="9589302fa9f6bc685afd3872de66a29fe3107aa31159317efd0a15035eca2f24"

(
  set -o pipefail
  {
    umask 077
    root="$(git -C "$SCRIPT_DIR" rev-parse --show-toplevel 2>/dev/null)" || { echo "AGRANDIZ_HOME=FAIL (script is not inside a Git checkout)"; exit 20; }
    root="$(cd -- "$root" && pwd -P)"
    [ -f "$root/AGENTS.md" ] && [ -f "$root/scripts/scan_to_sqlite.py" ] || { echo "AGRANDIZ_HOME=FAIL (not an Agrandiz checkout)"; exit 21; }
    if [ -n "${AGRANDIZ_HOME:-}" ] && [ "$(cd -- "$AGRANDIZ_HOME" 2>/dev/null && pwd -P)" != "$root" ]; then
      echo "AGRANDIZ_HOME=FAIL (environment value differs from the script's repository root)"; exit 22
    fi
    AGRANDIZ_HOME="$root"
    git -C "$AGRANDIZ_HOME" check-ignore -q .agrandiz/probe && echo "GITIGNORE_AGRANDIZ=PASS" || { echo "GITIGNORE_AGRANDIZ=FAIL"; exit 23; }
    BASE="$AGRANDIZ_HOME/.agrandiz/runtime/icloudpd-lib/1.36.2"
    echo "AGRANDIZ_HOME=PASS TARGET=\$AGRANDIZ_HOME/.agrandiz/runtime/icloudpd-lib/1.36.2"

    [ "$(sha256sum "$LOCK" | cut -d' ' -f1)" = "$EXPECTED_LOCK_SHA256" ] && echo "LOCK_SHA256=PASS" || { echo "LOCK_SHA256=FAIL"; exit 10; }
    [ ! -e "$BASE" ] && echo "TARGET_NEW=PASS" || { echo "TARGET_NEW=FAIL (exists; not overwriting)"; exit 11; }
    command -v python3.12 >/dev/null && echo "PY312=$(python3.12 -c 'import sys;print(sys.version.split()[0])')" || { echo "PY312=MISSING"; exit 12; }
    python3.12 -c 'import ensurepip, venv' 2>/dev/null && echo "VENV_MODULE=PASS" || { echo "VENV_MODULE=MISSING (would need apt python3.12-venv; STOP)"; exit 13; }

    for d in "$AGRANDIZ_HOME/.agrandiz" "$AGRANDIZ_HOME/.agrandiz/runtime" "$AGRANDIZ_HOME/.agrandiz/runtime/icloudpd-lib" "$BASE" "$BASE/wheels"; do
      mkdir -p "$d" && chmod 700 "$d" || exit 19
    done
    python3.12 -m venv "$BASE/venv" && echo "VENV_CREATE=PASS" || exit 14
    "$BASE/venv/bin/python" -m pip download -q --disable-pip-version-check --no-cache-dir --require-hashes --only-binary=:all: \
      -r "$LOCK" -d "$BASE/wheels" && echo "DOWNLOAD_HASHED=PASS wheels=$(ls "$BASE/wheels" | wc -l)" || { echo "DOWNLOAD_HASHED=FAIL"; exit 15; }
    "$BASE/venv/bin/python" -m pip install -q --disable-pip-version-check --no-index --find-links "$BASE/wheels" \
      --require-hashes --only-binary=:all: -r "$LOCK" && echo "INSTALL_HASHED=PASS" || { echo "INSTALL_HASHED=FAIL"; exit 16; }
    "$BASE/venv/bin/python" -m pip check --disable-pip-version-check && echo "PIP_CHECK=PASS" || { echo "PIP_CHECK=FAIL"; exit 17; }
    "$BASE/venv/bin/python" -I -c 'from foundation import version_info as v; assert (v.version, v.commit_sha) == ("1.36.2", "7c6eb78"); print("ICLOUDPD_LIB", v.version, v.commit_sha)' || exit 18
    echo "VENV_FOOTPRINT=$(du -sh "$BASE" | cut -f1)"
    echo "GIT_STATUS_UNTRACKED_UNDER_AGRANDIZ=$(git -C "$AGRANDIZ_HOME" status --porcelain --untracked-files=all -- .agrandiz | wc -l)"
  } 2>&1 | tee >(xclip -selection clipboard)
)
echo "PIPESTATUS_INSTALL=$?"
