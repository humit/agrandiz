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
#
# The process exit status is the installer's real status (0 only on PASS).
# The receipt is shown in the terminal and copied with local xclip.

set -u
umask 077

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
# shellcheck source=agr_common.sh
. "$SCRIPT_DIR/agr_common.sh"

LOCK="$SCRIPT_DIR/requirements-icloudpd-1.36.2-cp312.lock.txt"
readonly EXPECTED_LOCK_SHA256="9589302fa9f6bc685afd3872de66a29fe3107aa31159317efd0a15035eca2f24"
readonly EXPECTED_VERSION="1.36.2"
readonly EXPECTED_COMMIT="7c6eb78"
readonly PIP_TIMEOUT_S=900

RECEIPT="$(mktemp)" || exit 1
trap 'rm -f "$RECEIPT"' EXIT
r() { printf '%s\n' "$1" >>"$RECEIPT"; }
finish() {
  local status="$1"
  if [ "$status" -eq 0 ]; then r "INSTALL_STATUS=PASS EXIT=0"; else r "INSTALL_STATUS=FAIL EXIT=$status"; fi
  agr_emit_receipt "$RECEIPT"
  exit "$status"
}
fail() { r "$1"; finish "$2"; }

agr_resolve_home "$SCRIPT_DIR"; rc=$?
[ "$rc" -eq 0 ] || fail "$AGR_ERR" "$rc"
r "AGRANDIZ_HOME=PASS GITIGNORE_AGRANDIZ=PASS TARGET=\$AGRANDIZ_HOME/.agrandiz/runtime/icloudpd-lib/$EXPECTED_VERSION"

BASE="$AGRANDIZ_HOME/.agrandiz/runtime/icloudpd-lib/$EXPECTED_VERSION"

[ -f "$LOCK" ] && [ ! -L "$LOCK" ] || fail "LOCK=FAIL (missing or symlink)" 10
[ "$(sha256sum "$LOCK" | cut -d' ' -f1)" = "$EXPECTED_LOCK_SHA256" ] || fail "LOCK_SHA256=FAIL" 10
r "LOCK_SHA256=PASS"

agr_secure_path_chain "$AGRANDIZ_HOME" || fail "PATH_CHAIN=FAIL (repository root path has a symlink or insecure component)" 24
for d in "$AGRANDIZ_HOME/.agrandiz" "$AGRANDIZ_HOME/.agrandiz/runtime" "$AGRANDIZ_HOME/.agrandiz/runtime/icloudpd-lib"; do
  agr_private_dir "$d" || fail "PRIVATE_DIR=FAIL (symlink, foreign owner or mode not 0700 under .agrandiz)" 25
done
[ -e "$BASE" ] || [ -L "$BASE" ] && fail "TARGET_NEW=FAIL (exists; not overwriting)" 11
r "TARGET_NEW=PASS PRIVATE_DIRS=PASS"

command -v python3.12 >/dev/null 2>&1 || fail "PY312=MISSING" 12
python3.12 -c 'import ensurepip, venv' 2>/dev/null || fail "VENV_MODULE=MISSING (would need python3.12-venv; STOP)" 13
r "PY312=$(python3.12 -c 'import sys;print(sys.version.split()[0])') VENV_MODULE=PASS"

mkdir -m 700 -- "$BASE" || fail "TARGET_CREATE=FAIL" 11
mkdir -m 700 -- "$BASE/wheels" || fail "TARGET_CREATE=FAIL" 11
LOG="$BASE/install.log"
python3.12 -m venv "$BASE/venv" >>"$LOG" 2>&1 || fail "VENV_CREATE=FAIL" 14
r "VENV_CREATE=PASS"

timeout "$PIP_TIMEOUT_S" "$BASE/venv/bin/python" -I -m pip download -q --disable-pip-version-check --no-cache-dir \
  --require-hashes --only-binary=:all: -r "$LOCK" -d "$BASE/wheels" >>"$LOG" 2>&1
rc=$?; [ "$rc" -eq 0 ] || fail "DOWNLOAD_HASHED=FAIL rc=$rc" 15
r "DOWNLOAD_HASHED=PASS wheels=$(find "$BASE/wheels" -maxdepth 1 -type f -name '*.whl' | wc -l)"

timeout "$PIP_TIMEOUT_S" "$BASE/venv/bin/python" -I -m pip install -q --disable-pip-version-check --no-index \
  --find-links "$BASE/wheels" --require-hashes --only-binary=:all: -r "$LOCK" >>"$LOG" 2>&1
rc=$?; [ "$rc" -eq 0 ] || fail "INSTALL_HASHED=FAIL rc=$rc" 16
r "INSTALL_HASHED=PASS"

"$BASE/venv/bin/python" -I -m pip check --disable-pip-version-check >>"$LOG" 2>&1 || fail "PIP_CHECK=FAIL" 17
r "PIP_CHECK=PASS"

"$BASE/venv/bin/python" -I -c "from foundation import version_info as v; import sys; sys.exit(0 if (v.version, v.commit_sha) == ('$EXPECTED_VERSION', '$EXPECTED_COMMIT') else 1)" \
  >>"$LOG" 2>&1 || fail "ICLOUDPD_LIB=FAIL (version/commit mismatch)" 18
r "ICLOUDPD_LIB=$EXPECTED_VERSION+$EXPECTED_COMMIT"
chmod 600 "$LOG"
r "VENV_FOOTPRINT=$(du -sh "$BASE" | cut -f1)"
r "GIT_STATUS_UNDER_AGRANDIZ=$(git -C "$AGRANDIZ_HOME" status --porcelain --untracked-files=all -- .agrandiz | wc -l)"
finish 0
