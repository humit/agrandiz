# AGR-REN-02D-B2 — iCloud metadata probe on Linux (research only)

This is a bounded, read-only research probe. It is **not** part of the Agrandiz scanner or story engine, and nothing here changes `scripts/` or the macOS MVP.

## Purpose

The question is what photo metadata a Linux host can get from iCloud Photos without downloading any photos or videos, compared with the macOS `osxphotos` cache (`scripts/scan_to_sqlite.py`). Two paths are compared on the **same 20 most recent assets** of the primary library:

- **Path A:** `icloudpd --xmp-sidecar-only --recent 20`. Writes XMP sidecars only. No media payload is fetched (source-confirmed at v1.36.2).
- **Path B:** `agr_ren_02d_b2_probe.py`. Uses the icloudpd 1.36.2 Python library to report which raw record fields are present, plus identity, date and type coverage. It counts fields and **never records their values**.

Both paths reuse an **existing** icloudpd session. Neither one logs in interactively.

## Files

| File | Role |
|---|---|
| `install-venv.sh` | Creates the isolated Path B runtime, repository-local and hash-pinned |
| `requirements-icloudpd-1.36.2-cp312.lock.txt` | 35 wheels pinned by SHA-256: icloudpd 1.36.2 pure-Python wheel (commit 7c6eb78) plus dependencies, CPython 3.12, Linux x86_64 |
| `runbook.sh` | Runs Path A, then Path B, and prints an aggregate-only receipt |
| `agr_ren_02d_b2_probe.py` | Path B probe |

## Prerequisites

- A Linux x86_64 checkout of this repository on this branch (for example `~/src/agrandiz`).
- CPython 3.12 with `venv`/`ensurepip` (for example the `python3.12-venv` package). If it is missing, the installer stops; it never runs apt or sudo.
- The verified standalone icloudpd 1.36.2 binary (SHA-256 `d9bc47de4c2e92a8fe38fec7c7351983168fc121534474ecc7784d4b55702d5d`), set as `ICLOUDPD_BIN`.
- An existing, still-valid icloudpd session directory, set as `COOKIE_DIR`. The scripts pass this path to icloudpd only; they never read, copy or move its contents.
- `xclip`, for the receipt copy (optional).

## Where things go

`AGRANDIZ_HOME` is resolved from the scripts' own location (`git rev-parse --show-toplevel`), not from the caller's working directory. If `AGRANDIZ_HOME` is already set to a different directory, the scripts stop.

| Path | Content | Mode |
|---|---|---|
| `$AGRANDIZ_HOME/.agrandiz/runtime/icloudpd-lib/1.36.2/` | Path B venv and downloaded wheels | dirs 0700 |
| `$AGRANDIZ_HOME/.agrandiz/research/AGR-REN-02D-B2/<run-id>/` | XMP sidecars, private logs, aggregate JSON | dirs 0700, files 0600 |

`.agrandiz/` is listed in `.gitignore`. Both scripts refuse to run if Git does not ignore it.

## Execution order

```bash
cd ~/src/agrandiz            # any directory works; shown for clarity
bash research/icloud/AGR-REN-02D-B2/install-venv.sh
ICLOUDPD_BIN=... COOKIE_DIR=... bash research/icloud/AGR-REN-02D-B2/runbook.sh
```

The installer refuses an existing target directory. Remove the old venv deliberately before reinstalling.

## Safety boundaries

- At most 20 assets, primary library only. No album scans, `--size`, `--auto-delete`, `--until-found` or sync options.
- No photo or video downloads. Path A depends on icloudpd's XMP-only mode. Path B replaces the library's download function with one that raises an error, and refuses HTTP GET requests outside Apple setup/auth hosts once logged in. Any blocked attempt fails the run.
- Login is never interactive. stdin is closed and no TTY is attached. The Path B password provider returns nothing, and a 2FA/2SA request stops the run.
- The username is read without echo and kept out of logs and receipts.
- The terminal/xclip receipt holds aggregates only: counts, percentages, exit codes, timings, field names and SHA-256 of private reports. Raw sidecars and logs contain personal metadata (titles, keywords, GPS) and stay in `.agrandiz/research/`, private and uncommitted.

## Expected acceptance receipt

| ID | Pass condition |
|---|---|
| AC-1 Zero payload | `PATH_A_EXIT=0`, `PATH_A_NON_XMP_FILES=0`, scratch well under 1 MiB, `PATH_B guard_blocked=0` |
| AC-2 Bounded | `PATH_B assets=20 limit=20`; at most 20 `.xmp` files |
| AC-3 Identity | asset and master record names present in at least 95 % of assets; shared-master and name-id7 counts reported |
| AC-4 Coverage | Path A per-element counts; Path B `keys_never_present` list; movie `duration` presence |
| AC-5 Dates | `has_asset_date_pct`, `timeZoneOffset_present_pct`, `enumeration_order` reported |
| AC-6 Privacy | `SESSION_PERM_BAD=0`, `OUTPUT_PERM_BAD=0`, `GIT_STATUS_UNDER_AGRANDIZ=0` |
| AC-7 Explicit failure | any payload file, blocked download attempt, or login prompt means FAIL/STOP, not a partial pass |
