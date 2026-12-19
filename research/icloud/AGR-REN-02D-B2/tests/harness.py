"""Offline harness for the AGR-REN-02D-B2 shell scripts (synthetic data only).

Builds a throwaway Agrandiz-shaped Git checkout in a private temp directory, copies the
research package into it (from the working tree, or from a Git revision for reproducing
the reviewed HEAD), substitutes test-only constants (stub binary SHA-256, short timeouts),
and runs install-venv.sh / runbook.sh with stub icloudpd, a fake Path B interpreter and a
stub xclip on PATH. No network, no Apple hosts, no credentials, no real library data.
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional

PKG_REL = "research/icloud/AGR-REN-02D-B2"
PKG_DIR = Path(__file__).resolve().parents[1]
FIXTURES = Path(__file__).resolve().parent / "fixtures"
PKG_FILES = ["agr_common.sh", "agr_ren_02d_b2_probe.py", "install-venv.sh", "runbook.sh",
             "requirements-icloudpd-1.36.2-cp312.lock.txt"]
SYNTH_USER = "synthetic.user.4711@example.invalid"
SENSITIVE_MARKERS = ("SENSITIVE-MARKER-PATH-A", "SENSITIVE-MARKER-PATH-B", SYNTH_USER, "synthetic-asset-",
                     "synthetic-master-", "synthetic-checksum-", "synthetic-fp-", "SYNTH_0")
_SCRUB_ENV = ("HTTPS_PROXY", "HTTP_PROXY", "https_proxy", "http_proxy", "ALL_PROXY", "all_proxy",
              "AGRANDIZ_HOME", "AGR_PY", "ADP_FLAG", "ICLOUDPD_BIN", "COOKIE_DIR", "PYTHONPATH")


def _git_root() -> Path:
    out = subprocess.run(["git", "-C", str(PKG_DIR), "rev-parse", "--show-toplevel"],
                         capture_output=True, text=True, check=True)
    return Path(out.stdout.strip())


def read_source(name: str, rev: Optional[str]) -> Optional[bytes]:
    if rev is None:
        p = PKG_DIR / name
        return p.read_bytes() if p.exists() else None
    res = subprocess.run(["git", "-C", str(_git_root()), "show", f"{rev}:{PKG_REL}/{name}"],
                         capture_output=True)
    return res.stdout if res.returncode == 0 else None


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@dataclass
class Result:
    rc: int
    stdout: str
    stderr: str
    clipboard: str
    stub_calls: List[str]
    py_calls: List[str]

    @property
    def path_a_ran(self) -> bool:
        return bool(self.stub_calls)

    @property
    def path_b_ran(self) -> bool:
        return any("--self-check" not in c and "--render-receipt" not in c for c in self.py_calls)

    def receipt_keys(self) -> List[str]:
        return [re.split(r"[= ]", line, maxsplit=1)[0] for line in self.stdout.splitlines() if line]


class Sandbox:
    """A throwaway checkout with stubs. Use as a context manager."""

    def __init__(self, rev: Optional[str] = None, timeouts: int = 2) -> None:
        self.rev = rev
        self.timeouts = timeouts

    def __enter__(self) -> "Sandbox":
        self.tmp = Path(tempfile.mkdtemp(prefix="agr-b2-test-")).resolve()
        self.repo = self.tmp / "agrandiz"
        self.pkg = self.repo / PKG_REL
        self.pkg.mkdir(parents=True)
        (self.repo / "scripts").mkdir()
        (self.repo / "AGENTS.md").write_text("synthetic test checkout\n")
        (self.repo / "scripts" / "scan_to_sqlite.py").write_text("# synthetic\n")
        (self.repo / ".gitignore").write_text(".agrandiz/\n")
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)

        self.bin_dir = self.tmp / "bin"
        self.bin_dir.mkdir(mode=0o700)
        self.icloudpd = self.bin_dir / "icloudpd-1.36.2-linux-amd64"
        shutil.copy(FIXTURES / "stub_icloudpd.sh", self.icloudpd)
        self.icloudpd.chmod(0o700)
        shutil.copy(FIXTURES / "stub_xclip.sh", self.bin_dir / "xclip")
        (self.bin_dir / "xclip").chmod(0o700)

        self.runtime = self.tmp / "runtime"
        self.runtime.mkdir(mode=0o700)
        self.agr_py = self.runtime / "python"
        shutil.copy(FIXTURES / "fake_python.sh", self.agr_py)
        self.agr_py.chmod(0o700)

        self.cookie_dir = self.tmp / "session"
        self.cookie_dir.mkdir(mode=0o700)
        session_file = self.cookie_dir / "synthetic.session"
        session_file.write_text("{}")  # synthetic placeholder; not a credential
        session_file.chmod(0o600)

        bin_sha = sha256(self.icloudpd)
        for name in PKG_FILES:
            data = read_source(name, self.rev)
            if data is None:
                continue
            text = data.decode()
            if name == "runbook.sh":
                text = re.sub(r'EXPECTED_BIN_SHA256="[0-9a-f]{64}"', f'EXPECTED_BIN_SHA256="{bin_sha}"', text)
                text = re.sub(r"(PATH_[AB]_TIMEOUT_S)=\d+", rf"\1={self.timeouts}", text)
                text = re.sub(r"KILL_AFTER_S=\d+", "KILL_AFTER_S=1", text)
            (self.pkg / name).write_text(text)
            (self.pkg / name).chmod(0o755 if name.endswith(".sh") else 0o644)
        self.clip = self.tmp / "clipboard.txt"
        self.stub_log = self.tmp / "stub-calls.log"
        self.py_log = self.tmp / "py-calls.log"
        return self

    def __exit__(self, *exc) -> None:
        subprocess.run(["chmod", "-R", "u+rwX", str(self.tmp)], capture_output=True)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def env(self, **extra: str) -> Dict[str, str]:
        env = {k: v for k, v in os.environ.items() if k not in _SCRUB_ENV}
        env.update({
            "PATH": f"{self.bin_dir}:{env.get('PATH', '/usr/bin:/bin')}",
            "ICLOUDPD_BIN": str(self.icloudpd),
            "COOKIE_DIR": str(self.cookie_dir),
            "AGR_PY": str(self.agr_py),
            "FAKE_LIB": str(FIXTURES / "fake_lib"),
            "FAKE_REAL_PY": sys.executable,
            "FAKE_PY_LOG": str(self.py_log),
            "STUB_LOG": str(self.stub_log),
            "STUB_CLIP_FILE": str(self.clip),
        })
        env.update(extra)
        return env

    def _run(self, script: str, env: Dict[str, str], stdin: str, timeout: int) -> Result:
        for f in (self.clip, self.stub_log, self.py_log):
            if f.exists():
                f.unlink()
        proc = subprocess.run(["bash", str(self.pkg / script)], input=stdin, capture_output=True, text=True,
                              env=env, cwd=str(self.tmp), timeout=timeout)
        read = lambda p: p.read_text() if p.exists() else ""  # noqa: E731
        return Result(proc.returncode, proc.stdout, proc.stderr, read(self.clip),
                      read(self.stub_log).splitlines(), read(self.py_log).splitlines())

    def runbook(self, stdin: str = SYNTH_USER + "\n", timeout: int = 120, **extra: str) -> Result:
        return self._run("runbook.sh", self.env(**extra), stdin, timeout)

    def installer(self, timeout: int = 120, **extra: str) -> Result:
        return self._run("install-venv.sh", self.env(**extra), "", timeout)

    def make_py312_shim(self, venv_python_exit: int) -> None:
        """A python3.12 stand-in whose venv interpreter exits with the given status (offline)."""
        shim = self.bin_dir / "python3.12"
        shim.write_text(f"""#!/usr/bin/env bash
if [ "$1" = "-m" ] && [ "$2" = "venv" ]; then
  mkdir -p "$3/bin" && printf '#!/usr/bin/env bash\\nexit {venv_python_exit}\\n' >"$3/bin/python" && chmod 700 "$3/bin/python"
  exit 0
fi
case "$*" in *sys.version*) echo 3.12.99 ;; esac
exit 0
""")
        shim.chmod(0o700)

    def hide_python312(self) -> None:
        shim = self.bin_dir / "python3.12"
        shim.write_text("#!/usr/bin/env bash\nexit 127\n")
        shim.chmod(0o700)
