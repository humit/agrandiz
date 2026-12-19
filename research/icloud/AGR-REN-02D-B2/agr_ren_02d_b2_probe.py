#!/usr/bin/env python3
"""AGR-REN-02D-B2 Path B: bounded, metadata-only icloudpd 1.36.2 library probe.

Read-only research probe. It enumerates at most 20 assets of the primary
library through the pinned pyicloud_ipd API, reusing an existing session, and
records ONLY aggregate counts and field-state percentages. It never writes or
prints asset names, ids, dates, captions, coordinates, URLs or checksums.

Modes
  --self-check              assert the pinned library version/commit; no network
  (default)                 run the probe; aggregate JSON report only
  --render-receipt REPORT   validate a report and print aggregate receipt lines

Fail-closed rules (run mode)
  * Library version 1.36.2 and commit 7c6eb78 are asserted before any network use.
  * The username comes from AGR_ICLOUD_USERNAME (never argv) and is never printed.
  * The password provider always returns None, so only a stored session can be
    used; Apple 2FA/2SA stops the run without prompting.
  * Network guard, installed before the library is constructed, at the
    transport layer (requests.adapters.HTTPAdapter.send, which every requests
    call and every redirect hop goes through) plus a DNS backstop
    (socket.getaddrinfo). Allowed requests are derived from the pinned source
    (see NetworkPolicy). Any redirect response is refused. Any blocked attempt
    makes the run FAIL (exit 5).
  * pyicloud_ipd's download_asset is replaced by a function that raises.
  * The output directory must be an existing, empty, non-symlink 0700 directory
    owned by the caller; the report is created exclusively (O_EXCL|O_NOFOLLOW).
  * The session directory tree is checked (no symlinks, owner, 0700/0600)
    before network use; file contents are never read by this script.
  * Hard upper bound of 20 assets regardless of --limit.

Normally started by runbook.sh with the repository-local venv interpreter
($AGRANDIZ_HOME/.agrandiz/runtime/icloudpd-lib/1.36.2/venv/bin/python).
"""

from __future__ import annotations

import argparse
import itertools
import json
import os
import re
import socket
import stat
import sys
import time
from collections import Counter
from typing import Any, Callable, Dict, Iterable, List, Optional
from urllib.parse import urlsplit

HARD_LIMIT = 20
EXPECTED_VERSION = "1.36.2"
EXPECTED_COMMIT = "7c6eb78"

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_USAGE = 2
EXIT_AUTH = 3
EXIT_MFA = 4
EXIT_GUARD = 5
EXIT_VERSION = 6
EXIT_FS = 7
EXIT_REPORT = 8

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
VALUE_STATES = ("missing", "null", "empty", "valid")


class GuardViolation(RuntimeError):
    pass


# ---------------------------------------------------------------------------
# Network policy, derived from the pinned v1.36.2 source (com domain only):
#   stored-session login: PyiCloudService.authenticate -> _validate_token
#     POST https://setup.icloud.com/setup/ws/1/validate          (base.py:126, 325-336, 629-631)
#     With no valid session the password provider returns None and the library
#     raises before any further request (base.py:340-347); SRP sign-in on
#     idmsa.apple.com is therefore never needed and is refused.
#   optional ADP web access: request_pcs_consent (base.py:1085-1143)
#     POST setup.icloud.com/setup/ws/1/requestWebAccessState, requestPCS
#     GET  setup.icloud.com/setup/ws/1/generateSessionIdToken
#     enableDeviceConsentForPCS (device approval prompt) is refused: interactive.
#   metadata: PhotosService/PhotoLibrary/PhotoAlbum, all POST
#     {ckdatabasews}/database/1/com.apple.photos.cloud/production/private/
#       zones/list | records/query | internal/records/query/batch
#     (photos.py:360, 497, 727, 771-772, 811, 824). Service root comes from the
#     account's webservices["ckdatabasews"]["url"] (base.py:370, 1145-1156).
#   Media downloads (session.get on downloadURL, photos.py:158-171) are refused.
# ---------------------------------------------------------------------------
SETUP_HOST = "setup.icloud.com"
SETUP_PREFIX = "/setup/ws/1/"
PHOTOS_PREFIX = "/database/1/com.apple.photos.cloud/production/private/"
PHOTOS_ENDPOINTS = ("zones/list", "records/query", "internal/records/query/batch")
ADP_RULES = {("POST", "requestWebAccessState"), ("POST", "requestPCS"), ("GET", "generateSessionIdToken")}


