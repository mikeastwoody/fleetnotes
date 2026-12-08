"""Run a harness's read-only command as a child process and parse its JSON.

Shared by every adapter. The command runs in its own process group, killed
whole on timeout or stop, with stdin closed and stderr discarded: it may
quote prompts, titles or paths. Errors are fixed words, never the command's
output.
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import time
from typing import Callable

from fleetnotes.fleet import SnapshotError


class _ViewClock:
    """The time a command read keeps: real time.

    ``run_json`` and ``kill_group`` read the time and wait for the command
    only through ``_clock``, so the tests can put a test clock there and get
    the same result on a loaded machine as on an idle one.
    """

    @staticmethod
    def monotonic() -> float:
        return time.monotonic()

    @staticmethod
    def wait(proc: subprocess.Popen, seconds: float) -> bytes:
        """The command's stdout once it ends; raises TimeoutExpired if it still runs after ``seconds``."""
        return proc.communicate(timeout=seconds)[0]


_clock = _ViewClock()


def find(configured: str, name: str, folders: tuple[str, ...] = ()) -> str | None:
    """The command to run: ``configured`` when set, else ``name`` on PATH, else
    the first of ``folders`` that has it; None when there is none."""
    if configured:
        path = os.path.expanduser(configured)
        return path if os.path.isfile(path) and os.access(path, os.X_OK) else None
    found = shutil.which(name)
    if found:
        return found
    for folder in folders:
        path = os.path.join(os.path.expanduser(folder), name)
        if os.path.isfile(path) and os.access(path, os.X_OK):
            return path
    return None


def run_json(argv: list[str], *, what: str, timeout: float, should_stop: Callable[[], bool] | None = None,
             env: dict | None = None, cwd: str | None = None,
             failed_exit: Callable[[int, str], str] | None = None) -> object:
    """Run ``argv`` to completion and return its stdout parsed as JSON.

    ``what`` names the command in error messages ("claude agents");
    ``failed_exit(code, stdout)`` gives the fixed words for a non-zero exit.
    Raises SnapshotError.
    """
    try:
        proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, cwd=cwd, env=env, start_new_session=True)
    except OSError as e:
        raise SnapshotError(f"could not start {what} ({e.__class__.__name__})") from None
    deadline = _clock.monotonic() + timeout
    failure = None
    try:
        while True:
            try:
                out = _clock.wait(proc, 0.5)
                break
            except subprocess.TimeoutExpired:
                if should_stop is not None and should_stop():
                    failure = "read interrupted"
                elif _clock.monotonic() >= deadline:
                    failure = f"{what} took longer than {timeout:g} s"
                if failure:
                    break
    except BaseException:  # Ctrl-C in `fleetnotes fleet plan`: leave nothing running
        kill_group(proc)
        raise
    if failure:
        kill_group(proc)
        raise SnapshotError(failure)
    if proc.returncode != 0:
        text = out.decode("utf-8", errors="replace") if isinstance(out, bytes) else ""
        raise SnapshotError(failed_exit(proc.returncode, text) if failed_exit else
                            f"{what} exited with code {proc.returncode}")
    try:
        return json.loads(out)
    except ValueError:
        raise SnapshotError(f"{what} did not return JSON") from None


def kill_group(proc: subprocess.Popen) -> None:
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(proc.pid, sig)
        except ProcessLookupError:
            break
        try:
            _clock.wait(proc, 3)
            break
        except subprocess.TimeoutExpired:
            continue
