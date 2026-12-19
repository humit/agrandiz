#!/usr/bin/env python3
"""AGR-REN-02D-B2 Path B: bounded, metadata-only icloudpd v1.36.2 library probe.

Read-only research probe. It enumerates at most 20 assets of the primary
library through the pinned pyicloud_ipd API, reusing an existing session, and
reports ONLY aggregate counts and field-presence percentages. It never writes
or prints asset names, ids, dates, captions, coordinates, URLs or checksums.

Fail-closed rules:
  * The username comes from the AGR_ICLOUD_USERNAME environment variable,
    never from argv, and is never printed.
  * The password provider always returns None: if the stored session is not
    valid, authentication fails and the probe stops (exit 3).
  * If Apple asks for 2FA/2SA the probe stops (exit 4) without prompting.
  * Media download is blocked twice: pyicloud_ipd's download_asset is replaced
    by a function that raises, and every HTTP GET whose host is not an Apple
    setup/auth/ckdatabasews endpoint is refused after authentication. Any
    blocked attempt makes the run FAIL (exit 5).
  * The hard upper bound is 20 assets regardless of --limit.

Normally started by runbook.sh with the repository-local venv interpreter
($AGRANDIZ_HOME/.agrandiz/runtime/icloudpd-lib/1.36.2/venv/bin/python):
  AGR_ICLOUD_USERNAME=... python -I agr_ren_02d_b2_probe.py \
      --cookie-directory DIR --out-dir DIR [--xmp-dir DIR] [--limit 20]
--out-dir must be an existing or new directory owned by you with mode 0700.
"""

from __future__ import annotations

import argparse
import itertools
import json
import os
import stat
import sys
import time
from collections import Counter
from urllib.parse import urlparse

HARD_LIMIT = 20
EXPECTED_VERSION = "1.36.2"

# Field names requested by PhotoAlbum._list_query_gen at v1.36.2
# (src/pyicloud_ipd/services/photos.py:924-1025). Names only; no values.
DESIRED_KEYS = [
    "resJPEGFullWidth", "resJPEGFullHeight", "resJPEGFullFileType", "resJPEGFullFingerprint", "resJPEGFullRes",
    "resJPEGLargeWidth", "resJPEGLargeHeight", "resJPEGLargeFileType", "resJPEGLargeFingerprint", "resJPEGLargeRes",
    "resJPEGMedWidth", "resJPEGMedHeight", "resJPEGMedFileType", "resJPEGMedFingerprint", "resJPEGMedRes",
    "resJPEGThumbWidth", "resJPEGThumbHeight", "resJPEGThumbFileType", "resJPEGThumbFingerprint", "resJPEGThumbRes",
    "resVidFullWidth", "resVidFullHeight", "resVidFullFileType", "resVidFullFingerprint", "resVidFullRes",
    "resVidMedWidth", "resVidMedHeight", "resVidMedFileType", "resVidMedFingerprint", "resVidMedRes",
    "resVidSmallWidth", "resVidSmallHeight", "resVidSmallFileType", "resVidSmallFingerprint", "resVidSmallRes",
    "resSidecarWidth", "resSidecarHeight", "resSidecarFileType", "resSidecarFingerprint", "resSidecarRes",
    "itemType", "dataClassType", "filenameEnc", "originalOrientation",
    "resOriginalWidth", "resOriginalHeight", "resOriginalFileType", "resOriginalFingerprint", "resOriginalRes",
    "resOriginalAltWidth", "resOriginalAltHeight", "resOriginalAltFileType", "resOriginalAltFingerprint", "resOriginalAltRes",
    "resOriginalVidComplWidth", "resOriginalVidComplHeight", "resOriginalVidComplFileType",
    "resOriginalVidComplFingerprint", "resOriginalVidComplRes",
    "isDeleted", "isExpunged", "dateExpunged", "remappedRef", "recordName", "recordType", "recordChangeTag",
    "masterRef", "adjustmentRenderType", "assetDate", "addedDate", "isFavorite", "isHidden", "orientation",
    "duration", "assetSubtype", "assetSubtypeV2", "assetHDRType", "burstFlags", "burstFlagsExt", "burstId",
    "captionEnc", "locationEnc", "locationV2Enc", "locationLatitude", "locationLongitude", "adjustmentType",
    "timeZoneOffset", "vidComplDurValue", "vidComplDurScale", "vidComplDispValue", "vidComplDispScale",
    "keywordsEnc", "extendedDescEnc", "adjustedMediaMetaDataEnc", "adjustmentSimpleDataEnc",
    "vidComplVisibilityState", "customRenderedValue", "containerId", "itemId", "position", "isKeyAsset",
]

# Hosts allowed for HTTP GET after authentication (metadata/setup only).
GET_ALLOWED_HOST_SUFFIXES = ("setup.icloud.com", "idmsa.apple.com")

EXIT_OK, EXIT_USAGE, EXIT_VERSION, EXIT_AUTH, EXIT_MFA, EXIT_GUARD, EXIT_ERROR = 0, 2, 6, 3, 4, 5, 1


