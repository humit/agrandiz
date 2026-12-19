"""Offline regression tests for install-venv.sh and runbook.sh (AGR-REN-02D-B2-P0-R2-F1).

Synthetic data only: stub icloudpd, synthetic library double, stub xclip, temp Git checkout.
Run:  python3 -m unittest discover -s research/icloud/AGR-REN-02D-B2/tests -v
"""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from harness import SENSITIVE_MARKERS, Sandbox  # noqa: E402

REQUIRED_RECEIPT_KEYS = [
    "RUN_ID", "AGRANDIZ_HOME", "ADP_FLAG", "BIN_SHA256", "SESSION_SECURITY_PRE", "PATH_B_LIBRARY_PRE", "RUN_DIR",
    "PATH_A_EXIT", "PATH_A_XMP_FILES", "PATH_A_ELEMENT", "PATH_A_RATING_5", "PATH_A_CREATE_DATE_OFFSET_0000",
    "PATH_A_AUTH_CHALLENGE_MARKERS", "GATE_BEFORE_PATH_B", "PATH_B_EXIT", "PATH_B_LIBRARY", "PATH_B_TIMING",
    "PATH_B_GUARD_BLOCKED", "PATH_B_IDENTITY", "PATH_B_DATES", "PATH_B_TYPES", "PATH_B_MOVIE_DURATION",
    "PATH_B_CHECKSUM", "PATH_B_VERSIONS", "PATH_B_KEYS_NEVER_VALID", "PATH_B_KEYS_PRESENT_BUT_NOT_ALWAYS_VALID",
    "PATH_B_XMP_JOIN", "PATH_B_REPORT_SHA256", "POST_NON_XMP_ENTRIES", "FINAL_STATUS",
]


class Base(unittest.TestCase):
    def assert_final(self, res, rc: int) -> None:
        self.assertEqual(res.rc, rc, res.stdout + res.stderr)
        finals = [l for l in res.stdout.splitlines() if l.startswith("FINAL_STATUS=")]
        self.assertEqual(len(finals), 1, res.stdout)
        self.assertEqual(finals[0], f"FINAL_STATUS={'PASS' if rc == 0 else 'FAIL'} EXIT={rc}")
        self.assertEqual(res.clipboard, res.stdout, "terminal and clipboard receipts must be identical")
        self.assert_no_sensitive(res)

    def assert_no_sensitive(self, res) -> None:
        for marker in SENSITIVE_MARKERS:
            for channel in (res.stdout, res.stderr, res.clipboard):
                self.assertNotIn(marker, channel)


class InstallerTests(Base):
    def run_installer(self, sb, **env):
        res = sb.installer(**env)
        self.assertEqual(res.clipboard, res.stdout)
        return res

    def test_existing_target_returns_nonzero(self):
        with Sandbox() as sb:
            (sb.repo / ".agrandiz/runtime/icloudpd-lib/1.36.2").mkdir(parents=True, mode=0o700)
            for p in (".agrandiz", ".agrandiz/runtime", ".agrandiz/runtime/icloudpd-lib"):
                os.chmod(sb.repo / p, 0o700)
            res = self.run_installer(sb)
            self.assertEqual(res.rc, 11)
            self.assertIn("INSTALL_STATUS=FAIL EXIT=11", res.stdout)

    def test_lock_mismatch_returns_nonzero(self):
        with Sandbox() as sb:
            with open(sb.pkg / "requirements-icloudpd-1.36.2-cp312.lock.txt", "a") as fh:
                fh.write("# tampered\n")
            self.assertEqual(self.run_installer(sb).rc, 10)

    def test_unusable_python312_returns_nonzero(self):
        with Sandbox() as sb:
            sb.hide_python312()  # a python3.12 on PATH that cannot import venv/ensurepip
            res = self.run_installer(sb)
            self.assertEqual(res.rc, 13)
            self.assertIn("INSTALL_STATUS=FAIL EXIT=13", res.stdout)

    def test_download_failure_propagates(self):
        with Sandbox() as sb:
            sb.make_py312_shim(venv_python_exit=3)
            res = self.run_installer(sb)
            self.assertEqual(res.rc, 15)
            self.assertIn("DOWNLOAD_HASHED=FAIL", res.stdout)
            self.assertIn("INSTALL_STATUS=FAIL EXIT=15", res.stdout)

    def test_symlinked_runtime_dir_rejected(self):
        with Sandbox() as sb:
            elsewhere = sb.tmp / "elsewhere"
            elsewhere.mkdir(mode=0o700)
            (sb.repo / ".agrandiz").symlink_to(elsewhere)
            # stopped by the gitignore check (23) or the private-dir check (25); nothing written
            self.assertIn(self.run_installer(sb).rc, (23, 25))
            self.assertEqual(list(elsewhere.iterdir()), [])

    def test_insecure_runtime_dir_rejected(self):
        with Sandbox() as sb:
            (sb.repo / ".agrandiz").mkdir()
            os.chmod(sb.repo / ".agrandiz", 0o755)
            self.assertEqual(self.run_installer(sb).rc, 25)


