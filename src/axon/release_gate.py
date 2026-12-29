"""The release gate (Supervisor agent; docs/AXON_BASE_SCOPE.md section 10).

No code change goes LIVE until the engineering tests pass on exactly that code. The code is
identified by a fingerprint of every file under src/axon. The gate runs the whole test suite
(pytest) in a separate process and records the result against the fingerprint in the ledger.

- After the close, the Supervisor runs the gate if the code has changed since the last passing
  run (`python -m axon release-gate` runs it by hand).
- Compliance blocks every LIVE order while the code that is running has no passing run.
  PAPER is not affected: paper is where new code is tried.

The fingerprint is taken when the program starts, so it describes the code actually loaded, not
files edited since.
"""

from __future__ import annotations

import hashlib
import os
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Optional

REPO = Path(__file__).resolve().parents[2]
SOURCE = REPO / "src" / "axon"
GATE_TIMEOUT = 1800  # seconds; the suite takes about 5 minutes


def fingerprint(source: Path = SOURCE) -> str:
    h = hashlib.sha256()
    for p in sorted(source.rglob("*.py")):
        if "__pycache__" in p.parts:
            continue
        h.update(p.relative_to(source).as_posix().encode())
        h.update(p.read_bytes().replace(b"\r\n", b"\n"))
    return h.hexdigest()[:16]


LOADED = fingerprint()  # the code this process is running


APP_PREFIXES = ("AXON_", "ANGEL_ONE_", "TELEGRAM_")  # the app's own settings, never passed to the tests


def run_tests(repo: Path = REPO, timeout: int = GATE_TIMEOUT, args: Optional[list] = None) -> tuple:
    """Run the test suite in a separate process. Returns (passed, one-line summary)."""
    # The running app has loaded .env into its environment (__main__.load_env_file). The tests
    # must not see those settings: the paper overrides made 46-47 tests fail on 23-24 Dec 2026.
    env = {k: v for k, v in os.environ.items() if not k.startswith(APP_PREFIXES)}
    env.update(PYTHONPATH=os.pathsep.join([str(repo / "src"), str(repo)]), PYTHONIOENCODING="utf-8",
               AXON_ENV_FILE=str(repo / "no-such.env"))
    started = time.monotonic()
    try:
        r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *(args or [])],
                           cwd=repo, env=env, capture_output=True, text=True, timeout=timeout,
                           encoding="utf-8", errors="replace")
    except subprocess.TimeoutExpired:
        return False, f"tests did not finish within {timeout} s"
    lines = [ln for ln in (r.stdout or "").splitlines() if ln.strip()]
    last = lines[-1].strip("= ") if lines else (r.stderr or "no output").strip()[:200]
    failed = [ln for ln in lines if ln.startswith("FAILED")][:5]
    detail = last + (f" ({time.monotonic() - started:.0f} s)") + ("; " + "; ".join(failed) if failed else "")
    return r.returncode == 0, detail


def run_gate(ledger, now: datetime, fp: Optional[str] = None, runner=run_tests) -> dict:
    """Run the tests for code `fp` (default: the files on disk now) and record the result."""
    fp = fp or fingerprint()
    passed, detail = runner()
    ledger.record_gate(fp, now, passed, detail)
    return {"fingerprint": fp, "passed": passed, "detail": detail}


def status(ledger, fp: str = LOADED) -> str:
    """One line for the board and the Agents page."""
    runs = ledger.gate_runs(fp, limit=1)
    if not runs:
        return f"code {fp}: not tested yet (LIVE orders blocked until it passes)"
    r = runs[0]
    return (f"code {fp}: {'passed' if r['passed'] else 'FAILED'} {r['ts'][:16].replace('T', ' ')} - {r['detail'][:120]}"
            + ("" if r["passed"] else " (LIVE orders blocked)"))