def _host_port(url: str):
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.username or parts.password:
        return None, None, None
    try:
        port = parts.port
    except ValueError:
        return None, None, None
    host = (parts.hostname or "").lower().rstrip(".")
    return host, port, parts.path


def valid_ckdatabasews_root(url: str) -> Optional[str]:
    """Return the exact host of a ckdatabasews service root, or None if unacceptable."""
    host, port, path = _host_port(url)
    if not host or port not in (None, 443) or path not in ("", "/"):
        return None
    labels = host.split(".")
    if len(labels) < 3 or labels[-2:] != ["icloud", "com"] or not all(labels):
        return None
    return host


class NetworkPolicy:
    def __init__(self, allow_adp: bool = False) -> None:
        self.phase = "auth"
        self.allow_adp = allow_adp
        self.photos_host: Optional[str] = None

    def enter_metadata_phase(self, ckdatabasews_root: str) -> None:
        host = valid_ckdatabasews_root(ckdatabasews_root)
        if host is None:
            raise GuardViolation("ckdatabasews service root is not an https *.icloud.com host")
        self.photos_host = host
        self.phase = "metadata"

    def allowed_hosts(self) -> set:
        hosts = {SETUP_HOST}
        if self.photos_host:
            hosts.add(self.photos_host)
        return hosts

    def check(self, method: str, url: str) -> Optional[str]:
        """Return None if allowed, else a short reason."""
        method = (method or "").upper()
        host, port, path = _host_port(url)
        if host is None:
            return "scheme/userinfo/port"
        if port not in (None, 443):
            return "port"
        if self.phase == "auth":
            if host != SETUP_HOST or not path.startswith(SETUP_PREFIX):
                return "host/path (auth phase)"
            name = path[len(SETUP_PREFIX):]
            if (method, name) == ("POST", "validate"):
                return None
            if self.allow_adp and (method, name) in ADP_RULES:
                return None
            return "endpoint (auth phase)"
        if self.phase == "metadata":
            if host != self.photos_host or method != "POST" or not path.startswith(PHOTOS_PREFIX):
                return "host/method/path (metadata phase)"
            if path[len(PHOTOS_PREFIX):] not in PHOTOS_ENDPOINTS:
                return "endpoint (metadata phase)"
            return None
        return "phase"


def install_network_guard(policy: NetworkPolicy, blocked: Counter,
                          adapter_cls: Any = None, base_send: Optional[Callable] = None) -> None:
    """Guard every requests transport call (incl. redirect hops) and DNS lookups."""
    if adapter_cls is None:
        from requests.adapters import HTTPAdapter as adapter_cls  # noqa: N813
    original_send = base_send or adapter_cls.send

    def guarded_send(self, request, *args, **kwargs):
        reason = policy.check(request.method, request.url)
        if reason:
            blocked["transport"] += 1
            raise GuardViolation(f"request refused by metadata-only policy: {reason}")
        response = original_send(self, request, *args, **kwargs)
        if getattr(response, "is_redirect", False) or 300 <= getattr(response, "status_code", 0) < 400:
            blocked["redirect"] += 1
            raise GuardViolation("redirect responses are refused by metadata-only policy")
        return response

    adapter_cls.send = guarded_send

    original_getaddrinfo = socket.getaddrinfo

    def guarded_getaddrinfo(host, *args, **kwargs):
        name = (host.decode() if isinstance(host, bytes) else str(host or "")).lower().rstrip(".")
        if name not in policy.allowed_hosts():
            blocked["dns"] += 1
            raise GuardViolation("DNS lookup refused by metadata-only policy")
        return original_getaddrinfo(host, *args, **kwargs)

    socket.getaddrinfo = guarded_getaddrinfo


