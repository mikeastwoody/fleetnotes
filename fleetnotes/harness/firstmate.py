"""Firstmate adapter: its read-only fleet view as fleet items.

Runs Firstmate's view (``bin/fm-fleet-snapshot.sh --json``, schema
fm-fleet-snapshot.v1) of the home in fleet.firstmate_home, of each local
secondmate home it registers and, over ssh, of each remote machine of
[[fleet.remotes]]:
  - only ship and scout tasks count (a secondmate row stands for a whole
    home, whose own tasks come from reading that home);
  - unknown or stale state (``freshness`` other than "fresh"): no note, not counted;
  - an open decision or a parked run waits on the captain, blocked or failed
    is a problem; a working crewmate whose state comes from a validation run
    step is validating;
  - done: shown for 10 minutes after its last status event, then dropped.
Work done in a task's worktree is that task's (``covers``). The main view
without a valid reading time is refused; a secondmate home or remote machine
that cannot be read drops out alone and is counted as unread. The fleet is
read only through the view's process (locally, or over ssh on a remote
machine); this module never opens a file of Firstmate's data/ or state/.
"""

from __future__ import annotations

import os
import re
import shlex
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Callable, Iterable

from fleetnotes.config import Remote
from fleetnotes.fleet import (
    OTHER_KIND, UNKNOWN_STATE, Item, SnapshotError, SourceRead, SourceStatus, valid_generated,
)
from fleetnotes.harness.command import run_json
from fleetnotes.notes import KEY_RE, fold, parse_iso

HARNESS = "firstmate"
SNAPSHOT_SCHEMA = "fm-fleet-snapshot.v1"
SNAPSHOT_VIEW = os.path.join("bin", "fm-fleet-snapshot.sh")
TASK_KINDS = ("ship", "scout")
MAX_SECONDMATES = 8
SSH_CONNECT_TIMEOUT = 5
# The view keeps cached copies of its remote secondmates' summaries under
# state/; pointing that cache at a path that can never be created keeps the
# reads of secondmate homes and remote machines free of writes.
NO_CACHE_DIR = "/var/empty/fleetnotes-no-cache/cache"
_MAX_AGE = 30 * 24 * 3600
_SPAWN_GEN_RE = re.compile(r"s(\d{9,11})\..+")
NOT_SET = "fleet.firstmate_home is not set"


@dataclass(frozen=True)
class Source:
    """One fleet view read for the feed, other than the main home's."""
    origin: str               # "secondmate" or "remote"
    snapshot: dict
    tag: str                  # private: the secondmate id or the ssh host
    place: str | None = None  # a remote machine's configured public name


@dataclass
class FleetRead:
    main: dict
    extra: list[Source] = field(default_factory=list)
    statuses: list[SourceStatus] = field(default_factory=list)

    def unread(self) -> Counter:
        return Counter(s.origin for s in self.statuses if s.error)


# ---------------------------------------------------------------------------
# Snapshot -> fleet items
# ---------------------------------------------------------------------------

def public_state(task: dict) -> tuple[str | None, str | None]:
    """(state, step) in the feed's vocabulary, or (None, None) when unknown.

    An open decision or a parked run waits on the captain, blocked or failed is
    a problem; a working crewmate whose state comes from a validation run step
    is validating.
    """
    current = task.get("current_state")
    if not isinstance(current, dict) or current.get("freshness") != "fresh":
        return None, None
    state = current.get("state")
    if state not in ("working", "parked", "done", "blocked", "paused", "failed"):
        return None, None
    hints = task.get("hints") if isinstance(task.get("hints"), dict) else {}
    if hints.get("pending_decision") is True or state == "parked":
        return "needs_captain", None
    if hints.get("blocked_event") is True or state in ("blocked", "failed"):
        return "problem", None
    if state in ("done", "paused"):
        return state, None
    if current.get("source") == "run-step":
        detail = current.get("detail")
        return "validating", ("ci" if isinstance(detail, str) and detail.startswith("ci running") else None)
    return "running", None


def _started(task: dict) -> float | None:
    """When this crewmate was spawned: spawn_gen is ``s<epoch>.<pid>.<random>``."""
    gen = task.get("spawn_gen")
    match = _SPAWN_GEN_RE.fullmatch(gen) if isinstance(gen, str) else None
    return float(match.group(1)) if match else None


def _changed(task: dict, generated: float) -> float | None:
    """When the task's last status event was written (generated - its age)."""
    paths = task.get("paths") if isinstance(task.get("paths"), dict) else {}
    log = paths.get("status_log") if isinstance(paths.get("status_log"), dict) else {}
    event = log.get("last_event") if isinstance(log.get("last_event"), dict) else {}
    age = event.get("age_seconds")
    if isinstance(age, bool) or not isinstance(age, (int, float)) or not 0 <= age < _MAX_AGE:
        return None
    return generated - age


