# AGR-REN-02D-B2 — iCloud metadata probe on Linux (research only)

This is a bounded, read-only research probe. It is **not** part of the Agrandiz scanner or story engine, and nothing here changes `scripts/` or the macOS MVP.

## Purpose

The question is what photo metadata a Linux host can get from iCloud Photos without downloading any photos or videos, compared with the macOS `osxphotos` cache (`scripts/scan_to_sqlite.py`). Two paths are compared on the **same 20 most recent assets** of the primary library:

- **Path A:** `icloudpd --xmp-sidecar-only --recent 20`. Writes XMP sidecars only. No media payload is fetched (source-confirmed at v1.36.2).
- **Path B:** `agr_ren_02d_b2_probe.py`. Uses the icloudpd 1.36.2 Python library to report, per raw record field, how often it is missing, null, empty or holds a valid value, plus identity, date and type coverage. It counts and **never records values**.

Both paths reuse an **existing** icloudpd session. Neither one logs in interactively.

## Files

| File | Role |
|---|---|
| `install-venv.sh` | Creates the isolated Path B runtime, repository-local and hash-pinned |
| `requirements-icloudpd-1.36.2-cp312.lock.txt` | 35 wheels pinned by SHA-256: icloudpd 1.36.2 pure-Python wheel (commit 7c6eb78) plus dependencies, CPython 3.12, Linux x86_64 |
| `runbook.sh` | Preflight, Path A, fail-closed gate, Path B, postconditions, one consolidated receipt |
| `agr_common.sh` | Shared shell checks (repository root, path chain, private directories, receipt output) |
| `agr_ren_02d_b2_probe.py` | Path B probe (`--self-check`, run mode, `--render-receipt`) |
| `tests/` | Offline regression tests and the reviewed-HEAD reproduction script (synthetic data only) |

## Prerequisites

- A Linux x86_64 checkout of this repository on this branch (for example `~/src/agrandiz`).
- CPython 3.12 with `venv`/`ensurepip` (for example the `python3.12-venv` package). If it is missing, the installer stops; it never runs apt or sudo.
- The verified standalone icloudpd 1.36.2 binary (SHA-256 `d9bc47de4c2e92a8fe38fec7c7351983168fc121534474ecc7784d4b55702d5d`), set as `ICLOUDPD_BIN` (a regular file, not a symlink).
- An existing, still-valid icloudpd session directory, set as `COOKIE_DIR` (absolute path). The scripts check its ownership and permissions only; they never read, copy or move its contents. The tree must be owned by you with directories `0700` and files `0600`, and contain no symlinks. If the preflight reports `SESSION_DIR=FAIL`, tighten the modes yourself (`chmod`); the scripts never change them.
- `xclip`, for the receipt copy (optional).

## Where things go

`AGRANDIZ_HOME` is resolved from the scripts' own location (`git rev-parse --show-toplevel`), not from the caller's working directory. If `AGRANDIZ_HOME` is already set to a different directory, the scripts stop.

| Path | Content | Mode |
|---|---|---|
| `$AGRANDIZ_HOME/.agrandiz/runtime/icloudpd-lib/1.36.2/` | Path B venv, downloaded wheels, private install log | dirs 0700 |
| `$AGRANDIZ_HOME/.agrandiz/research/AGR-REN-02D-B2/<run-id>/` | `xmp/`, `path-b/`, `private-logs/` | dirs 0700, files 0600 |

`.agrandiz/` is listed in `.gitignore`. Both scripts refuse to run if Git does not ignore it. Every existing component of the repository path must be a real directory owned by you or root and not group/other-writable (root-owned sticky directories such as `/tmp` are accepted). Each `.agrandiz` directory must be a real `0700` directory owned by you. Each run gets a fresh run directory (`mkdir` without `-p`; an existing one stops the run).

## Execution order

```bash
cd ~/src/agrandiz            # any directory works; shown for clarity
bash research/icloud/AGR-REN-02D-B2/install-venv.sh
ICLOUDPD_BIN=... COOKIE_DIR=... bash research/icloud/AGR-REN-02D-B2/runbook.sh
```

The installer refuses an existing target directory. Remove the old venv deliberately before reinstalling. Both scripts exit with their real status (0 only on PASS), and print one receipt ending in `INSTALL_STATUS=` or `FINAL_STATUS=`.

### Runbook stages

1. **Preflight, no network.** Repository root and `.gitignore`; `ADP_FLAG` is exactly empty or `--adp-web-access`; binary SHA-256; session tree security; Path B interpreter present and on a secure path; probe `--self-check` asserts library version 1.36.2 **and** commit 7c6eb78; private directories; fresh run directory; username (read without echo).
2. **Path A** under `setsid` + `timeout` (600 s), stdin closed, raw output only in `private-logs/path-a.log`.
3. **Gate.** Path B runs only if Path A exited 0, wrote no non-XMP entries, wrote at most 20 files and at most 1 MiB, its log has no authentication challenge marker, and the session tree is still secure.
4. **Path B** under `setsid` + `timeout` (600 s), raw output only in `private-logs/path-b.log`. Its report is validated against a strict whitelist and rendered by `--render-receipt`; only `PATH_B_*` aggregate lines reach the receipt.
5. **Postconditions.** Payload, file count, byte budget, session security, output permissions, `git status` under `.agrandiz`.

