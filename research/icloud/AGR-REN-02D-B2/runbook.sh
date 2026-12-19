#!/usr/bin/env bash
# AGR-REN-02D-B2 — dual-path iCloud metadata probe, N=20 (operator runbook).
#
# Run in your own interactive terminal, from any directory. Nothing here asks for
# a password or 2FA: both probe processes run in a new session with no
# controlling terminal and stdin closed, so an expired session fails instead
# of prompting.
#
# Order: preflight (no network) -> Path A -> fail-closed gate -> Path B ->
# postconditions -> ONE consolidated aggregate-only receipt (terminal + local
# xclip). The process exit status is the real final status (0 only on PASS).
#
# Private outputs: $AGRANDIZ_HOME/.agrandiz/research/AGR-REN-02D-B2/<run-id>/
# (gitignored; fresh run directory; directories 0700, files 0600). Raw icloudpd
# and probe stdout/stderr stay in private-logs/ and never reach the receipt.
#
# Required (take them from your earlier install/session receipts, do not guess):
#   ICLOUDPD_BIN  the verified standalone icloudpd 1.36.2 binary
#   COOKIE_DIR    the existing private session directory (absolute path; passed
#                 to icloudpd only; this script checks its permissions, never
#                 reads, copies or moves its contents)
# Optional:
#   ADP_FLAG      exactly "" or "--adp-web-access" (only if your earlier
#                 auth-only run used it)
# The username is read without echo and never written to logs or the receipt.

set -u
umask 077

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
# shellcheck source=agr_common.sh
. "$SCRIPT_DIR/agr_common.sh"

readonly EXPECTED_BIN_SHA256="d9bc47de4c2e92a8fe38fec7c7351983168fc121534474ecc7784d4b55702d5d"
readonly EXPECTED_VERSION="1.36.2"
readonly EXPECTED_COMMIT="7c6eb78"
readonly MAX_ASSETS=20
readonly MAX_SCRATCH_BYTES=1048576
readonly PATH_A_TIMEOUT_S=600
readonly PATH_B_TIMEOUT_S=600
readonly SELF_CHECK_TIMEOUT_S=60
readonly KILL_AFTER_S=10
# Prompts and challenges icloudpd 1.36.2 can emit (src/icloudpd/authentication.py:116,123,
# 169,229,267,284; src/icloudpd/base.py:152; src/pyicloud_ipd/base.py:1085-1112).
readonly AUTH_CHALLENGE_RE='authentication is required|Please enter|iCloud Password for|security keys|Approve the iCloud web access'

PROBE="$SCRIPT_DIR/agr_ren_02d_b2_probe.py"
RUN_ID="agr-ren-02d-b2-$(date +%Y%m%d-%H%M%S)-$$"

RECEIPT="$(mktemp)" || exit 1
trap 'rm -f "$RECEIPT"; unset AGR_ICLOUD_USERNAME' EXIT
r() { printf '%s\n' "$1" >>"$RECEIPT"; }
finish() {
  local status="$1"
  if [ "$status" -eq 0 ]; then r "FINAL_STATUS=PASS EXIT=0"; else r "FINAL_STATUS=FAIL EXIT=$status"; fi
  agr_emit_receipt "$RECEIPT"
  exit "$status"
}
fail() { r "STOP=$1"; finish "$2"; }
timed_out() { [ "$1" -eq 124 ] || [ "$1" -eq 137 ]; }

r "RUN_ID=$RUN_ID"

# ---------------- Preflight (no network) ----------------
agr_resolve_home "$SCRIPT_DIR"; rc=$?
[ "$rc" -eq 0 ] || fail "$AGR_ERR" "$rc"
r "AGRANDIZ_HOME=PASS GITIGNORE_AGRANDIZ=PASS"