def _project_key(task: dict) -> str:
    project = task.get("project")
    return os.path.basename(project.rstrip("/")) if isinstance(project, str) else ""


def _worktree(task: dict) -> str | None:
    paths = task.get("paths") if isinstance(task.get("paths"), dict) else {}
    worktree = paths.get("worktree") if isinstance(paths.get("worktree"), dict) else {}
    path = worktree.get("path")
    return path if isinstance(path, str) and os.path.isabs(path) else None


def _tasks(snapshot: dict) -> list[dict]:
    tasks = snapshot.get("tasks")
    return [t for t in tasks if isinstance(t, dict)] if isinstance(tasks, list) else []


def _backlog(snapshot: dict) -> list[dict]:
    backlog = snapshot.get("backlog") if isinstance(snapshot.get("backlog"), dict) else {}
    records = backlog.get("records")
    return [r for r in records if isinstance(r, dict)] if isinstance(records, list) else []


def _titles(snapshot: dict) -> dict[str, str]:
    """Task id -> backlog title (private: only public_title's output leaves)."""
    return {r["id"]: r["title"] for r in _backlog(snapshot)
            if isinstance(r.get("id"), str) and isinstance(r.get("title"), str)}


def _ids(snapshot: dict) -> set[str]:
    """Every task id the view names (tasks and backlog rows): none may be published."""
    return {r["id"] for r in (*_tasks(snapshot), *_backlog(snapshot))
            if isinstance(r.get("id"), str) and len(r["id"]) >= 4}


def _generated(snapshot: object, now: float) -> float | None:
    if not isinstance(snapshot, dict) or snapshot.get("schema") != SNAPSHOT_SCHEMA:
        return None
    return valid_generated(parse_iso(snapshot.get("generated")), now)


def _items(view: dict, origin: str, tag: str, place: str | None, shift: float, generated: float) -> list[Item]:
    """The view's tasks, their times moved by ``shift`` onto the main view's clock."""
    titles = _titles(view)
    items = []
    for task in _tasks(view):
        task_id = task.get("id") if isinstance(task.get("id"), str) else ""
        kind = task.get("kind")
        if kind not in TASK_KINDS:
            items.append(Item(HARNESS, task_id, "", None, OTHER_KIND, origin=origin, place=place, tag=tag))
            continue
        state, step = public_state(task)
        started, changed = _started(task), _changed(task, generated)
        key = _project_key(task)
        items.append(Item(HARNESS, task_id, kind, state, "" if state else UNKNOWN_STATE, step,
                          (key,) if key else (), title=titles.get(task_id), origin=origin, place=place,
                          tag=tag, started=started + shift if started is not None else None,
                          changed=changed + shift if changed is not None else None))
    return items


def parse_fleet(read: FleetRead, now: float | None = None) -> SourceRead:
    """The fleet items of every home and machine read. A view other than the
    main one without a valid reading time is left out and counted as unread."""
    now = time.time() if now is None else now
    generated = _generated(read.main, now)
    if generated is None:
        return SourceRead(HARNESS, error="the fleet view does not have the expected schema or reading time")
    views = [("main", "", None, read.main, generated)]
    statuses = [SourceStatus("main", "")]
    for source in read.extra:
        when = _generated(source.snapshot, now)
        if when is None or source.origin not in ("secondmate", "remote"):
            statuses.append(SourceStatus(source.origin, source.tag, source.place,
                                         "the view does not have the expected schema or reading time"))
            continue
        views.append((source.origin, source.tag, source.place, source.snapshot, when))
    statuses += [s for s in read.statuses if s.error]
    statuses += [SourceStatus(o, t, p) for o, t, p, _, _ in views[1:]]
    order = {(s.origin, s.tag): i for i, s in enumerate(read.statuses)}  # read order: the config's machines
    statuses[1:] = sorted(statuses[1:], key=lambda s: order.get((s.origin, s.tag), len(order)))

    items, ids, projects, private, covers = [], set(), [], set(), []
    for origin, tag, place, view, when in views:
        items += _items(view, origin, tag, place, generated - when, when)
        ids |= _ids(view)
        projects += [(key,) for task in _tasks(view) if (key := _project_key(task))]
        if origin == "remote" and tag:  # "alex@buildbox.example": alex@buildbox.example, alex, buildbox
            user, _, host = fold(tag).rpartition("@")
            private.update(p for p in (fold(tag), user, host.split(".")[0]) if len(p) >= 3)
        else:  # a worktree on another machine holds no session of this one
            covers += [w for task in _tasks(view) if task.get("kind") in TASK_KINDS and (w := _worktree(task))]
    return SourceRead(HARNESS, generated=generated, items=items, ids=frozenset(ids),
                      projects=tuple(dict.fromkeys(projects)), private=frozenset(private),
                      covers=tuple(dict.fromkeys(covers)), views=statuses)


