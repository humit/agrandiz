#!/usr/bin/env bash
# AGR-REN-02D-B2 — dual-path iCloud metadata probe, N=20 (operator runbook).
#
# Run in your own interactive terminal, from any directory. Nothing here asks for
# a password or 2FA: stdin is closed and no TTY is attached for the probe
# processes, so an expired session fails instead of prompting.
#
# Private outputs go to $AGRANDIZ_HOME/.agrandiz/research/AGR-REN-02D-B2/<run-id>/
# (gitignored, directories 0700, files 0600). Only the aggregate SUMMARY lines
# are shown and copied with local xclip.
#
# Required (take them from your earlier install/session receipts, do not guess):
#   ICLOUDPD_BIN  the verified standalone icloudpd 1.36.2 binary
#   COOKIE_DIR    the existing private session directory (used by icloudpd only;
#                 this script never reads, copies or moves its contents)
# Optional:
#   ADP_FLAG      "--adp-web-access" only if your earlier auth-only run used it
#   AGR_PY        Path B interpreter; default is the repository-local venv from
#                 install-venv.sh. If it does not exist, Path B is skipped.
# The username is read without echo and never written to logs or the clipboard.

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
ICLOUDPD_BIN="${ICLOUDPD_BIN:?set ICLOUDPD_BIN}"
COOKIE_DIR="${COOKIE_DIR:?set COOKIE_DIR}"
ADP_FLAG="${ADP_FLAG:-}"
PROBE="$SCRIPT_DIR/agr_ren_02d_b2_probe.py"
EXPECTED_BIN_SHA256="d9bc47de4c2e92a8fe38fec7c7351983168fc121534474ecc7784d4b55702d5d"
RUN_ID="agr-ren-02d-b2-$(date +%Y%m%d-%H%M%S)"

root="$(git -C "$SCRIPT_DIR" rev-parse --show-toplevel 2>/dev/null)" || { echo "AGRANDIZ_HOME=FAIL (script is not inside a Git checkout)"; exit 20; }
root="$(cd -- "$root" && pwd -P)"
[ -f "$root/AGENTS.md" ] && [ -f "$root/scripts/scan_to_sqlite.py" ] || { echo "AGRANDIZ_HOME=FAIL (not an Agrandiz checkout)"; exit 21; }
if [ -n "${AGRANDIZ_HOME:-}" ] && [ "$(cd -- "$AGRANDIZ_HOME" 2>/dev/null && pwd -P)" != "$root" ]; then
  echo "AGRANDIZ_HOME=FAIL (environment value differs from the script's repository root)"; exit 22
fi
AGRANDIZ_HOME="$root"
git -C "$AGRANDIZ_HOME" check-ignore -q .agrandiz/probe || { echo "GITIGNORE_AGRANDIZ=FAIL"; exit 23; }
AGR_PY="${AGR_PY:-$AGRANDIZ_HOME/.agrandiz/runtime/icloudpd-lib/1.36.2/venv/bin/python}"
RESEARCH="$AGRANDIZ_HOME/.agrandiz/research"
SCRATCH="$RESEARCH/AGR-REN-02D-B2/$RUN_ID"

umask 077
for d in "$AGRANDIZ_HOME/.agrandiz" "$RESEARCH" "$RESEARCH/AGR-REN-02D-B2" "$SCRATCH" "$SCRATCH/xmp" "$SCRATCH/path-b" "$SCRATCH/private-logs"; do
  mkdir -p "$d" && chmod 700 "$d" || { echo "PRIVATE_DIR=FAIL"; exit 24; }
done

read -r -s -p "Apple account username (not echoed): " AGR_ICLOUD_USERNAME; echo
export AGR_ICLOUD_USERNAME