class RunbookTests(Base):
    def test_happy_path_and_combined_receipt(self):
        with Sandbox() as sb:
            res = sb.runbook()
            self.assert_final(res, 0)
            keys = set(res.receipt_keys())
            for k in REQUIRED_RECEIPT_KEYS:
                self.assertIn(k, keys)
            self.assertTrue(res.path_a_ran and res.path_b_ran)
            self.assertIn("PATH_B_MOVIE_DURATION states={\"empty\":0,\"missing\":0,\"null\":1,\"valid\":1}", res.stdout)

    def test_aggregate_only_with_sensitive_markers(self):
        with Sandbox() as sb:
            res = sb.runbook(STUB_MODE="sensitive", FAKE_MODE="sensitive")
            self.assert_final(res, 0)
            logs = list((sb.repo / ".agrandiz/research/AGR-REN-02D-B2").glob("*/private-logs/*.log"))
            text = "".join(p.read_text() for p in logs)
            self.assertIn("SENSITIVE-MARKER-PATH-A", text)  # raw output kept private, not in the receipt
            self.assertIn("SENSITIVE-MARKER-PATH-B", text)

    def test_path_b_failure_propagates(self):
        with Sandbox() as sb:
            res = sb.runbook(FAKE_MODE="fail")
            self.assert_final(res, 1)
            self.assertIn("STOP=PATH_B_FAILED", res.stdout)

    def test_path_b_auth_failure_propagates(self):
        with Sandbox() as sb:
            self.assert_final(sb.runbook(FAKE_MODE="auth"), 3)

    def test_path_b_mfa_stops(self):
        with Sandbox() as sb:
            self.assert_final(sb.runbook(FAKE_MODE="mfa"), 4)

    def test_path_b_guard_direct_request(self):
        with Sandbox() as sb:
            self.assert_final(sb.runbook(FAKE_MODE="direct"), 5)

    def test_path_b_guard_download(self):
        with Sandbox() as sb:
            self.assert_final(sb.runbook(FAKE_MODE="download"), 5)

    def test_path_b_guard_bad_service_root(self):
        with Sandbox() as sb:
            self.assert_final(sb.runbook(FAKE_MODE="badroot"), 5)

    def test_path_b_asset_bound(self):
        with Sandbox() as sb:
            res = sb.runbook(FAKE_MODE="toomany")
            self.assert_final(res, 0)
            self.assertIn("LIMIT=20 ASSETS=20", res.stdout)

    def test_path_b_timeout(self):
        with Sandbox() as sb:
            res = sb.runbook(FAKE_MODE="sleep")
            self.assert_final(res, 124)
            self.assertIn("STOP=PATH_B_TIMEOUT", res.stdout)

    def test_missing_interpreter_fails_before_network(self):
        with Sandbox() as sb:
            res = sb.runbook(AGR_PY=str(sb.tmp / "no-such-python"))
            self.assert_final(res, 33)
            self.assertFalse(res.path_a_ran)

    def test_wrong_library_commit_fails_before_network(self):
        with Sandbox() as sb:
            res = sb.runbook(FAKE_COMMIT="0000000")
            self.assert_final(res, 34)
            self.assertFalse(res.path_a_ran)

    def test_wrong_library_version_fails_before_network(self):
        with Sandbox() as sb:
            res = sb.runbook(FAKE_VERSION="1.36.1")
            self.assert_final(res, 34)
            self.assertFalse(res.path_a_ran)

    def test_invalid_adp_flag(self):
        for value in ("--adp-web-access --dry-run", "--auth-only", "x"):
            with Sandbox() as sb:
                res = sb.runbook(ADP_FLAG=value)
                self.assert_final(res, 30)
                self.assertFalse(res.path_a_ran)

    def test_valid_adp_flag_passed_as_one_argument(self):
        with Sandbox() as sb:
            res = sb.runbook(ADP_FLAG="--adp-web-access")
            self.assert_final(res, 0)
            self.assertTrue(res.stub_calls[0].endswith("--adp-web-access"))
            self.assertTrue(any(c.endswith("--adp-web-access") for c in res.py_calls))

    def test_path_a_failure_blocks_path_b(self):
        with Sandbox() as sb:
            res = sb.runbook(STUB_MODE="fail")
            self.assert_final(res, 1)
            self.assertFalse(res.path_b_ran)

    def test_path_a_unexpected_payload_blocks_path_b(self):
        with Sandbox() as sb:
            res = sb.runbook(STUB_MODE="payload")
            self.assert_final(res, 40)
            self.assertFalse(res.path_b_ran)

    def test_path_a_excess_files_blocks_path_b(self):
        with Sandbox() as sb:
            res = sb.runbook(STUB_MODE="many")
            self.assert_final(res, 41)
            self.assertFalse(res.path_b_ran)

    def test_path_a_oversized_output_blocks_path_b(self):
        with Sandbox() as sb:
            res = sb.runbook(STUB_MODE="big")
            self.assert_final(res, 42)
            self.assertFalse(res.path_b_ran)

    def test_path_a_auth_challenge_blocks_path_b(self):
        with Sandbox() as sb:
            res = sb.runbook(STUB_MODE="auth")
            self.assert_final(res, 43)
            self.assertFalse(res.path_b_ran)

    def test_path_a_timeout_blocks_path_b(self):
        with Sandbox() as sb:
            res = sb.runbook(STUB_MODE="sleep")
            self.assert_final(res, 124)
            self.assertFalse(res.path_b_ran)

    def test_session_symlink_rejected(self):
        with Sandbox() as sb:
            (sb.cookie_dir / "link").symlink_to(sb.tmp / "elsewhere")
            res = sb.runbook()
            self.assert_final(res, 32)
            self.assertFalse(res.path_a_ran)

    def test_session_dir_itself_symlink_rejected(self):
        with Sandbox() as sb:
            link = sb.tmp / "session-link"
            link.symlink_to(sb.cookie_dir)
            res = sb.runbook(COOKIE_DIR=str(link))
            self.assert_final(res, 32)
            self.assertFalse(res.path_a_ran)

    def test_session_insecure_permissions_rejected(self):
        with Sandbox() as sb:
            os.chmod(sb.cookie_dir / "synthetic.session", 0o644)
            self.assert_final(sb.runbook(), 32)

    @unittest.skipUnless(os.getuid() == 0, "changing ownership needs root")
    def test_session_foreign_owner_rejected(self):
        with Sandbox() as sb:
            os.chown(sb.cookie_dir / "synthetic.session", 65534, 65534)
            self.assert_final(sb.runbook(), 32)

    def test_runtime_symlink_rejected(self):
        with Sandbox() as sb:
            link = sb.tmp / "runtime-link"
            link.symlink_to(sb.runtime)
            res = sb.runbook(AGR_PY=str(link / "python"))
            self.assert_final(res, 33)
            self.assertFalse(res.path_a_ran)

    def test_runtime_insecure_permissions_rejected(self):
        with Sandbox() as sb:
            os.chmod(sb.runtime, 0o777)
            res = sb.runbook()
            self.assert_final(res, 33)
            self.assertFalse(res.path_a_ran)

    def test_output_dir_symlink_rejected(self):
        with Sandbox() as sb:
            elsewhere = sb.tmp / "elsewhere"
            elsewhere.mkdir(mode=0o700)
            (sb.repo / ".agrandiz").symlink_to(elsewhere)
            res = sb.runbook()
            self.assertIn(res.rc, (23, 25))
            self.assert_final(res, res.rc)
            self.assertFalse(res.path_a_ran)
            self.assertEqual(list(elsewhere.iterdir()), [])

    def test_output_dir_insecure_permissions_rejected(self):
        with Sandbox() as sb:
            (sb.repo / ".agrandiz").mkdir()
            os.chmod(sb.repo / ".agrandiz", 0o755)
            self.assert_final(sb.runbook(), 25)

    def test_binary_hash_mismatch(self):
        with Sandbox() as sb:
            with open(sb.icloudpd, "a") as fh:
                fh.write("# tampered\n")
            res = sb.runbook()
            self.assert_final(res, 10)
            self.assertFalse(res.path_a_ran)

    def test_empty_username(self):
        with Sandbox() as sb:
            res = sb.runbook(stdin="\n")
            self.assert_final(res, 35)
            self.assertFalse(res.path_a_ran)


if __name__ == "__main__":
    unittest.main()
