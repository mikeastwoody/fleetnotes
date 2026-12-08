"""Herdr adapter: the agents in Herdr's panes (``herdr api snapshot``).

Each agent pane is a loose session: it shows only its project (the git
repository folder of the pane's working folder, when the rules allow it) and
its state, with "<agent> in Herdr" as its words ("Codex in Herdr", from a
fixed list) unless the rules give it a label. Terminal titles, pane names
and folders are never read beyond deciding. Herdr gives no times: the
watcher stamps a state when it first sees it (StateClock).

States (``agent_status``): working, blocked, done, idle; unknown is not counted.
The same agent session seen by Claude Code is one note: Herdr's ``agent_session``
id is the session's id.
"""

from __future__ import annotations

import os
import re
import time
from typing import Callable

from fleetnotes.fleet import (
    AGENT_NAMES, HERDR_AGENT_TEXT, HERDR_SUFFIX, UNKNOWN_STATE, Item, SnapshotError, SourceRead, git_project,
)
from fleetnotes.harness.command import find, run_json
from fleetnotes.notes import KEY_RE

HARNESS = "herdr"
COMMAND = "herdr"
FOLDERS = ("/opt/homebrew/bin", "/usr/local/bin", "~/.local/bin", "~/.cargo/bin")
STATUSES = {"working": "running", "blocked": "needs_captain", "done": "done", "idle": "paused"}
_UNSAFE_RE = re.compile(r"[^A-Za-z0-9._-]+")


def _text(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def parse_snapshot(data: object, generated: float) -> SourceRead:
    """The fleet items of ``herdr api snapshot``'s answer read at ``generated``."""
    result = data.get("result") if isinstance(data, dict) else None
    snapshot = result.get("snapshot") if isinstance(result, dict) else None
    agents = snapshot.get("agents") if isinstance(snapshot, dict) else None
    if not isinstance(agents, list):
        return SourceRead(HARNESS, error="Herdr did not return its state"
                          if isinstance(data, dict) and "error" in data else
                          "Herdr's answer does not have the expected form")
    items, ids, projects = [], set(), []
    for agent in agents:
        if not isinstance(agent, dict):
            continue
        session = agent.get("agent_session") if isinstance(agent.get("agent_session"), dict) else {}
        session_id = _text(session.get("value")) if session.get("kind") == "id" else None
        pane = _text(agent.get("pane_id"))
        pane_key = "herdr-" + _UNSAFE_RE.sub("-", pane).strip("-") if pane else ""
        ids.update(i for i in (session_id, pane_key) if i and len(i) >= 4)
        key = session_id if session_id and KEY_RE.fullmatch(session_id) else pane_key
        name = _text(agent.get("agent")) or _text(session.get("agent"))
        cwd = _text(agent.get("foreground_cwd")) or _text(agent.get("cwd"))
        project = git_project(cwd)
        if project:
            projects.append((project,))
        status = agent.get("agent_status")
        state = STATUSES.get(status) if isinstance(status, str) else None
        session_agent = _text(session.get("agent")) or name
        items.append(Item(HARNESS, key if KEY_RE.fullmatch(key or "-") else "", "session", state,
                          "" if state else UNKNOWN_STATE, projects=(project,) if project else (),
                          harness_text=AGENT_NAMES[name] + HERDR_SUFFIX if name in AGENT_NAMES else HERDR_AGENT_TEXT,
                          session=f"{session_agent}:{session_id}" if session_id and session_agent else None,
                          cwd=cwd))
    return SourceRead(HARNESS, generated=generated, items=items, ids=frozenset(ids),
                      projects=tuple(dict.fromkeys(projects)))


def read(fleet: object, timeout: float = 45.0, should_stop: Callable[[], bool] | None = None) -> SourceRead:
    """Read Herdr's panes (fleet.herdr_command)."""
    command = find(getattr(fleet, "herdr_command", ""), COMMAND, FOLDERS)
    if command is None:
        return SourceRead(HARNESS, error="the herdr command was not found (fleet.herdr_command)")
    try:
        data = run_json([command, "api", "snapshot"], what="herdr api snapshot", timeout=timeout,
                        should_stop=should_stop, cwd=os.path.expanduser("~"),
                        failed_exit=lambda code, _: f"Herdr does not answer (herdr exited with code {code})")
    except SnapshotError as e:
        return SourceRead(HARNESS, error=str(e))
    return parse_snapshot(data, time.time())


def installed(fleet: object) -> bool:
    return find(getattr(fleet, "herdr_command", ""), COMMAND, FOLDERS) is not None
