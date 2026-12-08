"""Public projection of your coding agents for the fleetnotes overlay.

One adapter per harness (fleetnotes.harness: Infinitary, Firstmate, Claude
Code, Herdr) reads its harness with that harness's own read-only command and
returns a ``SourceRead`` of ``Item``s, the shared model.
``build_feed(reads, rules, salt)`` joins them and turns them into the public
feed ``fleet.json``, contract fleetnotes-feed.v2::

    {"schema": "fleetnotes-feed.v2", "generated": "2026-11-04T12:39:50Z",
     "summary": {"running": 4, "validating": 1, "needs_captain": 1,
                 "problem": 0, "paused": 1, "done_recent": 0},
     "sources": ["firstmate", "claude"],
     "notes": [{"key": "3f9c0a1b7e", "project": "Driftwood",
                "who": "Secondmate of Driftwood", "label": "Slack integration",
                "label_from": "title", "kind": "ship", "state": "validating",
                "step": "ci", "harness": "firstmate",
                "started": "2026-11-04T12:22:00Z", "changed": "2026-11-04T12:38:00Z"}]}

The overlay draws each note as one sentence, "who · what" ("Lighthouse ·
the chat bot answers questions", "Secondmate of Driftwood · Slack
integration", "Studio Mac: Harbor · new store screenshots", "Lighthouse ·
Claude Code"), or "who · a crewmate at work" when ``label`` is null. Its
header names the harness when only one is counted ("FIRSTMATE · 7
crewmates", "CLAUDE CODE · 2 sessions"), else says "AGENTS · 7 at work" and
each note names its harness.

Only this leaves the module:
  - closed vocabulary: ``kind`` (ship for a work task, scout for a research
    task or question, session for a loose agent session), ``state``,
    ``step``, ``label_from`` (label, title, harness), ``harness`` and
    ``sources`` (HARNESSES);
  - counts and UTC times: ``summary``, ``started`` (when the task or session
    started), ``changed`` (its last change, or when it finished);
  - ``project``, ``who``: the allowlisted public name of the project, alone or
    with "Secondmate of" or a remote machine's public name before it;
  - ``label``: what the task does, either the approved label of the rules
    file or the task's title after ``public_title`` cleaned it (prefix,
    asides, ids, paths, links, emails and blocked words removed, cut at a
    word boundary), checked against the blocklist on every build; a loose
    session (Claude Code, Herdr) has no title: its label is the approved one
    or the fixed words of its harness ("Claude Code", "Codex in Herdr");
  - ``key``: HMAC of the task or session id with a local salt (opaque, stable).
Task ids and keys, session ids, backlog notes, hold reasons, status-log
text, prompts, folders, computer names, pull requests, secondmate ids and
ssh hosts are read only to decide, never copied.

Rules, deterministic, no model:
  - each adapter gives every item its state in the feed's vocabulary, or none
    with the reason it gets no note and is not counted (queued, closed
    without finishing, unknown or stale state, not a ship or scout task);
  - done: shown for 10 minutes after its last change, then dropped; a loose
    session at rest (idle) is paused for 30 minutes, then dropped;
  - the same agent session seen by two harnesses is one item: an
    orchestrator's task wins over a Herdr pane, which wins over a Claude Code
    session; a loose session whose folder is inside the worktree of an
    orchestrator's task (Infinitary, Firstmate) is that task's work: no note,
    not counted;
  - project not allowed, or its public name (or the machine's) blocked: only
    counted, anonymously;
  - blocked or malformed label, or a public text carrying any task or
    session id: no note (the item is still counted);
  - a title with nothing public left after cleaning: ``label: null``;
  - a harness read without a valid reading time is refused, never re-dated;
    a harness that cannot be read drops out alone and is named in the log.
"""

from __future__ import annotations

import math
import os
import re
import sys
import time
import unicodedata
from collections import Counter
from dataclasses import dataclass, field, replace
from typing import Callable, Iterable

from fleetnotes.config import FLEET_MAX_SECONDS, FLEET_SOURCES, FleetConfig
from fleetnotes.notes import (
    FLEET_SCHEMA, LABEL_MAX, PROJECT_MAX, KEY_RE, NoteStore, Rules,
    contains_id, fold, iso_utc, parse_iso, task_key, text_width,
)

HARNESSES = FLEET_SOURCES
HARNESS_NAMES = {"infinitary": "Infinitary", "firstmate": "Firstmate", "claude": "Claude Code", "herdr": "Herdr"}
ORCHESTRATORS = frozenset({"infinitary", "firstmate"})  # their items are tasks; the others', loose sessions
# Agents a Herdr pane may run (Herdr's own names), as a note says them: a loose
# session's only words besides an approved label. A closed list, so no text
# the harness prints is ever published.
AGENT_NAMES = {"claude": "Claude Code", "codex": "Codex", "copilot": "Copilot", "cursor": "Cursor",
               "opencode": "OpenCode", "gemini": "Gemini", "amp": "Amp", "pi": "Pi", "droid": "Droid",
               "kimi": "Kimi", "qwen": "Qwen", "grok": "Grok", "devin": "Devin", "kilo": "Kilo",
               "hermes": "Hermes", "antigravity_cli": "Antigravity", "mastracode": "Mastra Code",
               "qodercli": "Qoder"}
# Fixed English forms, like "Secondmate of ": the overlay says them in its own language.
HERDR_SUFFIX = " in Herdr"
HERDR_AGENT_TEXT = "an agent" + HERDR_SUFFIX
HARNESS_TEXTS = frozenset({"Claude Code", HERDR_AGENT_TEXT, *(n + HERDR_SUFFIX for n in AGENT_NAMES.values())})
# The same agent session seen twice: the lower rank stays.
RANK = {"infinitary": 0, "firstmate": 0, "herdr": 1, "claude": 2}