[ -n "${ICLOUDPD_BIN:-}" ] || fail "ICLOUDPD_BIN=UNSET" 2
[ -n "${COOKIE_DIR:-}" ] || fail "COOKIE_DIR=UNSET" 2
ADP_FLAG="${ADP_FLAG:-}"
ADP_ARGS=()
case "$ADP_FLAG" in
  "") ;;
  "--adp-web-access") ADP_ARGS=(--adp-web-access) ;;
  *) fail "ADP_FLAG=INVALID (allowed: empty or --adp-web-access)" 30 ;;
esac
r "ADP_FLAG=${ADP_FLAG:-none}"

[ -f "$ICLOUDPD_BIN" ] && [ ! -L "$ICLOUDPD_BIN" ] && [ -x "$ICLOUDPD_BIN" ] || fail "BIN=FAIL (missing, symlink or not executable)" 31
[ "$(sha256sum "$ICLOUDPD_BIN" | cut -d' ' -f1)" = "$EXPECTED_BIN_SHA256" ] || fail "BIN_SHA256=FAIL" 10
r "BIN_SHA256=PASS"

case "$COOKIE_DIR" in /*) ;; *) fail "SESSION_DIR=FAIL (must be an absolute path)" 32 ;; esac
agr_secure_path_chain "$(dirname -- "$COOKIE_DIR")" || fail "SESSION_DIR=FAIL (insecure or symlinked parent path)" 32
[ "$(agr_private_tree_bad "$COOKIE_DIR")" = "0" ] || fail "SESSION_DIR=FAIL (symlink, foreign owner or mode not 0700/0600)" 32
r "SESSION_SECURITY_PRE=PASS"

AGR_PY="${AGR_PY:-$AGRANDIZ_HOME/.agrandiz/runtime/icloudpd-lib/$EXPECTED_VERSION/venv/bin/python}"
case "$AGR_PY" in /*) ;; *) fail "PATH_B_INTERPRETER=FAIL (must be absolute)" 33 ;; esac
[ -x "$AGR_PY" ] || fail "PATH_B_INTERPRETER=MISSING (run install-venv.sh first)" 33
agr_secure_path_chain "$(dirname -- "$AGR_PY")" || fail "PATH_B_INTERPRETER=FAIL (insecure or symlinked runtime path)" 33
self_check="$(setsid -w timeout --kill-after="$KILL_AFTER_S" "$SELF_CHECK_TIMEOUT_S" "$AGR_PY" -I "$PROBE" --self-check </dev/null 2>/dev/null)"; rc=$?
[ "$rc" -eq 0 ] && [ "$self_check" = "SELF_CHECK=PASS $EXPECTED_VERSION+$EXPECTED_COMMIT" ] || fail "PATH_B_LIBRARY=FAIL (version/commit self-check rc=$rc)" 34
r "PATH_B_LIBRARY_PRE=PASS $EXPECTED_VERSION+$EXPECTED_COMMIT"

RESEARCH="$AGRANDIZ_HOME/.agrandiz/research"
agr_secure_path_chain "$AGRANDIZ_HOME" || fail "PATH_CHAIN=FAIL (repository root path has a symlink or insecure component)" 24
for d in "$AGRANDIZ_HOME/.agrandiz" "$RESEARCH" "$RESEARCH/AGR-REN-02D-B2"; do
  agr_private_dir "$d" || fail "PRIVATE_DIR=FAIL (symlink, foreign owner or mode not 0700 under .agrandiz)" 25
done
SCRATCH="$RESEARCH/AGR-REN-02D-B2/$RUN_ID"
mkdir -m 700 -- "$SCRATCH" || fail "RUN_DIR=FAIL (not fresh)" 26
for d in xmp path-b private-logs; do mkdir -m 700 -- "$SCRATCH/$d" || fail "RUN_DIR=FAIL" 26; done
r "RUN_DIR=FRESH OUTPUT=\$AGRANDIZ_HOME/.agrandiz/research/AGR-REN-02D-B2/$RUN_ID"

if [ -t 0 ]; then
  read -r -s -p "Apple account username (not echoed): " AGR_ICLOUD_USERNAME; echo >&2
else
  read -r AGR_ICLOUD_USERNAME
fi
[ -n "${AGR_ICLOUD_USERNAME:-}" ] || fail "USERNAME=EMPTY" 35
export AGR_ICLOUD_USERNAME

# Path A gate / postcondition checks (aggregate counts only)
xmp_checks() {
  local x="$SCRATCH/xmp"
  XMP_COUNT=$(find "$x" -mindepth 1 -type f -name '*.xmp' | wc -l)
  NON_XMP=$(find "$x" -mindepth 1 \( ! -type f -o ! -name '*.xmp' \) | wc -l)
  SCRATCH_BYTES=$(find "$x" -mindepth 1 -type f -printf '%s\n' | awk '{s+=$1} END {print s+0}')
}
count_xmp_with() {
  find "$SCRATCH/xmp" -type f -name '*.xmp' -exec grep -l -- "$1" {} + 2>/dev/null | wc -l
}

# ---------------- Path A ----------------
echo "Running Path A (timeout ${PATH_A_TIMEOUT_S}s)..." >&2
start=$(date +%s)
setsid -w timeout --kill-after="$KILL_AFTER_S" "$PATH_A_TIMEOUT_S" "$ICLOUDPD_BIN" --log-level info --no-progress-bar \
  --password-provider console --mfa-provider console \
  --username "$AGR_ICLOUD_USERNAME" \
  --cookie-directory "$COOKIE_DIR" \
  --directory "$SCRATCH/xmp" \
  --xmp-sidecar-only --recent "$MAX_ASSETS" \
  --folder-structure none --file-match-policy name-id7 ${ADP_ARGS[@]+"${ADP_ARGS[@]}"} \
  </dev/null >"$SCRATCH/private-logs/path-a.log" 2>&1
path_a_rc=$?
find "$SCRATCH" -type f -exec chmod 600 {} +
xmp_checks
auth_markers=$(grep -c -i -E "$AUTH_CHALLENGE_RE" "$SCRATCH/private-logs/path-a.log")
session_bad=$(agr_private_tree_bad "$COOKIE_DIR")
r "PATH_A_EXIT=$path_a_rc WALL_S=$(( $(date +%s) - start ))"
r "PATH_A_XMP_FILES=$XMP_COUNT PATH_A_NON_XMP_ENTRIES=$NON_XMP PATH_A_SCRATCH_BYTES=$SCRATCH_BYTES"
for el in dc:title dc:description dc:subject tiff:Orientation tiff:Make exif:GPSLatitude exif:GPSAltitude xmp:CreateDate xmp:Rating; do
  r "PATH_A_ELEMENT $el files=$(count_xmp_with "<$el")"
done
r "PATH_A_RATING_5=$(count_xmp_with '<xmp:Rating>5<') PATH_A_RATING_REJECT=$(count_xmp_with '<xmp:Rating>-1<')"
r "PATH_A_CREATE_DATE_OFFSET_0000=$(find "$SCRATCH/xmp" -type f -name '*.xmp' -exec grep -l -E '<xmp:CreateDate>[^<]*\+0000<' {} + 2>/dev/null | wc -l)"
r "PATH_A_AUTH_CHALLENGE_MARKERS=$auth_markers SESSION_SECURITY_POST_A_BAD=$session_bad"

# ---------------- Fail-closed gate before Path B ----------------
if timed_out "$path_a_rc"; then fail "PATH_A_TIMEOUT" "$path_a_rc"; fi
[ "$path_a_rc" -eq 0 ] || fail "PATH_A_FAILED" "$path_a_rc"
[ "$NON_XMP" -eq 0 ] || fail "PATH_A_UNEXPECTED_PAYLOAD" 40
[ "$XMP_COUNT" -le "$MAX_ASSETS" ] || fail "PATH_A_TOO_MANY_FILES" 41
[ "$SCRATCH_BYTES" -le "$MAX_SCRATCH_BYTES" ] || fail "PATH_A_SCRATCH_OVER_BUDGET" 42
[ "$auth_markers" -eq 0 ] || fail "PATH_A_AUTH_CHALLENGE" 43
[ "$session_bad" -eq 0 ] || fail "SESSION_SECURITY_POST_A" 44
r "GATE_BEFORE_PATH_B=PASS"

# ---------------- Path B ----------------
echo "Running Path B (timeout ${PATH_B_TIMEOUT_S}s)..." >&2
start=$(date +%s)
setsid -w timeout --kill-after="$KILL_AFTER_S" "$PATH_B_TIMEOUT_S" "$AGR_PY" -I "$PROBE" \
  --cookie-directory "$COOKIE_DIR" --out-dir "$SCRATCH/path-b" --xmp-dir "$SCRATCH/xmp" \
  --limit "$MAX_ASSETS" ${ADP_ARGS[@]+"${ADP_ARGS[@]}"} \
  </dev/null >"$SCRATCH/private-logs/path-b.log" 2>&1
path_b_rc=$?
find "$SCRATCH" -type f -exec chmod 600 {} +
r "PATH_B_EXIT=$path_b_rc WALL_S=$(( $(date +%s) - start ))"
if timed_out "$path_b_rc"; then fail "PATH_B_TIMEOUT" "$path_b_rc"; fi
[ "$path_b_rc" -eq 0 ] || fail "PATH_B_FAILED" "$path_b_rc"

REPORT="$SCRATCH/path-b/path-b-aggregate.json"
[ -f "$REPORT" ] && [ ! -L "$REPORT" ] || fail "PATH_B_REPORT_MISSING" 50
rendered="$(setsid -w timeout --kill-after="$KILL_AFTER_S" "$SELF_CHECK_TIMEOUT_S" "$AGR_PY" -I "$PROBE" --render-receipt "$REPORT" </dev/null 2>/dev/null)"; rc=$?
# Only lines from the validating renderer that carry the PATH_B_ prefix reach the receipt.
while IFS= read -r line; do
  case "$line" in PATH_B_*) r "$line" ;; esac
done <<<"$rendered"
[ "$rc" -eq 0 ] || fail "PATH_B_REPORT_INVALID" 51
r "PATH_B_REPORT_SHA256=$(sha256sum "$REPORT" | cut -d' ' -f1)"

# ---------------- Postconditions ----------------
xmp_checks
session_bad=$(agr_private_tree_bad "$COOKIE_DIR")
output_bad=$(agr_private_tree_bad "$SCRATCH")
git_dirty=$(git -C "$AGRANDIZ_HOME" status --porcelain --untracked-files=all -- .agrandiz | wc -l)
r "POST_NON_XMP_ENTRIES=$NON_XMP POST_XMP_FILES=$XMP_COUNT POST_SCRATCH_BYTES=$SCRATCH_BYTES SESSION_SECURITY_POST_B_BAD=$session_bad OUTPUT_PERM_BAD=$output_bad GIT_STATUS_UNDER_AGRANDIZ=$git_dirty"
[ "$NON_XMP" -eq 0 ] || fail "POST_UNEXPECTED_PAYLOAD" 60
[ "$XMP_COUNT" -le "$MAX_ASSETS" ] || fail "POST_TOO_MANY_FILES" 61
[ "$SCRATCH_BYTES" -le "$MAX_SCRATCH_BYTES" ] || fail "POST_SCRATCH_OVER_BUDGET" 62
[ "$session_bad" -eq 0 ] || fail "SESSION_SECURITY_POST_B" 63
[ "$output_bad" -eq 0 ] || fail "OUTPUT_PERMISSIONS" 64
[ "$git_dirty" -eq 0 ] || fail "GIT_STATUS_UNDER_AGRANDIZ" 65
finish 0
