"""Infinitary adapter: its task board as fleet items.

Infinitary ships ``infinitary-axi`` for a person's own programs on the
computer where it runs. This adapter reads its task board with
``infinitary-axi api inf:tasks:board --json``, which answers only while
Infinitary is open and its switch (Settings, Integrations, Infinitary
command) is on, and gives each work task and question its place in the feed,
following the groups of Infinitary's own Now panel:
  - only work tasks and questions count; decisions and operations do not;
  - queued or backlog (not started yet), dropped, or closed without
    finishing (cancelled, failed, discarded, superseded): no note, not counted;
  - waiting on the captain (a card, a required action, an answer to read):
    needs_captain; stuck at its provider or on a computer out of reach:
    problem; waiting for checks: validating (step ci); paused, blocked by
    another task, waiting for access or resting on someone outside: paused;
    any other started task: running;
  - finished (landed, merged, released, finished, answered, settled): done.
Every task works in a worktree under Infinitary's data folder, so a loose
session there is a task's work (``covers``).
"""

from __future__ import annotations

import os
import re
from typing import Callable

from fleetnotes.fleet import (
    CLOSED, NOT_STARTED, OTHER_KIND, UNKNOWN_STATE, Item, SnapshotError, SourceRead, seconds,
)
from fleetnotes.harness.command import find, run_json
from fleetnotes.notes import KEY_RE, fold

HARNESS = "infinitary"
COMMAND = "infinitary-axi"
# Where Infinitary's settings show the command when the short name is not
# linked into /usr/local/bin (it needs that folder to be free and writable).
APP_FOLDERS = tuple(os.path.join(folder, "Infinitary.app", "Contents", "Resources", "axi-bin")
                    for folder in ("/Applications", "~/Applications"))
BOARD_CHANNEL = "inf:tasks:board"
TASK_KINDS = {"work": "ship", "question": "scout"}  # Infinitary task kind -> feed kind
FINISHED = frozenset({"landed", "merged", "released", "finished", "answered", "settled"})
# Task worktrees: <data folder>/worktrees, the data folder being Infinitary's
# application support folder, or its work/ folder on a computer that only runs work.
WORKTREES = ("~/Library/Application Support/infinitary/worktrees",
             "~/Library/Application Support/infinitary/work/worktrees")

# The command prints a refusal on stdout as `error: ...` and `code: ...` lines.
_CODE_RE = re.compile(r'(?m)^\s*"?code"?\s*:\s*"?([A-Z_]+)')
_SWITCH_OFF = "is off in Settings"