KINDS = ("ship", "scout", "session")
STATE_ORDER = ("needs_captain", "problem", "done", "validating", "running", "paused")
SUMMARY_KEYS = ("running", "validating", "needs_captain", "problem", "paused", "done_recent")
STEPS = ("review", "test", "lint", "docs", "push", "pr", "ci", "rebase")
LABEL_FROM = ("label", "title", "harness")
FEED_KEYS = frozenset({"schema", "generated", "summary", "sources", "notes"})
NOTE_KEYS = frozenset({"key", "project", "who", "label", "label_from", "kind", "state", "step",
                       "position", "total", "harness", "started", "changed"})
REQUIRED_NOTE_KEYS = frozenset({"key", "project", "who", "label", "label_from", "kind", "state",
                                "harness", "started", "changed"})

# A fixed form of the contract, never translated here: the overlay with ?lang=es shows
# "Secondmate of <project>" as "El secondmate de <project>" (docs/contracts.md).
SECONDMATE_PREFIX = "Secondmate of "
WHO_MAX = max(len(SECONDMATE_PREFIX) + PROJECT_MAX, PROJECT_MAX + len(": ") + PROJECT_MAX)  # 34
IDLE_TEXT = "a crewmate at work"
ORIGINS = ("main", "secondmate", "remote")

DONE_VISIBLE_SECONDS = 10 * 60
IDLE_VISIBLE_SECONDS = 30 * 60  # a loose session at rest
MAX_FEED_NOTES = 10
STALE_SECONDS = 180  # the overlay hides fleet notes from an older feed
_MAX_FUTURE_SKEW = 120
_MAX_AGE = 30 * 24 * 3600
_KEY_HEX_RE = re.compile(r"[0-9a-f]{10}")

# Why an item got a note or not: `fleetnotes fleet plan` and the watcher's log print
# these, with counts; only `plan --ids` pairs them with task or session ids.
COUNTED = "counted only"
HIDDEN = "neither shown nor counted"
PUBLISHED = "published"
PRIVATE_PROJECT = f"{COUNTED}: project not allowed"
BLOCKED_PROJECT = f"{COUNTED}: public name blocked or not valid"
BLOCKED_LABEL = f"{COUNTED}: label blocked or not valid"
NO_ID = f"{COUNTED}: no usable id"
TRIMMED = f"{COUNTED}: does not fit in the feed"
DONE_OLD = f"{HIDDEN}: done more than 10 min ago"
IDLE_OLD = f"{HIDDEN}: idle for more than 30 min"
NOT_STARTED = f"{HIDDEN}: queued or not started"
CLOSED = f"{HIDDEN}: closed without finishing"
UNKNOWN_STATE = f"{HIDDEN}: unknown state"
OTHER_KIND = f"{HIDDEN}: not a ship or scout task"
SAME_SESSION = f"{HIDDEN}: the same session as another note"
TASK_WORK = f"{HIDDEN}: the work of an orchestrator's task"

PHRASES = {"running": "running", "validating": "validating", "needs_captain": "waiting on the captain",
           "problem": "stuck", "paused": "paused", "done": "done!"}


class SnapshotError(Exception):
    """A harness could not be read or used. Messages are fixed words: never its content."""


# ---------------------------------------------------------------------------
# The shared model: what every adapter returns
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Item:
    """One task or agent session, as an adapter read it. Every text field is
    private: only what build_feed derives under the rules leaves."""
    harness: str                     # HARNESSES: the adapter that read it
    id: str                          # task id or key, or session id: labels go by it
    kind: str                        # KINDS
    state: str | None                # STATE_ORDER, or None: no note, not counted
    reason: str = ""                 # why no state (a Decision reason)
    step: str | None = None
    projects: tuple[str, ...] = ()   # names the rules may allow it by, tried in order
    title: str | None = None         # a task's title, cleaned by public_title
    harness_text: str | None = None  # a loose session's words without a label (HARNESS_TEXTS)
    origin: str = "main"             # ORIGINS (Firstmate's homes and machines)
    place: str | None = None         # a remote machine's configured public name
    tag: str = ""                    # a secondmate id or ssh host: only `plan --ids`
    started: float | None = None     # epoch seconds
    changed: float | None = None     # epoch seconds; None for a loose session: stamped when seen
    session: str | None = None       # "agent:session id", the same in every harness that sees it
    cwd: str | None = None           # a loose session's folder

    @property
    def loose(self) -> bool:
        return self.harness not in ORCHESTRATORS


@dataclass
class SourceStatus:
    """How reading one view of a harness went (Firstmate: each home and machine)."""
    origin: str
    tag: str                  # private (secondmate id, ssh host)
    place: str | None = None  # public (a remote machine's name)
    error: str | None = None  # fixed words, never fleet content


@dataclass
class SourceRead:
    """What one adapter read, or why it could not."""
    harness: str
    generated: float | None = None   # when it was read (epoch seconds)
    items: list[Item] = field(default_factory=list)
    ids: frozenset[str] = frozenset()       # every id and key it names: none may be published
    projects: tuple[tuple[str, ...], ...] = ()  # names of every project it knows of
    private: frozenset[str] = frozenset()   # folded words no title may carry (computers, hosts)
    covers: tuple[str, ...] = ()            # folders of its tasks' work: a loose session inside is theirs
    error: str | None = None                # fixed words: the harness could not be read
    views: list[SourceStatus] = field(default_factory=list)  # Firstmate's homes and machines