# ---------------------------------------------------------------------------
# Reading the fleet (Firstmate's read-only view, as a child process)
# ---------------------------------------------------------------------------

def _run_view(argv: list[str], env: dict, cwd: str | None, timeout: float,
              should_stop: Callable[[], bool] | None, failed_exit: Callable[[int], str]) -> dict:
    """Run one fleet view to completion and return its JSON object. Raises SnapshotError."""
    data = run_json(argv, what="the fleet view", timeout=timeout, should_stop=should_stop,
                    env=env, cwd=cwd, failed_exit=lambda code, _: failed_exit(code))
    if not isinstance(data, dict) or data.get("schema") != SNAPSHOT_SCHEMA:
        raise SnapshotError("the fleet view does not have the expected schema")
    return data


def run_snapshot(firstmate_home: str, timeout: float = 45.0,
                 should_stop: Callable[[], bool] | None = None, fm_home: str | None = None) -> dict:
    """Run ``<firstmate_home>/bin/fm-fleet-snapshot.sh --json`` and return its object.

    ``fm_home`` (default: ``firstmate_home``) is the home it reads: a local
    secondmate home is read with the main home's view and that home as
    FM_HOME, and with the view's summary cache pointed nowhere so the read
    writes nothing in it. Every other FM_* variable is dropped (a shell
    override must not point the view elsewhere) and forge reads are off
    (FM_CREW_STATE_NO_FORGE=1). Raises SnapshotError.
    """
    home = os.path.expanduser(firstmate_home)
    view = os.path.join(home, SNAPSHOT_VIEW)
    if not os.access(view, os.X_OK):
        raise SnapshotError(f"{SNAPSHOT_VIEW} not found in fleet.firstmate_home")
    target = os.path.expanduser(fm_home) if fm_home else home
    env = {k: v for k, v in os.environ.items() if not k.startswith("FM_")}
    env.update(FM_HOME=target, FM_CREW_STATE_NO_FORGE="1")
    if target != home:
        env["FM_SNAPSHOT_CACHE_DIR"] = NO_CACHE_DIR
    return _run_view([view, "--json"], env, target, timeout, should_stop,
                     lambda code: f"the fleet view exited with code {code}")


def remote_command(home: str, timeout: float = 45.0) -> str:
    """The command run on a remote machine: its own view, with a clean environment.

    It runs under /bin/sh whatever the login shell is. ``env -i`` drops the
    login shell's FM_* overrides; PATH gains the usual Homebrew folders (for
    jq) for a non-login ssh shell, harmless where they do not exist; the
    summary cache points nowhere, so nothing is written in that machine's
    Firstmate home (the view's own scratch files under $TMPDIR are made and
    removed by it). ``perl -e alarm`` (perl ships with macOS and most Linux
    systems) ends the view on that machine once our read has given up, since
    closing ssh does not signal it.
    """
    view = shlex.quote(os.path.join(home, SNAPSHOT_VIEW))
    seconds = max(5, int(timeout) + 5)
    inner = ('exec env -i HOME="$HOME" PATH="/opt/homebrew/bin:/usr/local/bin:$PATH" '
             'TMPDIR="${TMPDIR:-/tmp}" LANG=en_US.UTF-8 '
             f"FM_HOME={shlex.quote(home)} FM_CREW_STATE_NO_FORGE=1 FM_SNAPSHOT_CACHE_DIR={NO_CACHE_DIR} "
             f"perl -e 'alarm shift; exec @ARGV' {seconds} {view} --json")
    return f"exec /bin/sh -c {shlex.quote(inner)}"


def run_remote_snapshot(remote: Remote, timeout: float = 45.0,
                        should_stop: Callable[[], bool] | None = None) -> dict:
    """Run a remote machine's view over ssh (BatchMode: never a prompt). Raises SnapshotError."""
    argv = ["ssh", "-T", "-o", "BatchMode=yes", "-o", f"ConnectTimeout={SSH_CONNECT_TIMEOUT}",
            "-o", "ServerAliveInterval=5", "-o", "ServerAliveCountMax=2",
            "--", remote.host, remote_command(remote.home, timeout)]
    env = {k: v for k, v in os.environ.items() if not k.startswith("FM_")}

    def failed(code: int) -> str:
        if code == 255:
            return "the remote machine does not answer over ssh"
        return f"the remote machine's fleet view exited with code {code}"
    return _run_view(argv, env, None, timeout, should_stop, failed)


