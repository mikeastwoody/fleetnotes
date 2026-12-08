"""Claude Code adapter: the sessions ``claude agents --json`` lists.

Runs ``claude agents --json`` on the default profile (every CLAUDE*
variable removed, CLAUDE_CONFIG_DIR included, so a watcher started from
inside a Claude Code session still reads the person's own sessions), from
the home folder. Each session is loose: it shows only its project (the git
repository folder of its working folder, when the rules allow it) and its
state, with "Claude Code" as its words unless the rules give it a label.
Its prompt, name, transcript and folder are never read beyond deciding.

States: a background session's ``state`` (working, blocked, done, failed,
stopped), else ``status`` (busy, waiting, idle; present only while it runs).
"""

from __future__ import annotations

import os
import time
from typing import Callable

from fleetnotes.fleet import CLOSED, UNKNOWN_STATE, Item, SnapshotError, SourceRead, git_project, seconds
from fleetnotes.harness.command import find, run_json
from fleetnotes.notes import KEY_RE

HARNESS = "claude"
COMMAND = "claude"
FOLDERS = ("~/.local/bin", "~/.claude/local", "/opt/homebrew/bin", "/usr/local/bin")
TEXT = "Claude Code"
BACKGROUND_STATES = {"working": "running", "blocked": "needs_captain", "done": "done", "failed": "problem"}
STATUSES = {"busy": "running", "waiting": "needs_captain", "idle": "paused"}


def _state(session: dict) -> tuple[str | None, str]:
    if session.get("kind") == "background":
        state = session.get("state")
        if state in BACKGROUND_STATES:
            return BACKGROUND_STATES[state], ""
        if state == "stopped":
            return None, CLOSED
    status = session.get("status")
    if status is None:  # only a running session has one
        return None, CLOSED
    return (STATUSES[status], "") if status in STATUSES else (None, UNKNOWN_STATE)


def parse_agents(data: object, generated: float) -> SourceRead:
    """The fleet items of ``claude agents --json`` read at ``generated``."""
    if not isinstance(data, list):
        return SourceRead(HARNESS, error="claude agents did not return a list of sessions")
    items, ids, projects = [], set(), []
    for session in data:
        if not isinstance(session, dict):
            continue
        session_id = session.get("sessionId") if isinstance(session.get("sessionId"), str) else None
        background = session.get("id") if isinstance(session.get("id"), str) else None
        ids.update(i for i in (session_id, background) if i and len(i) >= 4)
        key = next((i for i in (session_id, background) if i and KEY_RE.fullmatch(i)), "")
        cwd = session.get("cwd") if isinstance(session.get("cwd"), str) else None
        project = git_project(cwd)
        if project:
            projects.append((project,))
        state, reason = _state(session)
        items.append(Item(HARNESS, key, "session", state, reason, projects=(project,) if project else (),
                          harness_text=TEXT, started=seconds(session.get("startedAt")),
                          session=f"claude:{session_id}" if session_id else None, cwd=cwd))
    return SourceRead(HARNESS, generated=generated, items=items, ids=frozenset(ids),
                      projects=tuple(dict.fromkeys(projects)))


def default_profile_env() -> dict:
    """This environment without Claude Code's own variables (CLAUDE_CONFIG_DIR,
    CLAUDECODE, CLAUDE_CODE_*, CLAUDE_PID...): a session or an agent harness sets
    them for its children, and they would point the command at its profile."""
    return {k: v for k, v in os.environ.items() if not k.startswith("CLAUDE")}


def read(fleet: object, timeout: float = 45.0, should_stop: Callable[[], bool] | None = None) -> SourceRead:
    """Read the sessions of the default profile (fleet.claude_command)."""
    command = find(getattr(fleet, "claude_command", ""), COMMAND, FOLDERS)
    if command is None:
        return SourceRead(HARNESS, error="the claude command was not found (fleet.claude_command)")
    try:
        data = run_json([command, "agents", "--json"], what="claude agents", timeout=timeout,
                        should_stop=should_stop, env=default_profile_env(), cwd=os.path.expanduser("~"))
    except SnapshotError as e:
        return SourceRead(HARNESS, error=str(e))
    return parse_agents(data, time.time())


def installed(fleet: object) -> bool:
    return find(getattr(fleet, "claude_command", ""), COMMAND, FOLDERS) is not None