# ---------------------------------------------------------------------------
# Filesystem checks (lstat only; never read contents)
# ---------------------------------------------------------------------------
def check_private_tree(root: str, dir_mode: int = 0o700, file_mode: int = 0o600) -> Optional[str]:
    uid = os.getuid()
    try:
        st = os.lstat(root)
    except OSError:
        return "missing"
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
        return "root not a real directory"
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        for name in [None] + dirnames + filenames:
            path = dirpath if name is None else os.path.join(dirpath, name)
            st = os.lstat(path)
            if stat.S_ISLNK(st.st_mode):
                return "symlink"
            if st.st_uid != uid:
                return "owner"
            mode = stat.S_IMODE(st.st_mode)
            if stat.S_ISDIR(st.st_mode):
                if mode != dir_mode:
                    return "directory mode"
            elif stat.S_ISREG(st.st_mode):
                if mode != file_mode:
                    return "file mode"
            else:
                return "special file"
    return None


def check_fresh_out_dir(path: str) -> Optional[str]:
    try:
        st = os.lstat(path)
    except OSError:
        return "missing"
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
        return "not a real directory"
    if st.st_uid != os.getuid() or stat.S_IMODE(st.st_mode) != 0o700:
        return "owner/mode"
    if os.listdir(path):
        return "not empty"
    return None


def write_exclusive(path: str, text: str) -> None:
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(text)


# ---------------------------------------------------------------------------
# Aggregation
# ---------------------------------------------------------------------------
def value_state(fields: Dict[str, Any], key: str) -> str:
    """missing | null | empty | valid. False and 0 are valid values."""
    if key not in fields:
        return "missing"
    entry = fields[key]
    if entry is None:
        return "null"
    if isinstance(entry, dict):
        if "value" not in entry or entry["value"] is None:
            return "null"
        value = entry["value"]
    else:
        value = entry
    if isinstance(value, (str, bytes, list, dict, tuple)) and len(value) == 0:
        return "empty"
    return "valid"


def pct(n: int, d: int) -> float:
    return round(100.0 * n / d, 1) if d else 0.0


