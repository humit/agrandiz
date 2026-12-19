"""Offline unit tests for agr_ren_02d_b2_probe.py (network policy, guard, filesystem, aggregation, receipt).

Synthetic data only. The transport tests never open a socket: the guard refuses first, or an
injected base_send returns a synthetic response. Needs the `requests` package (present in the
Path B venv); those tests are skipped if it is missing.
"""

from __future__ import annotations

import importlib.util
import io
import json
import os
import socket
import sys
import tempfile
import unittest
from collections import Counter
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("probe", HERE.parent / "agr_ren_02d_b2_probe.py")
probe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(probe)

try:
    import requests
    from requests.adapters import HTTPAdapter
except ImportError:  # pragma: no cover
    requests = None

SETUP = "https://setup.icloud.com/setup/ws/1/"
CK_ROOT = "https://p00-ckdatabasews.icloud.com:443"
PHOTOS = "https://p00-ckdatabasews.icloud.com" + probe.PHOTOS_PREFIX


class PolicyTests(unittest.TestCase):
    def test_auth_phase_allows_only_validate_post(self):
        p = probe.NetworkPolicy()
        self.assertIsNone(p.check("POST", SETUP + "validate"))
        self.assertIsNone(p.check("post", SETUP + "validate?clientBuildNumber=1"))
        for method, url in [
            ("GET", SETUP + "validate"),
            ("POST", SETUP + "accountLogin"),
            ("POST", SETUP + "requestPCS"),
            ("POST", SETUP + "enableDeviceConsentForPCS"),
            ("POST", "https://idmsa.apple.com/appleauth/auth/signin/init"),
            ("POST", "http://setup.icloud.com/setup/ws/1/validate"),
            ("POST", "https://setup.icloud.com:8443/setup/ws/1/validate"),
            ("POST", "https://user:pw@setup.icloud.com/setup/ws/1/validate"),
            ("POST", "https://setup.icloud.com.evil.invalid/setup/ws/1/validate"),
            ("POST", "https://evilsetup.icloud.com/setup/ws/1/validate"),
            ("POST", "https://setup.icloud.com/other/validate"),
            ("POST", PHOTOS + "records/query"),
        ]:
            self.assertIsNotNone(p.check(method, url), (method, url))

    def test_adp_rules_only_when_enabled(self):
        off, on = probe.NetworkPolicy(False), probe.NetworkPolicy(True)
        for method, name in probe.ADP_RULES:
            self.assertIsNotNone(off.check(method, SETUP + name))
            self.assertIsNone(on.check(method, SETUP + name))
        self.assertIsNotNone(on.check("POST", SETUP + "enableDeviceConsentForPCS"))
        self.assertIsNotNone(on.check("GET", SETUP + "requestPCS"))

    def test_metadata_phase(self):
        p = probe.NetworkPolicy()
        p.enter_metadata_phase(CK_ROOT)
        for ep in probe.PHOTOS_ENDPOINTS:
            self.assertIsNone(p.check("POST", PHOTOS + ep + "?remapEnums=true"))
        for method, url in [
            ("GET", PHOTOS + "records/query"),
            ("POST", PHOTOS + "records/modify"),
            ("POST", PHOTOS.replace("private", "shared") + "records/query"),
            ("POST", "https://p01-ckdatabasews.icloud.com" + probe.PHOTOS_PREFIX + "records/query"),
            ("POST", SETUP + "validate"),
            ("GET", "https://cvws.icloud-content.com/B/synthetic"),
        ]:
            self.assertIsNotNone(p.check(method, url), (method, url))

    def test_service_root_validation(self):
        for bad in ["http://p00-ckdatabasews.icloud.com", "https://ckdatabasews.icloud.com.evil.invalid",
                    "https://icloud.com", "https://p00-ckdatabasews.icloud.com:8443",
                    "https://p00-ckdatabasews.icloud.com/x", "https://u@p00-ckdatabasews.icloud.com",
                    "https://evilicloud.com", "https://x..icloud.com"]:
            with self.assertRaises(probe.GuardViolation, msg=bad):
                probe.NetworkPolicy().enter_metadata_phase(bad)