@dataclass(frozen=True)
class Decision:
    task_id: str      # private: the task or session id; only `plan --ids` shows it, never logged or published
    reason: str
    detail: str = ""  # which rule decided, never the blocked text
    source: str = ""  # the harness, then private parts (a secondmate id or ssh host): only `plan --ids`


@dataclass
class FeedResult:
    feed: dict
    decisions: list[Decision] = field(default_factory=list)
    read: list[SourceRead] = field(default_factory=list)    # harnesses used
    unread: list[SourceRead] = field(default_factory=list)  # harnesses not read, or refused

    def counts(self) -> Counter:
        return Counter(d.reason for d in self.decisions)


class StateClock:
    """When the watcher first saw each loose session in its current state.

    Herdr and ``claude agents`` give no time of change, so a session's
    ``changed`` is the first read that saw its state: "done!" for 10 min and
    "paused" for 30 min count from there. It lives as long as the watcher;
    without one (``fleet plan``, ``watch --once``) a state counts from this read.
    """

    def __init__(self) -> None:
        self._seen: dict[tuple[str, str], tuple[str, float, str]] = {}  # key -> (state, since, harness)

    def since(self, key: tuple[str, str], state: str, now: float, harness: str = "") -> float:
        seen = self._seen.get(key)
        if seen is None or seen[0] != state:
            seen = (state, now, harness)
        self._seen[key] = (seen[0], seen[1], harness or seen[2])  # the harness that saw it last
        return seen[1]

    def keep(self, keys: Iterable[tuple[str, str]], unread: Iterable[str] = ()) -> None:
        """Forget sessions no read names any more. A harness that could not be
        read this time keeps its stamps: its sessions did not change, so they
        must not come back as just done or just idle once it reads again."""
        keys, unread = set(keys), set(unread)
        self._seen = {k: v for k, v in self._seen.items() if k in keys or v[2] in unread}


# ---------------------------------------------------------------------------
# Helpers the adapters share
# ---------------------------------------------------------------------------

def plausible(ts: float | None, generated: float) -> float | None:
    """``ts`` when it is no more than 30 days before ``generated`` nor 2 min after it."""
    if ts is None or not generated - _MAX_AGE <= ts <= generated + _MAX_FUTURE_SKEW:
        return None
    return ts


def seconds(ms: object) -> float | None:
    """Epoch milliseconds as epoch seconds, or None."""
    if isinstance(ms, bool) or not isinstance(ms, (int, float)) or not math.isfinite(ms):
        return None
    return ms / 1000.0


def valid_generated(ts: float | None, now: float) -> float | None:
    """A reading time the feed may carry: set, after 1970 and not in the future."""
    if ts is None or ts <= 0 or ts > now + _MAX_FUTURE_SKEW:
        return None
    return ts


def _comparable(path: str) -> str:
    path = os.path.normpath(os.path.realpath(os.path.expanduser(path)))
    return path.casefold() if sys.platform == "darwin" else path  # APFS is case-insensitive by default


def inside(path: str, folder: str) -> bool:
    """True when ``path`` is ``folder`` or lies under it."""
    path, folder = _comparable(path), _comparable(folder)
    return path == folder or path.startswith(folder.rstrip(os.sep) + os.sep)


def git_project(cwd: object) -> str | None:
    """The folder at the root of the git repository holding ``cwd``, or None.

    A linked worktree (a ``.git`` file pointing into another repository's
    ``.git/worktrees``) is its main repository's folder, so a task's worktree
    and its repository are one project. Reads ``.git`` only; runs no git.
    """
    if not isinstance(cwd, str) or not os.path.isabs(cwd):
        return None
    path = os.path.normpath(cwd)
    for _ in range(64):
        dotgit = os.path.join(path, ".git")
        try:
            if os.path.isdir(dotgit):
                return os.path.basename(path) or None
            if os.path.isfile(dotgit):
                with open(dotgit, encoding="utf-8", errors="replace") as f:
                    head = f.read(4096)
                match = re.match(r"gitdir:\s*(.+?)\s*$", head.splitlines()[0] if head else "")
                gitdir = match.group(1) if match else ""
                main = re.fullmatch(r"(.+)/\.git/worktrees/[^/]+/?", gitdir)
                return os.path.basename(main.group(1) if main else path) or None
        except (OSError, ValueError):
            return None
        parent = os.path.dirname(path)
        if parent == path:
            return None
        path = parent
    return None


def who_for(origin: str, project: str, place: str | None = None) -> str:
    """Who does the work, as the stream says it."""
    if origin == "secondmate":
        return SECONDMATE_PREFIX + project
    if origin == "remote" and place:
        return f"{place}: {project}"
    return project


# -- task titles -> public "what" --------------------------------------------