def aggregate(assets: Iterable[Any], limit: int, deps: Dict[str, Any],
              xmp_names: Optional[set] = None) -> Dict[str, Any]:
    AssetItemType = deps["AssetItemType"]
    AssetVersionSize = deps["AssetVersionSize"]
    name_id7 = deps["name_id7"]

    n = 0
    states = {loc: {k: Counter() for k in DESIRED_KEYS} for loc in ("asset", "master", "either")}
    item_types: Counter = Counter()
    duration_states: Counter = Counter()
    duration_types: Counter = Counter()
    masters: Counter = Counter()
    ids_present = asset_differs = has_date = offset_valid = screenshots = movies = 0
    checksum_valid = 0
    checksum_len: Counter = Counter()
    versions_hist: Counter = Counter()
    expected_xmp: set = set()
    dates: List[float] = []

    for asset in itertools.islice(assets, limit):
        n += 1
        a_fields = asset._asset_record.get("fields", {}) or {}
        m_fields = asset._master_record.get("fields", {}) or {}
        for key in DESIRED_KEYS:
            sa, sm = value_state(a_fields, key), value_state(m_fields, key)
            states["asset"][key][sa] += 1
            states["master"][key][sm] += 1
            best = max((sa, sm), key=VALUE_STATES.index)
            states["either"][key][best] += 1
        a_rn = asset._asset_record.get("recordName")
        m_rn = asset._master_record.get("recordName")
        ids_present += bool(a_rn) and bool(m_rn)
        asset_differs += bool(a_rn) and bool(m_rn) and a_rn != m_rn
        if m_rn:
            masters[m_rn] += 1
        it = asset.item_type
        item_types[it.name if it is not None else "UNKNOWN"] += 1
        if it == AssetItemType.MOVIE:
            movies += 1
            ds = max((value_state(a_fields, "duration"), value_state(m_fields, "duration")), key=VALUE_STATES.index)
            duration_states[ds] += 1
            if ds == "valid":
                src = a_fields if value_state(a_fields, "duration") == "valid" else m_fields
                entry = src["duration"]
                v = entry.get("value") if isinstance(entry, dict) else entry
                duration_types[type(v).__name__] += 1
        has_date += bool(asset.has_asset_date)
        offset_valid += value_state(a_fields, "timeZoneOffset") == "valid"
        if asset.has_asset_date:
            dates.append(asset.asset_date.timestamp())
        screenshots += bool(asset.is_screenshot)
        versions = asset.versions
        versions_hist[str(len(versions))] += 1
        original = versions.get(AssetVersionSize.ORIGINAL)
        if original is not None and original.checksum:
            checksum_valid += 1
            checksum_len[str(len(str(original.checksum)))] += 1
        expected_xmp.add(name_id7(asset) + ".xmp")

    if len(dates) >= 2:
        inc = all(b >= a for a, b in zip(dates, dates[1:]))
        dec = all(b <= a for a, b in zip(dates, dates[1:]))
        order = "oldest_first" if inc and not dec else "newest_first" if dec and not inc else "mixed_or_equal"
    else:
        order = "insufficient"

    xmp_join = None
    if xmp_names is not None:
        xmp_join = {
            "xmp_files_in_path_a": len(xmp_names),
            "probe_expected_names": len(expected_xmp),
            "matched_by_name_id7_filename": len(xmp_names & expected_xmp),
        }

    return {
        "assets_processed": n,
        "identity": {
            "asset_and_master_recordName_present_pct": pct(ids_present, n),
            "asset_recordName_differs_from_master_count": asset_differs,
            "assets_sharing_a_master_count": sum(c for c in masters.values() if c > 1),
            "distinct_name_id7_filenames": len(expected_xmp),
        },
        "dates": {
            "has_asset_date_pct": pct(has_date, n),
            "timeZoneOffset_valid_pct": pct(offset_valid, n),
            "enumeration_order": order,
        },
        "types": dict(item_types),
        "screenshots": screenshots,
        "movies": movies,
        "movie_duration_states": {s: duration_states[s] for s in VALUE_STATES},
        "movie_duration_value_types": dict(duration_types),
        "original_checksum_valid_pct": pct(checksum_valid, n),
        "original_checksum_length_hist": dict(checksum_len),
        "version_count_hist": dict(versions_hist),
        "field_states_pct": {
            k: {loc: {s: pct(states[loc][k][s], n) for s in VALUE_STATES} for loc in ("asset", "master", "either")}
            for k in DESIRED_KEYS
        },
        "xmp_join": xmp_join,
    }


# ---------------------------------------------------------------------------
# Receipt rendering (strict whitelist validation)
# ---------------------------------------------------------------------------
_NUM = (int, float)