@unittest.skipIf(requests is None, "requests not installed")
class GuardTests(unittest.TestCase):
    def setUp(self):
        self._send = HTTPAdapter.send
        self._gai = socket.getaddrinfo
        self.blocked = Counter()
        self.policy = probe.NetworkPolicy()
        self.sent = []

    def tearDown(self):
        HTTPAdapter.send = self._send
        socket.getaddrinfo = self._gai

    def install(self, status=200, location=None):
        def fake_send(adapter, request, *a, **k):
            self.sent.append((request.method, request.url))
            r = requests.Response()
            r.status_code = status
            r.url = request.url
            r.request = request
            r._content = b"{}"
            if location:
                r.headers["Location"] = location
            return r
        probe.install_network_guard(self.policy, self.blocked, HTTPAdapter, base_send=fake_send)

    def test_direct_requests_calls_blocked(self):
        self.install()
        with self.assertRaises(probe.GuardViolation):
            requests.get("https://example.invalid/")
        with self.assertRaises(probe.GuardViolation):
            requests.get(SETUP + "validate")
        with self.assertRaises(probe.GuardViolation):
            requests.Session().request("POST", "https://setup.icloud.com.evil.invalid/setup/ws/1/validate")
        self.assertEqual(self.blocked["transport"], 3)
        self.assertEqual(self.sent, [])

    def test_allowed_request_passes(self):
        self.install()
        self.assertEqual(requests.post(SETUP + "validate").status_code, 200)
        self.assertEqual(len(self.sent), 1)

    def test_redirect_refused_even_to_allowed_target(self):
        for target in ("https://evil.invalid/x", SETUP + "validate"):
            self.blocked.clear()
            self.sent.clear()
            HTTPAdapter.send = self._send
            self.install(status=302, location=target)
            with self.assertRaises(probe.GuardViolation):
                requests.post(SETUP + "validate")
            self.assertEqual(self.blocked["redirect"], 1)
            self.assertEqual(len(self.sent), 1)  # the redirect hop is never sent

    def test_redirect_hop_checked_without_following(self):
        self.install(status=307, location="https://evil.invalid/x")
        with self.assertRaises(probe.GuardViolation):
            requests.post(SETUP + "validate", allow_redirects=False)

    def test_dns_backstop(self):
        self.install()
        with self.assertRaises(probe.GuardViolation):
            socket.getaddrinfo("evil.invalid", 443)
        with self.assertRaises(probe.GuardViolation):
            socket.getaddrinfo(b"setup.icloud.com.evil.invalid", 443)
        self.assertEqual(self.blocked["dns"], 2)


class FilesystemTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "d"
        self.root.mkdir(mode=0o700)

    def tearDown(self):
        self.tmp.cleanup()

    def test_private_tree(self):
        f = self.root / "f"
        f.write_text("x")
        f.chmod(0o600)
        self.assertIsNone(probe.check_private_tree(str(self.root)))
        f.chmod(0o644)
        self.assertEqual(probe.check_private_tree(str(self.root)), "file mode")
        f.chmod(0o600)
        (self.root / "sub").mkdir(mode=0o755)
        self.assertEqual(probe.check_private_tree(str(self.root)), "directory mode")
        (self.root / "sub").rmdir()
        (self.root / "l").symlink_to(f)
        self.assertEqual(probe.check_private_tree(str(self.root)), "symlink")
        link = Path(self.tmp.name) / "rootlink"
        link.symlink_to(self.root)
        self.assertEqual(probe.check_private_tree(str(link)), "root not a real directory")

    @unittest.skipUnless(os.getuid() == 0, "changing ownership needs root")
    def test_private_tree_owner(self):
        f = self.root / "f"
        f.write_text("x")
        f.chmod(0o600)
        os.chown(f, 65534, 65534)
        self.assertEqual(probe.check_private_tree(str(self.root)), "owner")

    def test_fresh_out_dir_and_exclusive_write(self):
        self.assertIsNone(probe.check_fresh_out_dir(str(self.root)))
        target = self.root / "r.json"
        probe.write_exclusive(str(target), "{}")
        self.assertEqual(oct(target.stat().st_mode & 0o777), "0o600")
        with self.assertRaises(FileExistsError):
            probe.write_exclusive(str(target), "{}")
        self.assertEqual(probe.check_fresh_out_dir(str(self.root)), "not empty")
        link_target = Path(self.tmp.name) / "victim"
        (self.root / "s.json").symlink_to(link_target)
        with self.assertRaises(OSError):
            probe.write_exclusive(str(self.root / "s.json"), "{}")
        self.assertFalse(link_target.exists())
        self.root.chmod(0o755)
        os.remove(target)
        os.remove(self.root / "s.json")
        self.assertEqual(probe.check_fresh_out_dir(str(self.root)), "owner/mode")