_ASIDE_RE = re.compile(r"\s*(\([^()]*\)|\[[^\[\]]*\])")
_UNCLOSED_RE = re.compile(r"\s*[(\[].*$")
_MARKER_RE = re.compile(r"(SHIP|SCOUT)\b[\s:·-]*")
_PREFIX_RE = re.compile(r"([^:]{1,32}):\s+(\S.*)")
_EDGE = "«»\"'“”‘’()[]{}<>,.;:!?¡¿…*_`"
_DROP_TOKEN_RES = (
    re.compile(r"://|^www\.", re.IGNORECASE),                       # links
    re.compile(r"@"),                                                # emails, user@host
    re.compile(r"^(/|~|\.\.?/)|\\|/[^/]*/"),                        # paths
    re.compile(r"^[a-z0-9_.-]*[a-z][a-z0-9_.-]*/[a-z0-9_./-]+$"),    # relative paths: src/fleet
    re.compile(r"^(?!\d+(\.\d+)*$)[\w-]+(\.[\w-]+)+$"),              # file names, domains, hosts (not 1.5.0)
    re.compile(r"^\d{1,3}(\.\d{1,3}){3}(:\d+)?$"),                   # IPv4
    re.compile(r"^(#\d+|[A-Za-z]{1,6}#\d+|[A-Za-z]{1,6}-\d+)$"),    # tickets, PRs: ABC-123, #12
    re.compile(r"^(?=[0-9a-f]*\d)(?=[0-9a-f]*[a-f])[0-9a-f]{7,40}$", re.IGNORECASE),  # hashes
    re.compile(r"^[a-z0-9]+(-[a-z0-9]+){2,}$"),                      # slugs: lh-ticker-notes
    re.compile(r"^\w+_\w+$"),                                        # snake_case identifiers
)
_STOPWORDS = frozenset(
    "a al ante bajo como con contra cuando de del desde donde e el en entre hacia hasta la las "
    "le les lo los o para pero por que se según sin sobre su sus tras u un una y "
    "and as at for from in of on or the to with".split())


def _drop_token(token: str, ids: Iterable[str]) -> bool:
    core = token.strip(_EDGE)
    if not core:
        return not any(ch.isalnum() for ch in token) and token not in ("—", "–", "-", "·", "/", "+", "&")
    return (any(r.search(core) for r in _DROP_TOKEN_RES)
            or any(contains_id(core, task_id) for task_id in ids))


def _names_any(folded: str, words: Iterable[str]) -> bool:
    """True when the folded text has one of ``words`` as a whole word."""
    return any(re.search(rf"(?<![^\W_]){re.escape(w)}(?![^\W_])", folded) for w in words)


def _trim_tail(words: list[str]) -> list[str]:
    """No dangling connector or separator at the end ("... of", "... —")."""
    while words and (words[-1].strip(_EDGE + "—–-·/+&").casefold() in _STOPWORDS
                     or not any(ch.isalnum() for ch in words[-1])):
        words = words[:-1]
    if words:
        words[-1] = words[-1].rstrip(",;:—–-·")
    return words


def public_title(title: object, rules: Rules, ids: Iterable[str],
                 max_len: int = LABEL_MAX, private: Iterable[str] = ()) -> str | None:
    """What a task does, from its backlog title, fit to publish; or None.

    Drops bracketed and parenthetical asides (and anything after one left
    open), a SHIP/SCOUT marker, a leading "Project:" prefix, and every word
    that is an id (any fleet task id, even written with spaces; tickets,
    hashes, slugs, snake_case), a path, a file name, a domain or host, an IP,
    a link or an email; then cuts at a word boundary to ``max_len`` wide
    ("…" when it cut). Nothing is published (None) when a block rule matches
    anywhere in what is left, when it names one of the ``private`` words (the
    folders of projects that are not allowed, ssh hosts), or when fewer than
    two words that are not connectors remain: like a label, a title is
    published whole or not at all.
    """
    if not isinstance(title, str):
        return None
    ids = tuple(ids)
    text = "".join("" if unicodedata.category(ch) == "Cf"
                   else " " if unicodedata.category(ch).startswith(("C", "Z")) else ch for ch in title)
    text = " ".join(text.split())
    while True:  # nested asides go from the inside out
        shorter = _ASIDE_RE.sub("", text)
        if shorter == text:
            break
        text = shorter
    text = " ".join(_UNCLOSED_RE.sub("", text).split())
    text = _MARKER_RE.sub("", text, count=1) if _MARKER_RE.match(text) else text
    prefix = _PREFIX_RE.fullmatch(text)
    if prefix:
        text = prefix.group(2)
    words = [w.replace('"', "") for w in text.split()]
    words = [w for w in words if w and not _drop_token(w, ids)]
    # Separators left alone by a removal: none at the start or twice in a row.
    words = [w for i, w in enumerate(words)
             if any(ch.isalnum() for ch in w) or (i > 0 and any(ch.isalnum() for ch in words[i - 1]))]
    while words and not any(ch.isalnum() for ch in words[0]):
        words = words[1:]
    words = _trim_tail(words)
    text = " ".join(words)
    if text_width(text) > max_len:
        kept: list[str] = []
        for word in words:
            if text_width(" ".join([*kept, word])) > max_len - 1:
                break
            kept.append(word)
        kept = _trim_tail(kept)
        while " ".join(kept).count("«") > " ".join(kept).count("»"):  # no quote left open
            kept = _trim_tail(kept[:max(i for i, w in enumerate(kept) if "«" in w)])
        text = " ".join(kept) + "…" if kept else ""
    content = [w for w in text.split() if any(ch.isalpha() for ch in w)
               and w.strip(_EDGE + "—–-·").casefold() not in _STOPWORDS]
    if len(content) < 2:  # "the stream one" or a lone word says nothing: no text rather than noise
        return None
    if (rules.blocklist.match(text) is not None or any(contains_id(text, i) for i in ids)
            or _names_any(fold(text), private)):
        return None  # a client's name next to "client", a figure next to "price": drop it whole
    return text


# -- the feed -----------------------------------------------------------------