# ---------- Path A: icloudpd --xmp-sidecar-only --recent 20 ----------
(
  set -o pipefail
  {
    echo "RUN_ID=$RUN_ID OUTPUT=\$AGRANDIZ_HOME/.agrandiz/research/AGR-REN-02D-B2/$RUN_ID GITIGNORE_AGRANDIZ=PASS"
    actual=$(sha256sum "$ICLOUDPD_BIN" | cut -d' ' -f1)
    [ "$actual" = "$EXPECTED_BIN_SHA256" ] && echo "BIN_SHA256=PASS" || { echo "BIN_SHA256=FAIL"; exit 10; }
    [ -z "$(find "$SCRATCH/xmp" -mindepth 1 -print -quit)" ] && echo "SCRATCH_EMPTY=PASS" || { echo "SCRATCH_EMPTY=FAIL"; exit 11; }
    start=$(date +%s)
    setsid -w "$ICLOUDPD_BIN" --log-level info --no-progress-bar \
      --password-provider console --mfa-provider console \
      --username "$AGR_ICLOUD_USERNAME" \
      --cookie-directory "$COOKIE_DIR" \
      --directory "$SCRATCH/xmp" \
      --xmp-sidecar-only --recent 20 \
      --folder-structure none --file-match-policy name-id7 $ADP_FLAG \
      </dev/null >"$SCRATCH/private-logs/path-a.log" 2>&1
    rc=$?
    find "$SCRATCH" -type f -exec chmod 600 {} +
    echo "PATH_A_EXIT=$rc WALL_S=$(( $(date +%s) - start ))"
    echo "PATH_A_XMP_FILES=$(find "$SCRATCH/xmp" -type f -name '*.xmp' | wc -l)"
    echo "PATH_A_NON_XMP_FILES=$(find "$SCRATCH/xmp" -type f ! -name '*.xmp' | wc -l)"
    echo "PATH_A_SCRATCH_BYTES=$(du -sb "$SCRATCH/xmp" | cut -f1)"
    for el in dc:title dc:description dc:subject tiff:Orientation tiff:Make exif:GPSLatitude exif:GPSAltitude xmp:CreateDate xmp:Rating; do
      echo "PATH_A_ELEMENT $el files=$(grep -l "<$el" "$SCRATCH"/xmp/*.xmp 2>/dev/null | wc -l)"
    done
    echo "PATH_A_RATING_5=$(grep -l '<xmp:Rating>5<' "$SCRATCH"/xmp/*.xmp 2>/dev/null | wc -l) RATING_REJECT=$(grep -l '<xmp:Rating>-1<' "$SCRATCH"/xmp/*.xmp 2>/dev/null | wc -l)"
    echo "PATH_A_CREATE_DATE_UTC_OFFSET0=$(grep -l '<xmp:CreateDate>[^<]*+0000<' "$SCRATCH"/xmp/*.xmp 2>/dev/null | wc -l)"
    echo "PATH_A_LOG_AUTH_PROMPT_LINES=$(grep -ci -E 'authentication is required|Please enter|password' "$SCRATCH/private-logs/path-a.log")"
    echo "SESSION_PERM_BAD=$(find "$COOKIE_DIR" \( -type d ! -perm 700 -o -type f ! -perm 600 -o ! -user "$(id -un)" \) | wc -l)"
    exit $rc
  } 2>&1 | tee >(xclip -selection clipboard)
)
path_a_status=$?
echo "PIPESTATUS_PATH_A=$path_a_status"
if [ "$path_a_status" -ne 0 ]; then
  # Path B reuses the same session; never contact Apple again after a Path A failure.
  echo "PATH_B=NOT_RUN (Path A failed; STOP)" | tee >(xclip -selection clipboard)
  unset AGR_ICLOUD_USERNAME
  exit "$path_a_status"
fi

# ---------- Path B: library probe (repository-local venv) ----------
(
  set -o pipefail
  {
    [ -x "$AGR_PY" ] || { echo "PATH_B=NOT_RUN (no interpreter at AGR_PY; run install-venv.sh first)"; exit 0; }
    echo "PROBE_SHA256=$(sha256sum "$PROBE" | cut -d' ' -f1)"
    setsid -w "$AGR_PY" -I "$PROBE" --cookie-directory "$COOKIE_DIR" \
      --out-dir "$SCRATCH/path-b" --xmp-dir "$SCRATCH/xmp" --limit 20 $ADP_FLAG </dev/null
    rc=$?
    find "$SCRATCH" -type f -exec chmod 600 {} +
    echo "PATH_B_EXIT=$rc"
    [ -f "$SCRATCH/path-b/path-b-aggregate.json" ] && echo "PATH_B_REPORT_SHA256=$(sha256sum "$SCRATCH/path-b/path-b-aggregate.json" | cut -d' ' -f1)"
    echo "SESSION_PERM_BAD=$(find "$COOKIE_DIR" \( -type d ! -perm 700 -o -type f ! -perm 600 -o ! -user "$(id -un)" \) | wc -l)"
    echo "OUTPUT_PERM_BAD=$(find "$SCRATCH" \( -type d ! -perm 700 -o -type f ! -perm 600 \) | wc -l)"
    echo "GIT_STATUS_UNDER_AGRANDIZ=$(git -C "$AGRANDIZ_HOME" status --porcelain --untracked-files=all -- .agrandiz | wc -l)"
    exit $rc
  } 2>&1 | tee >(xclip -selection clipboard)
)
echo "PIPESTATUS_PATH_B=$?"
unset AGR_ICLOUD_USERNAME
echo "Private outputs kept under \$AGRANDIZ_HOME/.agrandiz/research/AGR-REN-02D-B2/$RUN_ID. Do not share their contents."