class LibraryPinTests(unittest.TestCase):
    def _with_fake(self, version, commit):
        mod = SimpleNamespace(version=version, commit_sha=commit)
        pkg = SimpleNamespace(version_info=mod)
        saved = {k: sys.modules.get(k) for k in ("foundation", "foundation.version_info")}
        sys.modules["foundation"] = pkg
        sys.modules["foundation.version_info"] = mod
        try:
            return probe.assert_pinned_library()
        finally:
            for k, v in saved.items():
                if v is None:
                    sys.modules.pop(k, None)
                else:
                    sys.modules[k] = v

    def test_pin(self):
        self.assertIsNone(self._with_fake("1.36.2", "7c6eb78"))
        self.assertIsNotNone(self._with_fake("1.36.2", "0000000"))
        self.assertIsNotNone(self._with_fake("1.36.1", "7c6eb78"))


class AggregationTests(unittest.TestCase):
    def test_value_state(self):
        f = {"a": {"value": None}, "b": None, "c": {"value": ""}, "d": {"value": False}, "e": {"value": 0},
             "g": {"value": []}, "h": {"type": "X"}, "i": {"value": "x"}}
        self.assertEqual(probe.value_state(f, "missing"), "missing")
        self.assertEqual(probe.value_state(f, "a"), "null")
        self.assertEqual(probe.value_state(f, "b"), "null")
        self.assertEqual(probe.value_state(f, "h"), "null")
        self.assertEqual(probe.value_state(f, "c"), "empty")
        self.assertEqual(probe.value_state(f, "g"), "empty")
        self.assertEqual(probe.value_state(f, "d"), "valid")
        self.assertEqual(probe.value_state(f, "e"), "valid")
        self.assertEqual(probe.value_state(f, "i"), "valid")

    def _deps(self):
        from enum import Enum

        class IT(Enum):
            IMAGE = 1
            MOVIE = 2

        class VS(Enum):
            ORIGINAL = 1

        return {"AssetItemType": IT, "AssetVersionSize": VS, "name_id7": lambda a: a.n}, IT, VS

    def _asset(self, IT, VS, i, a_fields, movie=False):
        from datetime import datetime, timezone
        return SimpleNamespace(
            _asset_record={"recordName": f"a{i}", "fields": a_fields},
            _master_record={"recordName": f"m{i}", "fields": {}},
            item_type=IT.MOVIE if movie else IT.IMAGE, has_asset_date=True,
            asset_date=datetime.fromtimestamp(1000 - i, tz=timezone.utc), is_screenshot=False,
            versions={VS.ORIGINAL: SimpleNamespace(checksum=None if i == 0 else "c" * 10)}, n=f"n{i}")

    def test_null_vs_populated(self):
        deps, IT, VS = self._deps()
        assets = [
            self._asset(IT, VS, 0, {"captionEnc": {"value": None}, "timeZoneOffset": {"value": 0}}),
            self._asset(IT, VS, 1, {"captionEnc": {"value": "x"}, "timeZoneOffset": {"value": None}}),
            self._asset(IT, VS, 2, {"captionEnc": {"value": ""}}, movie=True),
            self._asset(IT, VS, 3, {"duration": {"value": 0}}, movie=True),
            self._asset(IT, VS, 4, {"duration": None}, movie=True),
        ]
        agg = probe.aggregate(assets, 20, deps, {"n0.xmp", "zz.xmp"})
        cap = agg["field_states_pct"]["captionEnc"]["asset"]
        self.assertEqual(cap, {"missing": 40.0, "null": 20.0, "empty": 20.0, "valid": 20.0})
        self.assertEqual(agg["dates"]["timeZoneOffset_valid_pct"], 20.0)
        self.assertEqual(agg["movie_duration_states"], {"missing": 1, "null": 1, "empty": 0, "valid": 1})
        self.assertEqual(agg["movie_duration_value_types"], {"int": 1})
        self.assertEqual(agg["original_checksum_valid_pct"], 80.0)
        self.assertEqual(agg["xmp_join"]["matched_by_name_id7_filename"], 1)
        self.assertEqual(agg["dates"]["enumeration_order"], "newest_first")

    def test_limit_enforced(self):
        deps, IT, VS = self._deps()
        gen = (self._asset(IT, VS, i, {}) for i in range(1, 100))
        self.assertEqual(probe.aggregate(gen, 20, deps)["assets_processed"], 20)