def _usable(reads: Iterable[SourceRead], now: float) -> tuple[list[SourceRead], list[SourceRead]]:
    """(reads the feed may use, reads it may not), each harness at most once."""
    used: list[SourceRead] = []
    unread: list[SourceRead] = []
    for read in reads:
        if read.harness not in HARNESSES or any(r.harness == read.harness for r in (*used, *unread)):
            continue
        if read.error is None and valid_generated(read.generated, now) is None:
            read = SourceRead(read.harness, error="it has no valid reading time", views=read.views,
                              covers=read.covers)
        (used if read.error is None else unread).append(read)
    order = HARNESSES.index
    return sorted(used, key=lambda r: order(r.harness)), sorted(unread, key=lambda r: order(r.harness))


def unread_text(unread: Iterable[SourceRead]) -> str:
    """"Infinitary: Infinitary is not open or does not answer; Herdr: ..." (fixed words only)."""
    return "; ".join(f"{HARNESS_NAMES[r.harness]}: {r.error}" for r in unread)


def build_feed(reads: Iterable[SourceRead], rules: Rules, salt: bytes, now: float | None = None,
               clock: StateClock | None = None) -> FeedResult:
    """Public feed for what the harness adapters read, under ``rules``.

    A harness that could not be read, or whose reading time is missing or in
    the future, is left out and named in the result (``unread``): the others
    still publish. Raises SnapshotError when none can be used: the feed's age
    is what lets the overlay hide a stale fleet, so it is never made up.
    ``clock`` stamps when each loose session was first seen in its state.
    """
    now = time.time() if now is None else now
    reads = list(reads)
    used, unread = _usable(reads, now)
    if not used:
        raise SnapshotError(unread_text(unread) or "there is no source to read")
    generated = min(r.generated for r in used)

    # No published text may carry a task or session id, from whichever harness, whoever approved it.
    ids = set().union(*(r.ids for r in reads))
    # Nor may a title name a project that is not allowed, a computer or an ssh host.
    private = set().union(*(r.private for r in reads))
    for names in (names for r in reads for names in r.projects):
        if not any(name in rules.projects for name in names):
            private.update(f for name in names if len(f := fold(name)) >= 3)
    covers = [folder for r in reads for folder in r.covers]

    entries = [(read, item) for read in used for item in read.items]
    dropped = _joined(entries)
    for index, (_, item) in enumerate(entries):
        if index not in dropped and item.loose and item.cwd and any(inside(item.cwd, c) for c in covers):
            dropped[index] = TASK_WORK
    if clock is not None:
        clock.keep((_clock_key(item) for _, item in entries), (r.harness for r in unread))

    summary = dict.fromkeys(SUMMARY_KEYS, 0)
    counted: set[str] = set()
    decisions: list[Decision] = []
    candidates: list[tuple[dict, float, int]] = []  # (note, changed, decision index)
    used_keys: set[str] = set()

    def carries_id(text: str | None) -> bool:
        return text is not None and any(contains_id(text, other) for other in ids)

    for index, (read, item) in enumerate(entries):
        source = HARNESS_NAMES[item.harness] + (f" · {item.origin} {item.tag}" if item.tag else "")

        def decide(reason: str, detail: str = "") -> None:
            decisions.append(Decision(item.id, reason, detail, source))

        if index in dropped:
            decide(dropped[index])
            continue
        state = item.state
        if state is None:
            decide(item.reason or UNKNOWN_STATE)
            continue
        if state not in STATE_ORDER or item.kind not in KINDS:
            decide(UNKNOWN_STATE if item.kind in KINDS else OTHER_KIND)
            continue
        when = read.generated
        if item.loose:  # its harness gives no time of change: when this watcher first saw this state
            changed = clock.since(_clock_key(item), state, when, item.harness) if clock is not None else when
        else:
            changed = plausible(item.changed, when)
        if state == "done":
            if changed is None or when - changed > DONE_VISIBLE_SECONDS:
                decide(DONE_OLD)
                continue
            summary["done_recent"] += 1
        elif item.loose and state == "paused" and when - changed > IDLE_VISIBLE_SECONDS:
            decide(IDLE_OLD)
            continue
        else:
            summary[state] += 1
        counted.add(item.harness)

        if not KEY_RE.fullmatch(item.id):
            decide(NO_ID)
            continue
        allowed = next((name for name in item.projects if name in rules.projects), None)
        project, problem = rules.check_project(allowed) if allowed else (None, None)
        place = None
        if project is not None and item.origin == "remote":
            place, place_problem = rules.check_place(item.place or "")
            if place is None:
                project, problem = None, place_problem
        who = who_for(item.origin, project, place) if project is not None else None
        if who is not None and carries_id(who):
            project, problem = None, "public name with a task's id"
        elif who is not None and (rule := rules.blocklist.match(who)) is not None:
            project, problem = None, f"'who' blocked by the {rule.describe(rules.name)}"
        if project is None:
            decide(BLOCKED_PROJECT if problem else PRIVATE_PROJECT, problem or "")
            continue
        label, problem = rules.check_label(item.id)
        if carries_id(label):
            problem = "label with a task's id"
        if problem:
            decide(BLOCKED_LABEL, problem)
            continue
        label_from = "label" if label is not None else None
        if label is None and item.loose:  # a loose session has no title: only its harness's fixed words
            text = item.harness_text
            if text in HARNESS_TEXTS and rules.blocklist.match(text) is None and not carries_id(text):
                label, label_from = text, "harness"
        elif label is None:
            label = public_title(item.title, rules, ids, private=private)
            label_from = "title" if label is not None else None
        started = plausible(item.started, when)
        key = task_key(salt, item.id)
        if key in used_keys:  # the same id in two homes or harnesses: still two opaque keys
            key = task_key(salt, f"{item.origin}\x00{item.tag}\x00{item.id}")
            if key in used_keys:
                key = task_key(salt, f"{item.harness}\x00{item.origin}\x00{item.tag}\x00{item.id}")
        used_keys.add(key)
        note = {"key": key, "project": project, "who": who, "label": label,
                "label_from": label_from, "kind": item.kind, "state": state}
        if item.step:
            note["step"] = item.step
        note["harness"] = item.harness
        note["started"] = iso_utc(started) if started is not None else None
        note["changed"] = iso_utc(changed) if changed is not None else None
        decide(PUBLISHED)
        candidates.append((note, changed or 0.0, len(decisions) - 1))

    candidates.sort(key=lambda c: (STATE_ORDER.index(c[0]["state"]), -c[1]))
    for _, _, index in candidates[MAX_FEED_NOTES:]:
        d = decisions[index]
        decisions[index] = Decision(d.task_id, TRIMMED, "", d.source)
    feed = {"schema": FLEET_SCHEMA, "generated": iso_utc(generated), "summary": summary,
            "sources": [h for h in HARNESSES if h in counted],
            "notes": [note for note, _, _ in candidates[:MAX_FEED_NOTES]]}
    validate_feed(feed)
    return FeedResult(feed, decisions, used, unread)


