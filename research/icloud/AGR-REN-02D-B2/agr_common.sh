# shellcheck shell=bash
# Shared helpers for AGR-REN-02D-B2 install-venv.sh and runbook.sh (sourced, not executed).
# Pure checks: they never read file contents of the session directory.

# agr_resolve_home SCRIPT_DIR -> sets AGRANDIZ_HOME or returns nonzero with AGR_ERR set.
agr_resolve_home() {
  local script_dir="$1" root
  root="$(git -C "$script_dir" rev-parse --show-toplevel 2>/dev/null)" || { AGR_ERR="AGRANDIZ_HOME=FAIL (not inside a Git checkout)"; return 20; }
  root="$(cd -- "$root" && pwd -P)" || { AGR_ERR="AGRANDIZ_HOME=FAIL (unresolvable)"; return 20; }
  if [ ! -f "$root/AGENTS.md" ] || [ ! -f "$root/scripts/scan_to_sqlite.py" ]; then
    AGR_ERR="AGRANDIZ_HOME=FAIL (not an Agrandiz checkout)"; return 21
  fi
  if [ -n "${AGRANDIZ_HOME:-}" ] && [ "$(cd -- "$AGRANDIZ_HOME" 2>/dev/null && pwd -P)" != "$root" ]; then
    AGR_ERR="AGRANDIZ_HOME=FAIL (environment value differs from the script's repository root)"; return 22
  fi
  AGRANDIZ_HOME="$root"
  if ! git -C "$AGRANDIZ_HOME" check-ignore -q .agrandiz/probe; then
    AGR_ERR="GITIGNORE_AGRANDIZ=FAIL"; return 23
  fi
  return 0
}

# agr_secure_component PATH -> 0 if PATH is a real directory (not a symlink), owned by the
# caller (or by root for system directories), and not writable by group/other (sticky ignored).
agr_secure_component() {
  local p="$1" owner mode
  [ -L "$p" ] && return 1
  [ -d "$p" ] || return 1
  owner="$(stat -c %u -- "$p")" || return 1
  mode="$(stat -c %a -- "$p")" || return 1
  if [ "$owner" != "$(id -u)" ] && [ "$owner" != "0" ]; then return 1; fi
  # reject group/other write unless the directory is root-owned with the sticky bit (e.g. /tmp)
  if [ $(( 8#$mode & 8#022 )) -ne 0 ]; then
    if [ "$owner" = "0" ] && [ $(( 8#$mode & 8#1000 )) -ne 0 ]; then return 0; fi
    return 1
  fi
  return 0
}

# agr_secure_path_chain DIR -> every existing component from / to DIR passes agr_secure_component.
agr_secure_path_chain() {
  local target="$1" cur="" part
  local -a parts
  case "$target" in /*) ;; *) return 1 ;; esac
  IFS='/' read -r -a parts <<<"${target#/}"
  agr_secure_component / || return 1
  for part in "${parts[@]}"; do
    [ -z "$part" ] && continue
    [ "$part" = "." ] || [ "$part" = ".." ] && return 1
    cur="$cur/$part"
    [ -e "$cur" ] || [ -L "$cur" ] || return 0
    agr_secure_component "$cur" || return 1
  done
  return 0
}

# agr_private_dir DIR -> create (if missing) or verify a 0700, caller-owned, non-symlink directory.
agr_private_dir() {
  local d="$1"
  if [ -L "$d" ]; then return 1; fi
  if [ ! -e "$d" ]; then mkdir -m 700 -- "$d" || return 1; fi
  [ -d "$d" ] && [ ! -L "$d" ] || return 1
  [ "$(stat -c %u -- "$d")" = "$(id -u)" ] || return 1
  [ "$(stat -c %a -- "$d")" = "700" ] || return 1
  return 0
}

# agr_private_tree_bad DIR -> prints the number of entries violating: no symlinks/specials,
# caller-owned, directories 0700, regular files 0600. Prints 1 if DIR itself is missing or a symlink.
agr_private_tree_bad() {
  local d="$1"
  if [ -L "$d" ] || [ ! -d "$d" ]; then echo 1; return; fi
  find "$d" \( -type l -o \( ! -type d ! -type f \) -o ! -uid "$(id -u)" \
    -o \( -type d ! -perm 700 \) -o \( -type f ! -perm 600 \) \) -print 2>/dev/null | wc -l
}

# agr_emit_receipt FILE -> print the consolidated receipt and copy it with local xclip when available.
agr_emit_receipt() {
  local f="$1"
  if command -v xclip >/dev/null 2>&1; then
    tee >(xclip -selection clipboard) <"$f"
    sleep 0.2
  else
    cat "$f"
  fi
}