class ReceiptTests(unittest.TestCase):
    def _report(self):
        deps, IT, VS = AggregationTests()._deps()
        assets = [AggregationTests()._asset(IT, VS, i, {"timeZoneOffset": {"value": 0}}) for i in range(1, 4)]
        return {"probe": "AGR-REN-02D-B2-pathB", "icloudpd_version": "1.36.2", "icloudpd_commit": "7c6eb78",
                "limit": 20, "auth_seconds": 0.1, "enumeration_seconds": 0.2, "guard_blocked_attempts": {},
                **probe.aggregate(assets, 20, deps, set())}

    def test_valid_report_renders_aggregate_lines_only(self):
        r = self._report()
        self.assertEqual(probe.validate_report(r), [])
        lines = probe.render_receipt(r)
        self.assertTrue(all(l.startswith("PATH_B_") for l in lines))
        joined = "\n".join(lines)
        for leaked in ("a1", "m1", "cccccccccc", "n1"):
            self.assertNotIn(f'"{leaked}"', joined)

    def test_rejects_extra_or_unbounded(self):
        r = self._report()
        r["names"] = ["SENSITIVE"]
        self.assertTrue(probe.validate_report(r))
        r = self._report()
        r["assets_processed"] = 21
        self.assertTrue(probe.validate_report(r))
        r = self._report()
        r["identity"]["sample_recordName"] = "SENSITIVE"
        self.assertTrue(probe.validate_report(r))
        r = self._report()
        r["version_count_hist"] = {"SENSITIVE-NAME": 1}
        self.assertTrue(probe.validate_report(r))
        r = self._report()
        r["icloudpd_commit"] = "0000000"
        self.assertTrue(probe.validate_report(r))

    def test_render_cli_rejects_invalid_report(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "r.json"
            bad = self._report()
            bad["leak"] = "SENSITIVE-MARKER"
            p.write_text(json.dumps(bad))
            out = io.StringIO()
            with redirect_stdout(out):
                rc = probe.main(["--render-receipt", str(p)])
            self.assertEqual(rc, probe.EXIT_REPORT)
            self.assertNotIn("SENSITIVE-MARKER", out.getvalue())


def _real_library_pinned() -> bool:
    try:
        from foundation import version_info
        import pyicloud_ipd.base  # noqa: F401
    except Exception:  # noqa: BLE001
        return False
    return (version_info.version, version_info.commit_sha) == ("1.36.2", "7c6eb78")


@unittest.skipUnless(requests is not None and _real_library_pinned(),
                     "pinned icloudpd 1.36.2 library not importable (run with the Path B venv python)")
class RealLibraryGuardTests(unittest.TestCase):
    """Runs the REAL pinned pyicloud_ipd stored-session login against a synthetic transport.

    The injected base_send answers every request locally; no socket is opened. A synthetic
    session file (placeholder token, not a credential) lives in a temp directory.
    """

    def setUp(self):
        self._send = HTTPAdapter.send
        self._gai = socket.getaddrinfo
        self.tmp = tempfile.TemporaryDirectory()
        self.user = "synthetic@example.invalid"
        Path(self.tmp.name, "syntheticexampleinvalid.session").write_text(
            json.dumps({"session_token": "synthetic-placeholder", "account_country": "XX"}))
        self.sent = []
        self.blocked = Counter()

    def tearDown(self):
        HTTPAdapter.send = self._send
        socket.getaddrinfo = self._gai
        self.tmp.cleanup()

    def install(self, status, location=None):
        def fake_send(adapter, request, *a, **k):
            self.sent.append((request.method, request.url.split("?")[0]))
            r = requests.Response()
            r.status_code = status
            r.url = request.url
            r.request = request
            r._content = b"{}"
            r.headers["Content-Type"] = "application/json"
            if location:
                r.headers["Location"] = location
            return r
        probe.install_network_guard(probe.NetworkPolicy(), self.blocked, HTTPAdapter, base_send=fake_send)

    def test_rejected_session_stops_after_validate_only(self):
        from pyicloud_ipd.base import PyiCloudService
        from pyicloud_ipd.exceptions import PyiCloudFailedLoginException
        self.install(421)
        with self.assertRaises(PyiCloudFailedLoginException):
            PyiCloudService("com", self.user, lambda: None, cookie_directory=self.tmp.name)
        self.assertEqual(self.sent, [("POST", "https://setup.icloud.com/setup/ws/1/validate")])
        self.assertEqual(sum(self.blocked.values()), 0)

    def test_redirect_on_validate_is_refused(self):
        from pyicloud_ipd.base import PyiCloudService
        self.install(302, location="https://idmsa.apple.com/appleauth/auth/signin")
        with self.assertRaises(probe.GuardViolation):
            PyiCloudService("com", self.user, lambda: None, cookie_directory=self.tmp.name)
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.blocked["redirect"], 1)


if __name__ == "__main__":
    unittest.main()