def _clock_key(item: Item) -> tuple[str, str]:
    return ("session", item.session) if item.session else (item.harness, item.id)


def _joined(entries: list[tuple[SourceRead, Item]]) -> dict[int, str]:
    """Items to drop because another harness sees the same agent session.

    The one kept is the one with a state, an orchestrator's task before a
    Herdr pane before a Claude Code session; it takes the start time of the
    others when it has none (Herdr gives no times).
    """
    groups: dict[str, list[int]] = {}
    for index, (_, item) in enumerate(entries):
        if item.session:
            groups.setdefault(item.session, []).append(index)
    dropped: dict[int, str] = {}
    for group in groups.values():
        if len(group) < 2:
            continue
        keep = min(group, key=lambda i: (entries[i][1].state is None, RANK[entries[i][1].harness], i))
        read, item = entries[keep]
        if item.started is None:
            starts = [entries[i][1].started for i in group if entries[i][1].started is not None]
            if starts:
                entries[keep] = (read, replace(item, started=min(starts)))
        dropped.update((i, SAME_SESSION) for i in group if i != keep)
    return dropped


def validate_feed(feed: object) -> None:
    """Raise ValueError unless ``feed`` holds only contract keys and public values."""
    def need(ok: bool, what: str) -> None:
        if not ok:
            raise ValueError(f"feed outside the contract: {what}")

    def text(value: object, top: int) -> bool:
        return isinstance(value, str) and 0 < len(value) <= top

    need(isinstance(feed, dict) and set(feed) == FEED_KEYS, "top-level keys")
    need(feed["schema"] == FLEET_SCHEMA, "schema")
    need(parse_iso(feed["generated"]) is not None, "generated")
    summary = feed["summary"]
    need(isinstance(summary, dict) and set(summary) == set(SUMMARY_KEYS), "summary keys")
    need(all(type(v) is int and v >= 0 for v in summary.values()), "summary values")
    sources = feed["sources"]
    need(isinstance(sources, list) and all(s in HARNESSES for s in sources)
         and len(sources) == len(set(sources)), "sources")
    need(isinstance(feed["notes"], list) and len(feed["notes"]) <= MAX_FEED_NOTES, "notes")
    keys = [note.get("key") for note in feed["notes"] if isinstance(note, dict)]
    need(len(keys) == len(set(keys)), "repeated keys")
    for note in feed["notes"]:
        need(isinstance(note, dict) and REQUIRED_NOTE_KEYS <= set(note) <= NOTE_KEYS, "keys of a note")
        need(isinstance(note["key"], str) and bool(_KEY_HEX_RE.fullmatch(note["key"])), "key")
        need(text(note["project"], PROJECT_MAX), "project")
        need(text(note["who"], WHO_MAX) and note["who"].endswith(note["project"]), "who")
        need(note["label"] is None or text(note["label"], LABEL_MAX), "label")
        need(note["label_from"] in ((None,) if note["label"] is None else LABEL_FROM), "label_from")
        need(note["label_from"] != "harness" or note["label"] in HARNESS_TEXTS, "label_from")
        need(note["kind"] in KINDS, "kind")
        need(note["state"] in STATE_ORDER, "state")
        need(note.get("step") is None or note["step"] in STEPS, "step")
        need(note["harness"] in sources, "harness")
        for key in ("position", "total"):
            need(note.get(key) is None or (type(note[key]) is int and note[key] >= 0), key)
        for key in ("started", "changed"):
            need(note[key] is None or parse_iso(note[key]) is not None, key)


def refilter_feed(feed: dict | None, rules: Rules, salt: bytes) -> dict | None:
    """Re-apply ``rules`` to a feed already published, without reading the fleet.

    It only takes away, so ``deny`` and ``unlabel`` reach the stream within one
    overlay poll: notes of a project no longer allowed (or whose "who" is now
    blocked) go, a label that is no longer the approved one and a title or
    harness's words that are now blocked become null. It never adds or changes
    text: a new label, or what replaces a removed label, waits for the next
    build_feed, which also checks them against every task and session id of
    the fleet. Returns None when nothing may be published.
    """
    if not rules.publishing or feed is None:
        return None
    try:
        validate_feed(feed)
    except (ValueError, KeyError, TypeError):
        return None
    allowed = {name for key in rules.projects if (name := rules.check_project(key)[0])}
    approved = {task_key(salt, task_id): rules.check_label(task_id)[0] for task_id in rules.labels}
    notes = []
    for note in feed["notes"]:
        if note["project"] not in allowed or rules.blocklist.match(note["who"]) is not None:
            continue
        label = note["label"]
        if label is not None and note["label_from"] == "label":
            keep = approved.get(note["key"]) == label
        else:
            keep = label is not None and rules.blocklist.match(label) is None
        notes.append({**note, "label": label if keep else None, "label_from": note["label_from"] if keep else None})
    return {**feed, "notes": notes}