def _text(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _dict(value: object) -> dict:
    return value if isinstance(value, dict) else {}


def board_group(task: dict) -> str | None:
    """The Now panel group Infinitary gives ``task``: waiting, queued, backlog,
    working, landed, or None (dropped, or a closed task that is not work)."""
    status = task.get("status")
    if _text(task.get("answerNoteId")) or _text(task.get("minimizedCardId")):
        return "waiting"
    if task.get("requiredAction") and status in ("open", "active"):
        return "waiting"
    phase = _dict(task.get("startAttempt")).get("phase")
    if ((phase in ("preparing", "checking") or (status == "active" and task.get("activity") == "starting"))
            and status not in ("done", "dropped") and not task.get("waitingCardId")):
        return "queued"
    if status == "done":
        return "landed" if task.get("kind") == "work" or task.get("requiredAction") else None
    if status == "active":
        if task.get("waitingCardId"):
            return "waiting"
        return "backlog" if task.get("backlogSince") is not None else "working"
    if status == "open":
        if task.get("waitingCardId"):
            return "waiting"
        if task.get("firstmate") == "handed":
            return "working"
        return "backlog" if task.get("startPolicy") == "on-request" else "queued"
    return None


def public_state(task: dict) -> tuple[str | None, str | None, str | None]:
    """(state, step, reason) in the feed's vocabulary.

    ``state`` is None when the task gets no note and is not counted; then
    ``reason`` says why (a Decision reason).
    """
    status = task.get("status")
    if status not in ("open", "active", "done", "dropped"):
        return None, None, UNKNOWN_STATE
    group = board_group(task)
    if group == "waiting":
        return "needs_captain", None, None
    if status == "dropped":
        return None, None, CLOSED
    if status == "done":
        return ("done", None, None) if task.get("closedReason") in FINISHED else (None, None, CLOSED)
    if group != "working":
        return None, None, NOT_STARTED
    posture = _dict(task.get("workPosture"))
    if posture.get("atProvider") == "stuck" or _dict(task.get("place")).get("reach") == "out-of-reach":
        return "problem", None, None
    if posture.get("reason") == "checks":
        return "validating", "ci", None
    resting = status == "active" and posture.get("state") == "idle" and (
        posture.get("maintainers") or "outside" in posture or posture.get("putOff") == "word")
    if (posture.get("state") == "paused" or resting
            or posture.get("reason") in ("captain", "access", "dependency")):
        return "paused", None, None
    return "running", None, None


def project_names(project: dict, task: dict | None = None) -> list[str]:
    """Names a rules file line may allow a project by, in the order they are
    tried: the task's repository, the project's repositories, its key, its name."""
    names = [_dict((task or {}).get("repo")).get("name"), _dict(project.get("repo")).get("name")]
    repos = project.get("repos")
    names += [_dict(r).get("name") for r in repos] if isinstance(repos, list) else []
    names += [project.get("key"), project.get("name")]
    seen: list[str] = []
    for name in names:
        if isinstance(name, str) and KEY_RE.fullmatch(name) and name not in seen:
            seen.append(name)
    return seen


def parse_board(board: object) -> SourceRead:
    """The fleet items of Infinitary's ``board`` (the inf:tasks:board answer's value)."""
    if not isinstance(board, dict) or not isinstance(board.get("tasks"), list):
        return SourceRead(HARNESS, error="Infinitary's board does not have the expected form", covers=WORKTREES)
    tasks = [t for t in board["tasks"] if isinstance(t, dict)]
    projects = board.get("projects")
    projects = {p["id"]: p for p in projects if isinstance(p, dict) and _text(p.get("id"))} \
        if isinstance(projects, list) else {}
    items = []
    for task in tasks:
        key = task.get("key") if isinstance(task.get("key"), str) else ""
        kind = TASK_KINDS.get(task.get("kind"))
        if kind is None:
            items.append(Item(HARNESS, key, "", None, OTHER_KIND))
            continue
        state, step, reason = public_state(task)
        changed = seconds(task.get("closedAt") if state == "done" else task.get("updatedAt"))
        names = project_names(projects.get(task.get("projectId"), {}), task)
        items.append(Item(HARNESS, key, kind, state, reason or "", step, tuple(names),
                          title=task.get("title") if isinstance(task.get("title"), str) else None,
                          started=seconds(task.get("startedAt")), changed=changed))
    places = {_text(_dict(t.get("place")).get("name")) for t in tasks}
    return SourceRead(
        HARNESS, generated=seconds(board.get("at")), items=items,
        ids=frozenset(t[k] for t in tasks for k in ("id", "key") if isinstance(t.get(k), str) and len(t[k]) >= 4),
        projects=tuple((*project_names(p), *([p["name"]] if _text(p.get("name")) else []))
                       for p in projects.values()),
        private=frozenset(f for place in places if place and len(f := fold(place)) >= 3),
        covers=WORKTREES)


def refusal(exit_code: int, stdout: str) -> str:
    """Fixed words for a failed run, from its ``code`` line and exit code only."""
    match = _CODE_RE.search(stdout)
    code = match.group(1) if match else ""
    if _SWITCH_OFF in stdout:
        return "infinitary-axi is switched off (Infinitary: Settings, Integrations, Infinitary command)"
    if code == "NO_CHANNEL":
        return "Infinitary is not open or does not answer"
    if code == "BUSY":
        return "Infinitary is still busy with an earlier command"
    if code == "VALIDATION_ERROR":
        return "Infinitary does not understand the command (another version of Infinitary?)"
    if code == "REFUSED":
        return "Infinitary refused the command (was it started from an Infinitary task?)"
    return f"infinitary-axi exited with code {exit_code}"


def find_command(configured: str = "") -> str | None:
    """The ``infinitary-axi`` to run: ``configured`` when set, else the one on
    PATH, else the one inside Infinitary.app; None when there is none."""
    return find(configured, COMMAND, APP_FOLDERS)


def read_board(command: str, timeout: float = 45.0, should_stop: Callable[[], bool] | None = None) -> dict:
    """Infinitary's task board: live tasks and those closed in the last 7 days.

    The answer's ``value`` (contract ``inf:tasks:board``): ``at`` (epoch ms of
    the read), ``projects`` and ``tasks``. Raises SnapshotError.
    """
    data = run_json([command, "api", BOARD_CHANNEL, "--json"], what="Infinitary", timeout=timeout,
                    should_stop=should_stop, cwd=os.path.expanduser("~"), failed_exit=refusal)
    value = data.get("value") if isinstance(data, dict) and data.get("channel") == BOARD_CHANNEL else None
    if not (isinstance(value, dict) and isinstance(value.get("tasks"), list)
            and isinstance(value.get("projects"), list)):
        raise SnapshotError("Infinitary's board does not have the expected form")
    return value


def read(fleet: object, timeout: float = 45.0, should_stop: Callable[[], bool] | None = None,
         board: Callable[..., dict] = read_board) -> SourceRead:
    """Read Infinitary's board through its command (fleet.infinitary_command)."""
    command = find_command(getattr(fleet, "infinitary_command", ""))
    if command is None:
        return SourceRead(HARNESS, error="the infinitary-axi command was not found (fleet.infinitary_command)",
                          covers=WORKTREES)
    try:
        return parse_board(board(command, timeout, should_stop))
    except SnapshotError as e:
        return SourceRead(HARNESS, error=str(e), covers=WORKTREES)


def installed(fleet: object) -> bool:
    return find_command(getattr(fleet, "infinitary_command", "")) is not None
