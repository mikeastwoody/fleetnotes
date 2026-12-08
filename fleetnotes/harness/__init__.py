"""One adapter per agent harness, behind one model (fleetnotes.fleet).

Each adapter (``infinitary``, ``firstmate``, ``claude``, ``herdr``) reads its
harness with that harness's own read-only command and returns a
``fleetnotes.fleet.SourceRead`` of ``Item``s; fleetnotes/fleet.py joins them
and applies the rules. ``read_sources`` reads the harnesses of
[fleet].sources at once, under one deadline: a harness that cannot be read
comes back with its error, in fixed words, and never stops the others.

    from fleetnotes.harness import read_sources
    reads = read_sources(cfg.fleet, timeout=45)
"""

from __future__ import annotations

import importlib
import threading
import time
from types import ModuleType
from typing import Callable

from fleetnotes.fleet import HARNESS_NAMES, HARNESSES, SourceRead


def adapter(harness: str) -> ModuleType:
    """The module of one harness (imported on first use)."""
    if harness not in HARNESSES:
        raise ValueError(harness)
    return importlib.import_module(f"fleetnotes.harness.{harness}")


def installed(fleet: object) -> list[str]:
    """The harnesses found on this computer, in fixed order (what "auto" reads)."""
    return [h for h in HARNESSES if adapter(h).installed(fleet)]


def selected(fleet: object) -> tuple[list[str], bool]:
    """(harnesses to read, whether they were found automatically)."""
    sources = list(getattr(fleet, "sources", None) or ["auto"])
    if sources == ["auto"]:
        return installed(fleet), True
    return [h for h in HARNESSES if h in sources], False


def selected_text(fleet: object) -> str:
    """"Infinitary + Firstmate (main home and its secondmates; remotes: Studio Mac)":
    harness names and the remote machines' public names, never a command's path
    or an ssh host."""
    def name(harness: str) -> str:
        if harness != "firstmate":
            return HARNESS_NAMES[harness]
        remotes = ", ".join(r.name for r in getattr(fleet, "remotes", ())) or "none"
        return f"Firstmate (main home and its secondmates; remotes: {remotes})"

    return " + ".join(name(h) for h in selected(fleet)[0]) or "none"


def read_sources(fleet: object, timeout: float = 45.0, should_stop: Callable[[], bool] | None = None,
                 readers: dict[str, Callable[..., SourceRead]] | None = None) -> list[SourceRead]:
    """Read every selected harness in parallel; one SourceRead each, in fixed order.

    ``readers`` replaces adapters' ``read(fleet, timeout, should_stop)``. A
    reader that raises, or is still reading when the deadline has passed,
    gives an unread harness instead.
    """
    if fleet is None:
        from fleetnotes.config import FleetConfig
        fleet = FleetConfig()
    names, _ = selected(fleet)
    results: dict[str, SourceRead] = {}
    abort = threading.Event()

    def stop() -> bool:
        return abort.is_set() or (should_stop is not None and should_stop())

    def one(harness: str) -> None:
        reader = (readers or {}).get(harness) or adapter(harness).read
        try:
            read = reader(fleet, timeout, stop)
        except Exception as e:  # a broken adapter drops out alone
            read = SourceRead(harness, error=f"unexpected failure while reading it ({e.__class__.__name__})")
        results[harness] = read if isinstance(read, SourceRead) and read.harness == harness else \
            SourceRead(harness, error="its read does not have the expected form")

    threads = [threading.Thread(target=one, args=(h,), name=f"fleet-{h}", daemon=True) for h in names]
    for thread in threads:
        thread.start()
    deadline = time.monotonic() + timeout + 5  # each adapter enforces timeout; this is the backstop
    try:
        for thread in threads:
            thread.join(max(0.0, deadline - time.monotonic()))
    finally:
        abort.set()  # a stuck reader sees it within 0.5 s and kills its command
    return [results.get(h) or SourceRead(h, error=f"it took longer than {timeout:g} s") for h in names]