# ---------------------------------------------------------------------------
# Text for people (plan, watcher log): counts only
# ---------------------------------------------------------------------------

def _plural(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def header_text(summary: dict, sources: Iterable[str] | None = None) -> str | None:
    """The overlay's header line, or None.

    One harness counted: its name and what it counts ("FIRSTMATE · 7
    crewmates · 1 waiting", "CLAUDE CODE · 2 sessions"); several: "AGENTS · 7
    at work · 1 waiting", and each note names its harness. ``sources`` None
    is a fleetnotes-feed.v1 feed, which only Firstmate wrote.
    """
    total = sum(summary.get(k, 0) for k in ("running", "validating", "needs_captain", "problem", "paused"))
    if not total:
        return None
    sources = ["firstmate"] if sources is None else [s for s in sources if s in HARNESSES]
    if len(sources) == 1 and sources[0] in ORCHESTRATORS:
        parts = [f"{sources[0].upper()} · {_plural(total, 'crewmate', 'crewmates')}"]
    elif len(sources) == 1:
        parts = [f"{HARNESS_NAMES[sources[0]].upper()} · {_plural(total, 'session', 'sessions')}"]
    else:
        parts = [f"AGENTS · {total} at work"]
    if summary.get("needs_captain"):
        parts.append(f"{summary['needs_captain']} waiting")
    if summary.get("problem"):
        parts.append(f"{summary['problem']} stuck")
    return " · ".join(parts)


def note_text(note: dict, sources: Iterable[str] = ()) -> tuple[str, str]:
    """(sentence, state) of a note as the overlay draws it; with several
    ``sources`` the state names the harness unless the sentence already does."""
    sentence = f"{note.get('who') or note['project']} · {note['label'] or IDLE_TEXT}"
    state = PHRASES.get(note["state"], note["state"])
    harness = note.get("harness")
    if len(list(sources)) > 1 and harness in HARNESS_NAMES and note.get("label_from") != "harness":
        state += f" · {HARNESS_NAMES[harness]}"
    return sentence, state


def views_text(views: Iterable[SourceStatus]) -> str:
    """Firstmate's homes read: "main + 3 secondmates; unread: 1 remote" (counts, never ids or hosts)."""
    views = list(views)
    read = Counter(v.origin for v in views if not v.error)
    unread = Counter(v.origin for v in views if v.error)
    names = {"main": ("main", "main"), "secondmate": ("secondmate", "secondmates"),
             "remote": ("remote", "remotes")}

    def part(origin: str, n: int) -> str:
        one, many = names[origin]
        return one if origin == "main" else _plural(n, one, many)

    used = " + ".join(part(o, read[o]) for o in ORIGINS if read.get(o))
    missing = ", ".join(part(o, unread[o]) for o in ORIGINS if unread.get(o))
    return (used or "none") + (f"; unread: {missing}" if missing else "")


def view_lines(views: Iterable[SourceStatus]) -> list[str]:
    """Firstmate's lines for `fleetnotes fleet plan`: each remote machine by its public
    name, read or not, and the unread secondmate homes grouped by their fixed-words error."""
    views = list(views)
    lines = [f"{v.place}: " + (f"unread ({v.error})" if v.error else "read") for v in views if v.origin == "remote"]
    failed = [v.error for v in views if v.origin == "secondmate" and v.error]
    return lines + [f"{failed.count(e)} secondmate home(s) unread: {e}" for e in sorted(set(failed))]


def sources_text(read: Iterable[SourceRead], unread: Iterable[SourceRead] = ()) -> str:
    """"Infinitary + Firstmate (main + 1 remote) + Claude Code (unread: Herdr)": names and counts only."""
    def name(r: SourceRead) -> str:
        extra = [v for v in r.views if v.origin != "main"]
        return HARNESS_NAMES[r.harness] + (f" ({views_text(r.views)})" if extra else "")

    used = " + ".join(name(r) for r in read)
    missing = ", ".join(HARNESS_NAMES[r.harness] for r in unread)
    return (used or "none") + (f" (unread: {missing})" if missing else "")


def outcome_line(result: FeedResult) -> str:
    """One log line about a build: counts, the harnesses and the header, no names."""
    counts = result.counts()
    shown = counts.get(PUBLISHED, 0)
    parts = [_plural(shown, "note", "notes")]
    counted = sum(n for reason, n in counts.items() if reason.startswith(COUNTED))
    if counted:
        parts.append(f"{counted} {COUNTED}")
    hidden = sum(n for reason, n in counts.items() if reason.startswith(HIDDEN))
    if hidden:
        parts.append(f"{hidden} {HIDDEN}")
    blocked = [d.detail for d in result.decisions if d.detail]
    if blocked:
        parts.append("suppressed: " + "; ".join(sorted(set(blocked))))
    parts.append(f"sources: {sources_text(result.read, result.unread)}")
    feed = result.feed
    parts.append(f"header: {header_text(feed['summary'], feed['sources']) or '(none)'}")
    return " · ".join(parts)


# ---------------------------------------------------------------------------
# One refresh (the watcher's cycle)
# ---------------------------------------------------------------------------

def refresh_feed(store: NoteStore, fleet: FleetConfig | None = None, timeout: float = 45.0,
                 should_stop: Callable[[], bool] | None = None,
                 read: Callable[..., list[SourceRead]] | None = None,
                 clock: StateClock | None = None) -> str:
    """Publish the current fleet feed, or remove it when nothing may be published.

    ``fleet`` is the [fleet] config (which harnesses, their commands);
    ``read(fleet, timeout, should_stop)`` reads them (fleetnotes.harness).
    Returns one log line with counts only. A harness that cannot be read only
    drops out and is named in the line; when none can, the last feed stays:
    the overlay hides fleet notes once it is older than STALE_SECONDS.
    """
    disabled = _disabled(store, store.load_rules())
    if disabled:  # a switched-off panel does not even read the fleet
        store.clear_feed()
        return disabled
    if read is None:
        from fleetnotes.harness import read_sources
        read = read_sources
    failed = f"Keeping the last feed; the overlay hides it after {STALE_SECONDS} s"
    try:
        reads = read(fleet, timeout, should_stop)  # slow: outside the lock
    except SnapshotError as e:
        return f"Could not read the fleet: {e}. {failed}"
    with store.locked():
        # Rules and switch as they are now: a `fleetnotes off`, `deny` or `unlabel`
        # that landed during the read wins.
        rules = store.load_rules()
        disabled = _disabled(store, rules)
        if disabled:
            store.clear_feed()
            return disabled
        try:
            result = build_feed(reads, rules, store.salt(), clock=clock)
        except SnapshotError as e:
            return f"Could not read the fleet: {e}. {failed}"
        store.write_feed(result.feed)  # build_feed validated it against the contract
    return "Published: " + outcome_line(result)


def apply_rules_now(store: NoteStore) -> bool:
    """Re-filter the published feed with the current rules (CLI, after a change)."""
    with store.locked():
        current = store.read_feed()
        if current is None:
            return False
        rules = store.load_rules()
        feed = None if _disabled(store, rules) else refilter_feed(current, rules, store.salt())
        if feed is None:
            store.clear_feed()
            return True
        if feed != current:
            validate_feed(feed)
            store.write_feed(feed)
            return True
        return False


def _disabled(store: NoteStore, rules: Rules) -> str | None:
    """Why nothing may be published now, or None."""
    if store.read_manual()[0]:
        return "Switched off with 'fleetnotes off': publishing nothing"
    if rules.errors:
        lines = ", ".join(e.split(":")[0] for e in rules.errors)
        return f"{rules.name} has errors ({lines}): publishing nothing until they are fixed"
    if not rules.publishing:
        return f"No allowed projects in {rules.name}: publishing nothing"
    return None


# ---------------------------------------------------------------------------
# The watcher (`fleetnotes fleet watch`)
# ---------------------------------------------------------------------------

NO_SOURCE = ("No agent harness found: set fleet.sources, or a harness's command or "
             "fleet.firstmate_home, in the config")


def watch(store: NoteStore, fleet: FleetConfig, *, once: bool = False, interval: float | None = None,
          should_stop: Callable[[], bool] | None = None,
          log: Callable[[str, str], None] = lambda tag, msg: None,
          read: Callable[..., list[SourceRead]] | None = None) -> int:
    """Refresh the feed every ``interval`` seconds until stopped; returns an exit code.

    It runs until ``should_stop()`` says so (checked about once a second, also
    during a fleet read) or, with ``once``, after one refresh. It needs no
    stream state: a caller that has one (a streaming toolkit) passes
    ``should_stop=lambda: not stream_is_live()``. Except with ``once``, it
    removes the feed of a previous session when it starts and its own when it
    stops, so a stopped watcher never leaves an old fleet on screen.
    ``log(tag, line)`` gets one line per change: counts, harness names and
    rule names only. ``read(fleet, timeout, should_stop)`` reads the harnesses
    (default: fleetnotes.harness.read_sources).
    """
    from fleetnotes.harness import selected, selected_text

    names, auto = selected(fleet)
    if not names:
        log("WRN", NO_SOURCE)
        return 2
    top = FLEET_MAX_SECONDS["refresh_seconds"]  # the overlay hides a feed older than 180 s
    interval = min(top, max(5.0, interval if interval is not None else fleet.refresh_seconds))
    stop = should_stop or (lambda: False)
    log("OK", f"fleet watch: every {interval:g}s · sources ({'auto' if auto else 'fleet.sources'}): "
              f"{selected_text(fleet)}")
    if not once and store.clear_feed():
        log("OK", "Removed the feed of the previous session")
    clock = StateClock()  # when each loose session (Claude Code, Herdr) was first seen in its state
    last = None
    while not stop():
        # Fixed cadence: the next read starts `interval` after this one started,
        # however long a slow machine kept it, so a feed is at most interval + one
        # read old (90 + 60 s at the caps) when the next one lands: under 180 s.
        cycle_start = time.monotonic()
        try:
            line = refresh_feed(store, fleet, fleet.snapshot_timeout, should_stop=stop, read=read, clock=clock)
        except Exception as e:  # keep the watcher alive; the feed ages out in the overlay
            line = f"Could not refresh: {e.__class__.__name__}"
        if stop():
            break  # stopped mid-read
        if line != last:
            log("PUB" if line.startswith("Published") else "WRN" if line.startswith("Could not") else "OK", line)
            last = line
        if once:
            break
        deadline = cycle_start + interval
        while not stop() and time.monotonic() < deadline:
            time.sleep(min(1.0, max(0.0, deadline - time.monotonic())))
    if not once and store.clear_feed():
        log("OK", "Feed removed")
    log("OK", "Stopped")
    return 0
