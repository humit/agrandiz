#!/usr/bin/env python3
"""Reproduce the P0-R2 review findings on the reviewed HEAD and compare with the working tree.

Offline and synthetic (same stubs as the regression tests). Prints one aggregate line per
scenario: exit status, whether Path A / Path B ran, and whether a synthetic sensitive marker
reached the terminal or clipboard receipt.

Usage: python3 tests/reproduce_reviewed_head.py [REVIEWED_REV]   (default cb4dda1)
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from harness import SENSITIVE_MARKERS, Sandbox  # noqa: E402

REV = sys.argv[1] if len(sys.argv) > 1 else "cb4dda1"

# (finding, scenario, script, env for reviewed HEAD, env for working tree, setup)
SCENARIOS = [
    ("H-01", "installer: target already exists", "installer", {}, {}, "target"),
    ("H-02", "Path B fails (rc=1)", "runbook", {"FAKE_PY_SHORTCIRCUIT": "1"}, {"FAKE_MODE": "fail"}, None),
    ("H-03", "Path A writes a non-XMP payload", "runbook", {"STUB_MODE": "payload", "FAKE_PY_SHORTCIRCUIT": "0"},
     {"STUB_MODE": "payload"}, None),
    ("H-03", "Path A writes 25 files (>20)", "runbook", {"STUB_MODE": "many", "FAKE_PY_SHORTCIRCUIT": "0"},
     {"STUB_MODE": "many"}, None),
    ("H-03", "Path A writes 2 MB (>1 MiB budget)", "runbook", {"STUB_MODE": "big", "FAKE_PY_SHORTCIRCUIT": "0"},
     {"STUB_MODE": "big"}, None),
    ("H-03", "Path A log shows a password prompt", "runbook", {"STUB_MODE": "auth", "FAKE_PY_SHORTCIRCUIT": "0"},
     {"STUB_MODE": "auth"}, None),
    ("H-05", "session dir contains a symlink", "runbook", {"FAKE_PY_SHORTCIRCUIT": "0"}, {}, "session-symlink"),
    ("H-05", ".agrandiz is world-writable", "runbook", {"FAKE_PY_SHORTCIRCUIT": "0"}, {}, "agrandiz-0777"),
    ("M-01", "raw Path B output has a sensitive marker", "runbook", {"FAKE_PY_SHORTCIRCUIT": "0"},
     {"FAKE_MODE": "sensitive"}, None),
    ("M-03", "library commit is wrong", "runbook", {"FAKE_PY_SHORTCIRCUIT": "0", "FAKE_COMMIT": "0000000"},
     {"FAKE_COMMIT": "0000000"}, None),
    ("M-04", "Path B interpreter missing", "runbook", {"AGR_PY": "MISSING"}, {"AGR_PY": "MISSING"}, None),
    ("M-05", "ADP_FLAG='--adp-web-access --dry-run'", "runbook",
     {"ADP_FLAG": "--adp-web-access --dry-run", "FAKE_PY_SHORTCIRCUIT": "0"},
     {"ADP_FLAG": "--adp-web-access --dry-run"}, None),
]


def setup(sb: Sandbox, kind) -> None:
    import os
    if kind == "target":
        base = sb.repo / ".agrandiz/runtime/icloudpd-lib/1.36.2"
        base.mkdir(parents=True)
        for p in (".agrandiz", ".agrandiz/runtime", ".agrandiz/runtime/icloudpd-lib"):
            os.chmod(sb.repo / p, 0o700)
    elif kind == "session-symlink":
        (sb.cookie_dir / "link").symlink_to(sb.tmp / "elsewhere")
    elif kind == "agrandiz-0777":
        (sb.repo / ".agrandiz").mkdir()
        os.chmod(sb.repo / ".agrandiz", 0o777)


def run(rev, script, env, kind) -> str:
    with Sandbox(rev=rev) as sb:
        setup(sb, kind)
        env = dict(env)
        if env.get("AGR_PY") == "MISSING":
            env["AGR_PY"] = str(sb.tmp / "no-such-python")
        res = sb.installer(**env) if script == "installer" else sb.runbook(**env)
        leaked = any(m in res.stdout + res.clipboard for m in SENSITIVE_MARKERS)
        if script == "installer":
            return f"exit={res.rc}"
        return (f"exit={res.rc} pathA={'ran' if res.path_a_ran else 'no'} "
                f"pathB={'ran' if res.path_b_ran else 'no'} leak={'YES' if leaked else 'no'}")


def h04_guard_comparison() -> None:
    """H-04: the reviewed guard (cb4dda1 probe lines 152-161) wrapped only session.get, after
    authentication, with an undelimited suffix match. Its predicate and wrapping are re-applied
    here verbatim to a synthetic session; the fixed guard is the committed install_network_guard."""
    import importlib.util
    from collections import Counter
    from urllib.parse import urlparse
    try:
        import requests
        from requests.adapters import HTTPAdapter
    except ImportError:
        print("H-04 | skipped (requests not installed)")
        return
    sent = []

    def fake_send(adapter, request, *a, **k):
        sent.append(request.url)
        r = requests.Response()
        r.status_code, r.url, r.request, r._content = 200, request.url, request, b"{}"
        return r

    cases = [("GET", "https://evilsetup.icloud.com/x"), ("POST", "https://evil.invalid/x"),
             ("GET", "https://cvws.icloud-content.com/B/synthetic-media")]
    # reviewed HEAD semantics
    suffixes = ("setup.icloud.com", "idmsa.apple.com")
    original = HTTPAdapter.send
    HTTPAdapter.send = fake_send
    try:
        s = requests.Session()
        original_get = s.get

        def guarded_get(url, *a, **k):
            if not (urlparse(url).hostname or "").lower().endswith(suffixes):
                raise RuntimeError("blocked")
            return original_get(url, *a, **k)
        s.get = guarded_get
        old = []
        for method, url in cases:
            try:
                s.request(method, url)
                old.append("sent")
            except RuntimeError:
                old.append("blocked")
    finally:
        HTTPAdapter.send = original
    # working tree guard
    spec = importlib.util.spec_from_file_location("probe", Path(__file__).resolve().parents[1] / "agr_ren_02d_b2_probe.py")
    probe = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(probe)
    import socket
    gai = socket.getaddrinfo
    try:
        probe.install_network_guard(probe.NetworkPolicy(), Counter(), HTTPAdapter, base_send=fake_send)
        new = []
        for method, url in cases:
            try:
                requests.Session().request(method, url)
                new.append("sent")
            except probe.GuardViolation:
                new.append("blocked")
    finally:
        HTTPAdapter.send = original
        socket.getaddrinfo = gai
    for (method, url), o, n in zip(cases, old, new):
        host = urlparse(url).hostname
        print(f"H-04 | session.request {method} to {host} | reviewed: {o} | fixed: {n}")


def main() -> int:
    print(f"REVIEWED_REV={REV} vs WORKING_TREE (synthetic, offline)")
    h04_guard_comparison()
    for finding, label, script, old_env, new_env, kind in SCENARIOS:
        old = run(REV, script, old_env, kind)
        new = run(None, script, new_env, kind)
        print(f"{finding} | {label} | reviewed: {old} | fixed: {new}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