class GuardViolation(RuntimeError):
    pass


def pct(n: int, d: int) -> float:
    return round(100.0 * n / d, 1) if d else 0.0


def private_dir(path: str) -> str:
    path = os.path.abspath(os.path.expanduser(path))
    os.makedirs(path, mode=0o700, exist_ok=True)
    st = os.stat(path)
    if st.st_uid != os.getuid() or stat.S_IMODE(st.st_mode) & 0o077:
        raise SystemExit(f"STOP: output directory must be owned by you and mode 0700 (got {oct(stat.S_IMODE(st.st_mode))})")
    return path


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--cookie-directory", required=True)
    parser.add_argument("--out-dir", required=True)
    parser.add_argument("--xmp-dir", default=None, help="Path A scratch dir (folder-structure none, name-id7)")
    parser.add_argument("--limit", type=int, default=HARD_LIMIT)
    parser.add_argument("--adp-web-access", action="store_true",
                        help="Only if the 02D-A auth-only run used --adp-web-access")
    args = parser.parse_args()

    limit = max(1, min(args.limit, HARD_LIMIT))
    username = os.environ.get("AGR_ICLOUD_USERNAME", "")
    if not username:
        print("STOP: AGR_ICLOUD_USERNAME is not set", file=sys.stderr)
        return EXIT_USAGE
    out_dir = private_dir(args.out_dir)

    # Pinned version check before any network use.
    from foundation import version_info  # icloudpd's own package
    if version_info.version != EXPECTED_VERSION:
        print(f"STOP: icloudpd version {version_info.version} != {EXPECTED_VERSION}", file=sys.stderr)
        return EXIT_VERSION

    import pyicloud_ipd.services.photos as photos_mod
    from pyicloud_ipd.base import PyiCloudService
    from pyicloud_ipd.exceptions import PyiCloudFailedLoginException
    from pyicloud_ipd.file_match import FileMatchPolicy
    from pyicloud_ipd.item_type import AssetItemType
    from pyicloud_ipd.version_size import AssetVersionSize
    from icloudpd.base import build_filename_cleaner
    from icloudpd.filename_policies import create_filename_builder

    blocked: Counter[str] = Counter()

    def refuse_download(*_a, **_k):
        blocked["download_asset"] += 1
        raise GuardViolation("media download is blocked in this probe")

    photos_mod.download_asset = refuse_download  # guard 1

    started = time.monotonic()
    try:
        icloud = PyiCloudService(
            "com",
            username,
            lambda: None,  # never supply a password: stored session only
            cookie_directory=os.path.expanduser(args.cookie_directory),
        )
    except PyiCloudFailedLoginException:
        print("STOP: stored session not accepted (no password is supplied by design)", file=sys.stderr)
        return EXIT_AUTH
    except Exception as error:  # noqa: BLE001
        print(f"STOP: authentication error type={type(error).__name__}", file=sys.stderr)
        return EXIT_AUTH
    if icloud.requires_2fa or icloud.requires_2sa:
        print("STOP: Apple requires 2FA/2SA; not prompting in this probe", file=sys.stderr)
        return EXIT_MFA
    if args.adp_web_access:
        icloud.request_pcs_consent("photos")
    auth_seconds = round(time.monotonic() - started, 1)

    # Guard 2: after auth, refuse GETs to anything but setup/auth hosts.
    original_get = icloud.session.get

    def guarded_get(url, *a, **k):
        host = (urlparse(url).hostname or "").lower()
        if not host.endswith(GET_ALLOWED_HOST_SUFFIXES):
            blocked["http_get"] += 1
            raise GuardViolation("HTTP GET outside setup/auth hosts is blocked")
        return original_get(url, *a, **k)

    icloud.session.get = guarded_get

    name_id7 = create_filename_builder(FileMatchPolicy.NAME_ID7, build_filename_cleaner(False))

    n = 0
    asset_presence: Counter[str] = Counter()
    master_presence: Counter[str] = Counter()
    either_presence: Counter[str] = Counter()
    item_types: Counter[str] = Counter()
    duration_types: Counter[str] = Counter()
    masters_seen: Counter[str] = Counter()
    asset_names_present = asset_differs_from_master = has_date = has_offset = 0
    checksum_present = 0
    checksum_len_hist: Counter[int] = Counter()
    versions_hist: Counter[str] = Counter()
    screenshots = movies = movies_with_duration = 0
    expected_xmp: set[str] = set()
    dates: list[float] = []

    enum_started = time.monotonic()
    try:
        library = icloud.photos
        library.ensure_indexing_checked()
        album = library.all
        for asset in itertools.islice(album, limit):
            n += 1
            a_fields = asset._asset_record.get("fields", {})
            m_fields = asset._master_record.get("fields", {})
            for key in DESIRED_KEYS:
                in_a, in_m = key in a_fields, key in m_fields
                asset_presence[key] += in_a
                master_presence[key] += in_m
                either_presence[key] += in_a or in_m
            asset_rn = asset._asset_record.get("recordName")
            master_rn = asset._master_record.get("recordName")
            asset_names_present += bool(asset_rn) and bool(master_rn)
            asset_differs_from_master += bool(asset_rn) and asset_rn != master_rn
            if master_rn:
                masters_seen[master_rn] += 1
            it = asset.item_type
            item_types[it.name if it else "UNKNOWN"] += 1
            if it == AssetItemType.MOVIE:
                movies += 1
                if "duration" in a_fields or "duration" in m_fields:
                    movies_with_duration += 1
                    v = (a_fields.get("duration") or m_fields.get("duration") or {}).get("value")
                    duration_types[type(v).__name__] += 1
            has_date += asset.has_asset_date
            has_offset += "timeZoneOffset" in a_fields
            if asset.has_asset_date:
                dates.append(asset.asset_date.timestamp())
            screenshots += asset.is_screenshot
            versions = asset.versions
            versions_hist[str(len(versions))] += 1
            original = versions.get(AssetVersionSize.ORIGINAL)
            if original is not None and original.checksum:
                checksum_present += 1
                checksum_len_hist[len(str(original.checksum))] += 1
            expected_xmp.add(name_id7(asset) + ".xmp")
    except GuardViolation:
        pass
    except Exception as error:  # noqa: BLE001
        print(f"STOP: enumeration error type={type(error).__name__}", file=sys.stderr)
        return EXIT_ERROR
    enum_seconds = round(time.monotonic() - enum_started, 1)

    if len(dates) >= 2:
        inc = all(b >= a for a, b in zip(dates, dates[1:]))
        dec = all(b <= a for a, b in zip(dates, dates[1:]))
        order = "oldest_first" if inc and not dec else "newest_first" if dec and not inc else "mixed_or_equal"
    else:
        order = "insufficient"

    xmp_join = None
    if args.xmp_dir:
        present = {f for f in os.listdir(os.path.expanduser(args.xmp_dir)) if f.endswith(".xmp")}
        xmp_join = {
            "xmp_files_in_path_a": len(present),
            "probe_expected_names": len(expected_xmp),
            "matched_by_name_id7_filename": len(present & expected_xmp),
        }

    report = {
        "probe": "AGR-REN-02D-B2-pathB",
        "icloudpd_version": version_info.version,
        "icloudpd_commit": version_info.commit_sha,
        "limit": limit,
        "assets_processed": n,
        "auth_seconds": auth_seconds,
        "enumeration_seconds": enum_seconds,
        "guard_blocked_attempts": dict(blocked),
        "identity": {
            "asset_and_master_recordName_present_pct": pct(asset_names_present, n),
            "asset_recordName_differs_from_master_count": asset_differs_from_master,
            "assets_sharing_a_master_count": sum(c for c in masters_seen.values() if c > 1),
            "distinct_name_id7_filenames": len(expected_xmp),
        },
        "dates": {
            "has_asset_date_pct": pct(has_date, n),
            "timeZoneOffset_present_pct": pct(has_offset, n),
            "enumeration_order": order,
        },
        "types": dict(item_types),
        "screenshots": screenshots,
        "movies": movies,
        "movies_with_duration_key": movies_with_duration,
        "duration_value_types": dict(duration_types),
        "original_checksum_present_pct": pct(checksum_present, n),
        "original_checksum_length_hist": {str(k): v for k, v in checksum_len_hist.items()},
        "version_count_hist": dict(versions_hist),
        "field_presence_pct": {
            k: {"asset": pct(asset_presence[k], n), "master": pct(master_presence[k], n),
                "either": pct(either_presence[k], n)}
            for k in DESIRED_KEYS
        },
        "xmp_join": xmp_join,
    }

    out_path = os.path.join(out_dir, "path-b-aggregate.json")
    fd = os.open(out_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=2, sort_keys=True)

    # Terminal/clipboard summary: aggregates only.
    never = [k for k in DESIRED_KEYS if either_presence[k] == 0]
    print(f"PATH_B assets={n} limit={limit} auth_s={auth_seconds} enum_s={enum_seconds}")
    print(f"PATH_B guard_blocked={sum(blocked.values())}")
    print(f"PATH_B identity={json.dumps(report['identity'], sort_keys=True)}")
    print(f"PATH_B dates={json.dumps(report['dates'], sort_keys=True)}")
    print(f"PATH_B types={json.dumps(report['types'], sort_keys=True)} movies_with_duration={movies_with_duration}/{movies} duration_types={json.dumps(report['duration_value_types'])}")
    print(f"PATH_B checksum_present_pct={report['original_checksum_present_pct']} lengths={json.dumps(report['original_checksum_length_hist'])}")
    print(f"PATH_B keys_never_present={len(never)}/{len(DESIRED_KEYS)}: {','.join(never)}")
    print(f"PATH_B xmp_join={json.dumps(xmp_join, sort_keys=True)}")
    print(f"PATH_B report_sha256_follows_in_runbook path=<private>/path-b-aggregate.json")

    if blocked:
        print("FAIL: a blocked download/GET was attempted", file=sys.stderr)
        return EXIT_GUARD
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