def secondmate_homes(snapshot: dict) -> list[tuple[str, str]]:
    """(secondmate id, home) of every local secondmate home the main view registers.

    The view lists each registered secondmate as a ``kind: secondmate`` task
    whose ``paths.home.path`` is its home; a remote one (``remote`` or a
    ``host`` in secondmate_current) belongs to another machine and is skipped.
    """
    try:
        return _secondmate_homes(snapshot)
    except (TypeError, ValueError, OSError):  # a malformed view (a NUL in a path…) names no home
        return []


def _secondmate_homes(snapshot: dict) -> list[tuple[str, str]]:
    remote_ids = set()
    current = snapshot.get("secondmate_current") if isinstance(snapshot.get("secondmate_current"), dict) else {}
    records = current.get("records")
    for record in records if isinstance(records, list) else []:
        if isinstance(record, dict) and (record.get("remote") is True or record.get("host")):
            remote_ids.add(record.get("id"))
    main = os.path.realpath(snapshot["fm_home"]) if isinstance(snapshot.get("fm_home"), str) else None
    homes, seen = [], set()
    for task in _tasks(snapshot):
        task_id = task.get("id")
        if (task.get("kind") != "secondmate" or not isinstance(task_id, str)
                or not KEY_RE.fullmatch(task_id) or task_id in remote_ids):
            continue
        paths = task.get("paths") if isinstance(task.get("paths"), dict) else {}
        home = (paths.get("home") or {}).get("path") if isinstance(paths.get("home"), dict) else None
        if not isinstance(home, str) or not os.path.isabs(home) or not os.path.isdir(home):
            continue
        real = os.path.realpath(home)
        if real == main or real in seen:
            continue
        seen.add(real)
        homes.append((task_id, home))
    return homes[:MAX_SECONDMATES]


def read_fleet(firstmate_home: str, timeout: float = 45.0,
               should_stop: Callable[[], bool] | None = None,
               remotes: Iterable[Remote] = (),
               local: Callable[..., dict] = run_snapshot,
               remote: Callable[..., dict] = run_remote_snapshot) -> FleetRead:
    """Read the main home, then its local secondmate homes, and every remote machine.

    Everything shares one deadline (``timeout``): the remote machines start at
    once, the secondmate homes as soon as the main view names them. Only the
    main view is required (SnapshotError); another view that fails is left
    out and recorded in ``statuses``.
    """
    deadline = time.monotonic() + timeout
    aborted = threading.Event()

    def stop() -> bool:
        return aborted.is_set() or (should_stop is not None and should_stop())

    def left() -> float:
        return max(0.5, deadline - time.monotonic())

    remotes = list(remotes)
    with ThreadPoolExecutor(max_workers=MAX_SECONDMATES + max(1, len(remotes))) as pool:
        try:
            return _read_all(pool, firstmate_home, timeout, stop, left, remotes, local, remote)
        except BaseException:
            aborted.set()  # every other read sees it within 0.5 s and kills its view or ssh
            raise


def _read_all(pool: ThreadPoolExecutor, firstmate_home: str, timeout: float, stop: Callable[[], bool],
              left: Callable[[], float], remotes: list[Remote],
              local: Callable[..., dict], remote: Callable[..., dict]) -> FleetRead:
    """read_fleet's body: remote machines at once, the main home, then its secondmate homes."""
    remote_jobs = [(r, pool.submit(remote, r, timeout, stop)) for r in remotes]
    main = local(firstmate_home, timeout, stop)
    jobs = [("secondmate", sm_id, None, pool.submit(local, firstmate_home, left(), stop, fm_home=home))
            for sm_id, home in secondmate_homes(main)]
    jobs += [("remote", r.host, r.name, job) for r, job in remote_jobs]
    read = FleetRead(main)
    for origin, tag, place, job in jobs:
        try:
            snap = job.result()
        except SnapshotError as e:
            read.statuses.append(SourceStatus(origin, tag, place, str(e)))
            continue
        read.statuses.append(SourceStatus(origin, tag, place))
        read.extra.append(Source(origin, snap, tag, place))
    return read


def read(fleet: object, timeout: float = 45.0, should_stop: Callable[[], bool] | None = None,
         reader: Callable[..., FleetRead] = read_fleet) -> SourceRead:
    """Read the Firstmate home of fleet.firstmate_home, its secondmates and remote machines."""
    home = getattr(fleet, "firstmate_home", "")
    if not home:
        return SourceRead(HARNESS, error=NOT_SET)
    try:
        return parse_fleet(reader(home, timeout, should_stop, remotes=getattr(fleet, "remotes", ())))
    except SnapshotError as e:
        return SourceRead(HARNESS, error=str(e))


def installed(fleet: object) -> bool:
    """Firstmate is read only when fleet.firstmate_home names a home with its view."""
    home = getattr(fleet, "firstmate_home", "")
    return bool(home) and os.access(os.path.join(os.path.expanduser(home), SNAPSHOT_VIEW), os.X_OK)