def _is_count(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= 10**6


def _is_pct(v: Any) -> bool:
    return isinstance(v, _NUM) and not isinstance(v, bool) and 0 <= v <= 100


def validate_report(r: Dict[str, Any]) -> List[str]:
    errors: List[str] = []

    def need(cond: bool, msg: str) -> None:
        if not cond:
            errors.append(msg)

    expected_top = {"probe", "icloudpd_version", "icloudpd_commit", "limit", "assets_processed", "auth_seconds",
                    "enumeration_seconds", "guard_blocked_attempts", "identity", "dates", "types", "screenshots",
                    "movies", "movie_duration_states", "movie_duration_value_types", "original_checksum_valid_pct",
                    "original_checksum_length_hist", "version_count_hist", "field_states_pct", "xmp_join"}
    need(isinstance(r, dict) and set(r) == expected_top, "top-level keys")
    if errors:
        return errors
    need(r["probe"] == "AGR-REN-02D-B2-pathB", "probe id")
    need(r["icloudpd_version"] == EXPECTED_VERSION and r["icloudpd_commit"] == EXPECTED_COMMIT, "version/commit")
    need(_is_count(r["limit"]) and 1 <= r["limit"] <= HARD_LIMIT, "limit")
    need(_is_count(r["assets_processed"]) and r["assets_processed"] <= HARD_LIMIT, "assets_processed bound")
    need(isinstance(r["auth_seconds"], _NUM) and isinstance(r["enumeration_seconds"], _NUM), "timings")
    g = r["guard_blocked_attempts"]
    need(isinstance(g, dict) and set(g) <= {"transport", "redirect", "dns", "download_asset"}
         and all(_is_count(v) for v in g.values()), "guard counters")
    idn = r["identity"]
    need(isinstance(idn, dict) and set(idn) == {"asset_and_master_recordName_present_pct",
                                                "asset_recordName_differs_from_master_count",
                                                "assets_sharing_a_master_count", "distinct_name_id7_filenames"}
         and _is_pct(idn.get("asset_and_master_recordName_present_pct"))
         and all(_is_count(idn.get(k)) for k in ("asset_recordName_differs_from_master_count",
                                                  "assets_sharing_a_master_count", "distinct_name_id7_filenames")),
         "identity")
    d = r["dates"]
    need(isinstance(d, dict) and set(d) == {"has_asset_date_pct", "timeZoneOffset_valid_pct", "enumeration_order"}
         and _is_pct(d.get("has_asset_date_pct")) and _is_pct(d.get("timeZoneOffset_valid_pct"))
         and d.get("enumeration_order") in ("oldest_first", "newest_first", "mixed_or_equal", "insufficient"), "dates")
    need(isinstance(r["types"], dict) and set(r["types"]) <= {"IMAGE", "MOVIE", "UNKNOWN"}
         and all(_is_count(v) for v in r["types"].values()), "types")
    need(_is_count(r["screenshots"]) and _is_count(r["movies"]), "counts")
    ds = r["movie_duration_states"]
    need(isinstance(ds, dict) and set(ds) == set(VALUE_STATES) and all(_is_count(v) for v in ds.values()), "duration states")
    dt = r["movie_duration_value_types"]
    need(isinstance(dt, dict) and set(dt) <= {"int", "float", "str", "bool", "list", "dict"}
         and all(_is_count(v) for v in dt.values()), "duration types")
    need(_is_pct(r["original_checksum_valid_pct"]), "checksum pct")
    for name in ("original_checksum_length_hist", "version_count_hist"):
        h = r[name]
        need(isinstance(h, dict) and all(re.fullmatch(r"\d{1,4}", k) and _is_count(v) for k, v in h.items()), name)
    fs = r["field_states_pct"]
    ok = isinstance(fs, dict) and set(fs) == set(DESIRED_KEYS)
    if ok:
        for v in fs.values():
            if not (isinstance(v, dict) and set(v) == {"asset", "master", "either"}
                    and all(isinstance(v[loc], dict) and set(v[loc]) == set(VALUE_STATES)
                            and all(_is_pct(x) for x in v[loc].values()) for loc in v)):
                ok = False
                break
    need(ok, "field states")
    xj = r["xmp_join"]
    need(xj is None or (isinstance(xj, dict) and set(xj) == {"xmp_files_in_path_a", "probe_expected_names",
                                                              "matched_by_name_id7_filename"}
                        and all(_is_count(v) for v in xj.values())), "xmp join")
    return errors


def render_receipt(r: Dict[str, Any]) -> List[str]:
    fs = r["field_states_pct"]
    never_valid = [k for k in DESIRED_KEYS if fs[k]["either"]["valid"] == 0]
    present_not_valid = [k for k in DESIRED_KEYS
                         if fs[k]["either"]["missing"] < 100 and fs[k]["either"]["valid"] < 100]
    j = lambda o: json.dumps(o, sort_keys=True, separators=(",", ":"))  # noqa: E731
    return [
        f"PATH_B_LIBRARY={r['icloudpd_version']}+{r['icloudpd_commit']} LIMIT={r['limit']} ASSETS={r['assets_processed']}",
        f"PATH_B_TIMING auth_s={r['auth_seconds']} enum_s={r['enumeration_seconds']}",
        f"PATH_B_GUARD_BLOCKED={sum(r['guard_blocked_attempts'].values())} detail={j(r['guard_blocked_attempts'])}",
        f"PATH_B_IDENTITY={j(r['identity'])}",
        f"PATH_B_DATES={j(r['dates'])}",
        f"PATH_B_TYPES={j(r['types'])} screenshots={r['screenshots']} movies={r['movies']}",
        f"PATH_B_MOVIE_DURATION states={j(r['movie_duration_states'])} types={j(r['movie_duration_value_types'])}",
        f"PATH_B_CHECKSUM valid_pct={r['original_checksum_valid_pct']} lengths={j(r['original_checksum_length_hist'])}",
        f"PATH_B_VERSIONS={j(r['version_count_hist'])}",
        f"PATH_B_KEYS_NEVER_VALID={len(never_valid)}/{len(DESIRED_KEYS)}:{','.join(never_valid)}",
        f"PATH_B_KEYS_PRESENT_BUT_NOT_ALWAYS_VALID={len(present_not_valid)}:{','.join(present_not_valid)}",
        f"PATH_B_XMP_JOIN={j(r['xmp_join'])}",
    ]


# ---------------------------------------------------------------------------
# Library access
# ---------------------------------------------------------------------------
def assert_pinned_library() -> Optional[str]:
    try:
        from foundation import version_info
    except Exception:  # noqa: BLE001
        return "icloudpd library not importable"
    if (version_info.version, version_info.commit_sha) != (EXPECTED_VERSION, EXPECTED_COMMIT):
        return "icloudpd library version/commit mismatch"
    return None


def run_probe(args: argparse.Namespace) -> int:
    limit = max(1, min(args.limit, HARD_LIMIT))
    username = os.environ.get("AGR_ICLOUD_USERNAME", "")
    if not username:
        print("STOP: AGR_ICLOUD_USERNAME is not set", file=sys.stderr)
        return EXIT_USAGE

    problem = assert_pinned_library()
    if problem:
        print(f"STOP: {problem}", file=sys.stderr)
        return EXIT_VERSION

    out_dir = os.path.abspath(args.out_dir)
    cookie_dir = os.path.abspath(os.path.expanduser(args.cookie_directory))
    for label, reason in (("output directory", check_fresh_out_dir(out_dir)),
                          ("session directory", check_private_tree(cookie_dir))):
        if reason:
            print(f"STOP: {label} rejected ({reason})", file=sys.stderr)
            return EXIT_FS
    xmp_names = None
    if args.xmp_dir:
        reason = check_private_tree(os.path.abspath(args.xmp_dir))
        if reason:
            print(f"STOP: xmp directory rejected ({reason})", file=sys.stderr)
            return EXIT_FS
        xmp_names = {f for f in os.listdir(args.xmp_dir) if f.endswith(".xmp")}

    blocked: Counter = Counter()
    policy = NetworkPolicy(allow_adp=args.adp_web_access)
    install_network_guard(policy, blocked)  # before the library touches the network

    import pyicloud_ipd.services.photos as photos_mod
    from pyicloud_ipd.base import PyiCloudService
    from pyicloud_ipd.exceptions import PyiCloudFailedLoginException
    from pyicloud_ipd.file_match import FileMatchPolicy
    from pyicloud_ipd.item_type import AssetItemType
    from pyicloud_ipd.version_size import AssetVersionSize
    from icloudpd.base import build_filename_cleaner
    from icloudpd.filename_policies import create_filename_builder

    def refuse_download(*_a: Any, **_k: Any) -> Any:
        blocked["download_asset"] += 1
        raise GuardViolation("media download is blocked in this probe")

    photos_mod.download_asset = refuse_download

    report: Optional[Dict[str, Any]] = None
    rc = EXIT_OK
    started = time.monotonic()
    auth_seconds = 0.0
    try:
        try:
            icloud = PyiCloudService("com", username, lambda: None, cookie_directory=cookie_dir)
        except PyiCloudFailedLoginException:
            print("STOP: stored session not accepted (no password is supplied by design)", file=sys.stderr)
            return EXIT_AUTH
        if icloud.requires_2fa or icloud.requires_2sa:
            print("STOP: Apple requires 2FA/2SA; not prompting in this probe", file=sys.stderr)
            return EXIT_MFA
        if args.adp_web_access:
            icloud.request_pcs_consent("photos")
        auth_seconds = round(time.monotonic() - started, 1)
        policy.enter_metadata_phase(icloud._get_webservice_url("ckdatabasews"))

        enum_started = time.monotonic()
        library = icloud.photos
        library.ensure_indexing_checked()
        deps = {
            "AssetItemType": AssetItemType,
            "AssetVersionSize": AssetVersionSize,
            "name_id7": create_filename_builder(FileMatchPolicy.NAME_ID7, build_filename_cleaner(False)),
        }
        agg = aggregate(library.all, limit, deps, xmp_names)
        enum_seconds = round(time.monotonic() - enum_started, 1)
    except GuardViolation as error:
        print(f"FAIL: {error}", file=sys.stderr)
        return EXIT_GUARD
    except Exception as error:  # noqa: BLE001
        print(f"STOP: probe error type={type(error).__name__}", file=sys.stderr)
        return EXIT_GUARD if blocked else EXIT_ERROR

    from foundation import version_info
    report = {
        "probe": "AGR-REN-02D-B2-pathB",
        "icloudpd_version": version_info.version,
        "icloudpd_commit": version_info.commit_sha,
        "limit": limit,
        "auth_seconds": auth_seconds,
        "enumeration_seconds": enum_seconds,
        "guard_blocked_attempts": dict(blocked),
        **agg,
    }
    errors = validate_report(report)
    if errors:
        print(f"FAIL: report validation: {','.join(errors)}", file=sys.stderr)
        return EXIT_REPORT
    write_exclusive(os.path.join(out_dir, "path-b-aggregate.json"), json.dumps(report, indent=2, sort_keys=True))
    if blocked:
        print("FAIL: a blocked network/download attempt occurred", file=sys.stderr)
        rc = EXIT_GUARD
    return rc


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="AGR-REN-02D-B2 Path B probe")
    parser.add_argument("--self-check", action="store_true")
    parser.add_argument("--render-receipt", metavar="REPORT")
    parser.add_argument("--cookie-directory")
    parser.add_argument("--out-dir")
    parser.add_argument("--xmp-dir", default=None)
    parser.add_argument("--limit", type=int, default=HARD_LIMIT)
    parser.add_argument("--adp-web-access", action="store_true")
    args = parser.parse_args(argv)

    if args.self_check:
        problem = assert_pinned_library()
        if problem:
            print(f"SELF_CHECK=FAIL ({problem})")
            return EXIT_VERSION
        print(f"SELF_CHECK=PASS {EXPECTED_VERSION}+{EXPECTED_COMMIT}")
        return EXIT_OK

    if args.render_receipt:
        try:
            st = os.lstat(args.render_receipt)
            if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
                raise ValueError("not a regular file")
            with open(args.render_receipt, encoding="utf-8") as fh:
                report = json.load(fh)
        except (OSError, ValueError):
            print("PATH_B_REPORT=INVALID (unreadable)")
            return EXIT_REPORT
        errors = validate_report(report)
        if errors:
            print(f"PATH_B_REPORT=INVALID ({','.join(errors)})")
            return EXIT_REPORT
        for line in render_receipt(report):
            print(line)
        if sum(report["guard_blocked_attempts"].values()):
            return EXIT_GUARD
        return EXIT_OK

    if not args.cookie_directory or not args.out_dir:
        parser.error("--cookie-directory and --out-dir are required")
    return run_probe(args)


if __name__ == "__main__":
    sys.exit(main())