### Exit codes

| Code | Meaning |
|---|---|
| 0 | PASS |
| 1, 3, 4, 5, 6, 7, 8 | Path A or Path B process status, propagated (probe: 1 error, 3 stored session not accepted, 4 2FA/2SA required, 5 guard blocked, 6 library pin, 7 filesystem, 8 report) |
| 124 / 137 | Path A or Path B timed out (SIGTERM / SIGKILL) |
| 2 | `ICLOUDPD_BIN` or `COOKIE_DIR` unset |
| 10 | binary or lock SHA-256 mismatch |
| 11–18 | installer: target exists, no python3.12, no venv module, venv create, download, install, pip check, version/commit |
| 20–23 | repository root, not an Agrandiz checkout, `AGRANDIZ_HOME` mismatch, `.agrandiz/` not ignored |
| 24–26 | insecure repository path, insecure `.agrandiz` directory, run directory not fresh |
| 30–35 | invalid `ADP_FLAG`, binary not a regular executable, session directory, Path B interpreter, library self-check, empty username |
| 40–44 | gate: non-XMP payload, too many files, byte budget, authentication challenge, session security |
| 50–51 | Path B report missing or invalid |
| 60–65 | postconditions: payload, file count, byte budget, session security, output permissions, git status |

## Network boundary (Path B)

Derived from the pinned v1.36.2 source; nothing else is allowed:

| Phase | Allowed |
|---|---|
| Stored-session login | `POST https://setup.icloud.com/setup/ws/1/validate` (`pyicloud_ipd/base.py` 126, 325-336, 629-631). With no valid session the password provider returns nothing and the library stops before any other request (340-347). |
| Optional ADP (`--adp-web-access`) | `POST …/requestWebAccessState`, `POST …/requestPCS`, `GET …/generateSessionIdToken` on the same host (base.py 1085-1143). `enableDeviceConsentForPCS` is refused because it starts an interactive device approval. |
| Metadata | `POST` only, to the exact host of the account's `ckdatabasews` service root (must be `https`, port 443, a `*.icloud.com` name), paths `/database/1/com.apple.photos.cloud/production/private/{zones/list, records/query, internal/records/query/batch}` (`services/photos.py` 360, 497, 727, 771-772, 811, 824). |

Enforcement is at `requests.adapters.HTTPAdapter.send`, which every `requests` call goes through, including direct calls and each redirect hop. Host matching is exact; scheme must be https, no userinfo, port 443. Any 3xx response is refused. `socket.getaddrinfo` is limited to the allowed hosts as a backstop. The library's `download_asset` is replaced by a function that raises. Any blocked attempt fails the run (exit 5).

## Safety boundaries

- At most 20 assets, primary library only. No album scans, `--size`, `--auto-delete`, `--until-found` or sync options.
- No photo or video downloads (see above).
- Login is never interactive. Both processes run in a new session with stdin closed. The Path B password provider returns nothing, and a 2FA/2SA request stops the run.
- The username is read without echo and kept out of logs and receipts.
- The terminal/xclip receipt holds aggregates only: counts, percentages, exit codes, timings, field names and SHA-256 of private reports. Raw sidecars and logs contain personal metadata (titles, keywords, GPS) and stay in `.agrandiz/research/`, private and uncommitted.

## Tests (offline, synthetic)

```bash
# from the repository root; use the Path B venv python to include the real-library guard tests
python3 -m unittest discover -s research/icloud/AGR-REN-02D-B2/tests -v
python3 research/icloud/AGR-REN-02D-B2/tests/reproduce_reviewed_head.py cb4dda1
```

The tests build a throwaway checkout in a temp directory with a stub icloudpd, a synthetic library double, a fake Path B interpreter and a stub `xclip`. They never contact Apple, read credentials, or use real library data. `RealLibraryGuardTests` runs the real pinned `pyicloud_ipd` login against a synthetic in-process transport and is skipped when that library is not importable.

## Expected acceptance receipt

| ID | Pass condition |
|---|---|
| AC-1 Zero payload | `PATH_A_EXIT=0`, `PATH_A_NON_XMP_ENTRIES=0`, `PATH_A_SCRATCH_BYTES` ≤ 1048576, `PATH_B_GUARD_BLOCKED=0` |
| AC-2 Bounded | `PATH_B_LIBRARY=… LIMIT=20 ASSETS=20`; `PATH_A_XMP_FILES` ≤ 20 |
| AC-3 Identity | asset and master record names present in at least 95 % of assets; shared-master and name-id7 counts reported |
| AC-4 Coverage | Path A per-element counts; `PATH_B_KEYS_NEVER_VALID`; `PATH_B_MOVIE_DURATION` states (missing / null / empty / valid) |
| AC-5 Dates | `has_asset_date_pct`, `timeZoneOffset_valid_pct`, `enumeration_order` reported |
| AC-6 Privacy | `SESSION_SECURITY_*=0`/`PASS`, `OUTPUT_PERM_BAD=0`, `GIT_STATUS_UNDER_AGRANDIZ=0` |
| AC-7 Explicit failure | `FINAL_STATUS=PASS EXIT=0` and process exit 0; anything else is FAIL/STOP, not a partial pass |
