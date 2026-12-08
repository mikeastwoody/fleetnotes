"""Tests for the harness adapters behind the fleet feed: Infinitary
(``infinitary-axi api inf:tasks:board``), Claude Code (``claude agents
--json``) and Herdr (``herdr api snapshot``), how their tasks and loose
sessions join and publish, and how the harnesses are chosen and read
(fleetnotes.harness, fleetnotes.fleet). Firstmate's adapter has its own
tests in test_fleetnotes.py.

What these tests hold the code to: the ticker shows the agents of whichever
harness is used; a loose session shows only its project (the git folder of
its working folder, when allowed) and its state, with a title only from an
approved label; Herdr panes and Claude Code sessions join on the session id;
a loose session inside an orchestrator's task worktree is that task's; done
shows 10 min and idle 30 min; Infinitary's tasks take the state of its own
Now panel; harnesses come from the config or are found; a failing harness
never hides the others; the header names the harnesses.

The fixtures follow the shape of real readings (Claude Code 2.x, Herdr 0.9.5,
Infinitary's board) with every value made up. No real harness is read: each
command is a stand-in script in a temp folder.

Run from the repository root:
    python -m unittest discover -s tests -t . -v
"""

import json
import os
import stat
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fleetnotes.config import FleetConfig
from fleetnotes.fleet import (
    CLOSED, DONE_OLD, IDLE_OLD, NOT_STARTED, OTHER_KIND, PRIVATE_PROJECT, PUBLISHED, SAME_SESSION, TASK_WORK,
    UNKNOWN_STATE, SourceRead, StateClock, build_feed, git_project, header_text, note_text, refresh_feed,
)
from fleetnotes.harness import read_sources, selected
from fleetnotes.harness.claude import parse_agents
from fleetnotes.harness.claude import read as read_claude
from fleetnotes.harness.firstmate import FleetRead, parse_fleet
from fleetnotes.harness.firstmate import read as read_firstmate
from fleetnotes.harness.herdr import parse_snapshot
from fleetnotes.harness.herdr import read as read_herdr
from fleetnotes.harness.infinitary import WORKTREES, parse_board
from fleetnotes.harness.infinitary import read as read_infinitary
from fleetnotes.notes import NoteStore, iso_utc, parse_rules

NOW = 1_796_750_000.0
SALT = bytes(range(32))
SESSION = "3f2a9c1e-7b4d-4e8a-9c2f-1d5e6b7a8c9d"   # a Claude Code session id, as both harnesses give it
OTHER = "8e1b2c3d-4f5a-4b6c-8d7e-9f0a1b2c3d4e"
CODEX = "019a2b3c-4d5e-7f60-8a9b-0c1d2e3f4a5b"
RULES = 'project lighthouse "Lighthouse"\n'


def make_repos(root):
    """A repository "lighthouse" with a linked worktree, and a private repository "guanabana"."""
    repo = os.path.join(root, "code", "lighthouse")
    os.makedirs(os.path.join(repo, ".git", "worktrees", "inf-ticker"))
    os.makedirs(os.path.join(repo, "overlay", "fonts"))
    linked = os.path.join(root, "worktrees", "4c1d2e3f")
    os.makedirs(os.path.join(linked, "scripts"))
    with open(os.path.join(linked, ".git"), "w", encoding="utf-8") as f:
        f.write(f"gitdir: {repo}/.git/worktrees/inf-ticker\n")
    secret = os.path.join(root, "code", "guanabana")
    os.makedirs(os.path.join(secret, ".git"))
    return repo, linked, secret


def claude_session(cwd, status="busy", session_id=SESSION, started=NOW - 1500, **extra):
    """One entry of ``claude agents --json``: an interactive session."""
    entry = {"pid": 48213, "cwd": cwd, "kind": "interactive", "startedAt": int(started * 1000),
             "sessionId": session_id, "name": "kumquat live ticker", "status": status, **extra}
    if status is None:
        del entry["status"]
    return entry


def claude_background(cwd, state, bg_id="bg_7f3e9a2c41"):
    """A background session of ``claude agents --json``."""
    return {"id": bg_id, "kind": "background", "state": state, "cwd": cwd,
            "startedAt": int((NOW - 900) * 1000), "name": "kumquat background job"}


def herdr_agent(cwd, status, agent="claude", session_id=SESSION, pane="w3:p3"):
    """One entry of a Herdr snapshot's ``agents``: an agent in a pane."""
    entry = {"agent": agent, "agent_status": status, "cwd": cwd, "focused": False, "foreground_cwd": cwd,
             "pane_id": pane, "revision": 5, "state_change_seq": 2553, "tab_id": "w3:t1",
             "terminal_id": "term_829fc3a41b207", "terminal_title": "✳ kumquat terminal",
             "terminal_title_stripped": "kumquat terminal", "workspace_id": "w3"}
    if session_id:
        entry["agent_session"] = {"agent": agent, "kind": "id", "source": f"herdr:{agent}", "value": session_id}
    return entry


def herdr_answer(agents):
    """``herdr api snapshot``'s answer, trimmed to what a session of agents holds."""
    return {"id": "cli:api:snapshot", "result": {"type": "session_snapshot", "snapshot": {
        "agents": agents, "focused_pane_id": "w3:p3", "focused_tab_id": "w3:t1", "focused_workspace_id": "w3",
        "layouts": [], "panes": [], "protocol": 22, "tabs": [], "version": "0.9.5", "workspaces": []}}}


def board_task(key, title="Lighthouse: a ticker that names its harness", **fields):
    """One task of Infinitary's board (inf:tasks:board), a started work task unless ``fields`` say otherwise."""
    task = {"id": f"t-{key.lower()}", "key": key, "projectId": "p-1", "kind": "work", "status": "active",
            "activity": "running", "title": title, "startedAt": int((NOW - 600) * 1000),
            "updatedAt": int((NOW - 60) * 1000), "workPosture": {"state": "active", "reason": "turn"}}
    task.update(fields)
    return task


def board(tasks, at=NOW):
    """Infinitary's board answer's value: its projects and tasks."""
    return {"seq": 1, "at": int(at * 1000), "links": [], "tasks": tasks, "projects": [{
        "id": "p-1", "key": "LIGH", "name": "Lighthouse app", "archived": False, "repo": {"name": "lighthouse"}}]}


def executable(path, text):
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR)
    return path


class GitProjectTest(unittest.TestCase):
    """A loose session's project is the git root folder of its working folder."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo, self.linked, self.secret = make_repos(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_the_project_is_the_repositorys_folder(self):
        self.assertEqual(git_project(self.repo), "lighthouse")
        self.assertEqual(git_project(os.path.join(self.repo, "overlay", "fonts")), "lighthouse")
        self.assertEqual(git_project(os.path.join(self.secret, "src")), "guanabana")  # need not exist

    def test_a_linked_worktree_is_its_main_repository(self):
        self.assertEqual(git_project(os.path.join(self.linked, "scripts")), "lighthouse")

    def test_a_submodule_is_its_own_folder(self):
        sub = os.path.join(self.repo, "vendor", "tidepool")
        os.makedirs(sub)
        with open(os.path.join(sub, ".git"), "w", encoding="utf-8") as f:
            f.write("gitdir: ../../.git/modules/tidepool\n")
        self.assertEqual(git_project(sub), "tidepool")

    def test_no_repository_no_project(self):
        plain = os.path.join(self.tmp.name, "Downloads")
        os.makedirs(plain)
        self.assertIsNone(git_project(plain))
        self.assertIsNone(git_project("code/lighthouse"))  # relative: never guessed
        self.assertIsNone(git_project(None))


class InfinitaryAdapterTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def test_tasks_take_the_state_of_infinitarys_now_panel(self):
        # The groups of Infinitary's own Now panel: waiting on the captain, stuck, checks, paused,
        # working, landed; queued, backlog, dropped and closed without finishing get no note.
        cases = {
            "LIGH-1": ({"waitingCardId": "card-1"}, ("needs_captain", None, "")),
            "LIGH-2": ({"status": "open", "requiredAction": {"id": "a"}}, ("needs_captain", None, "")),
            "LIGH-3": ({"answerNoteId": "note-1"}, ("needs_captain", None, "")),
            "LIGH-4": ({"workPosture": {"state": "active", "reason": "checks"}}, ("validating", "ci", "")),
            "LIGH-5": ({"workPosture": {"state": "active", "atProvider": "stuck"}}, ("problem", None, "")),
            "LIGH-6": ({"place": {"name": "Studio", "reach": "out-of-reach"}}, ("problem", None, "")),
            "LIGH-7": ({"workPosture": {"state": "paused"}}, ("paused", None, "")),
            "LIGH-8": ({"workPosture": {"state": "active", "reason": "dependency"}}, ("paused", None, "")),
            "LIGH-9": ({"workPosture": {"state": "idle", "maintainers": ["a reviewer"]}}, ("paused", None, "")),
            "LIGH-10": ({}, ("running", None, "")),
            "LIGH-11": ({"status": "open", "firstmate": "handed"}, ("running", None, "")),
            "LIGH-12": ({"status": "open", "startPolicy": "on-request"}, (None, None, NOT_STARTED)),
            "LIGH-13": ({"status": "open"}, (None, None, NOT_STARTED)),
            "LIGH-14": ({"startAttempt": {"phase": "preparing"}}, (None, None, NOT_STARTED)),
            "LIGH-15": ({"backlogSince": 1}, (None, None, NOT_STARTED)),
            "LIGH-16": ({"status": "done", "closedReason": "merged", "closedAt": int((NOW - 120) * 1000)},
                        ("done", None, "")),
            "LIGH-17": ({"status": "done", "closedReason": "cancelled"}, (None, None, CLOSED)),
            "LIGH-18": ({"status": "dropped"}, (None, None, CLOSED)),
            "LIGH-19": ({"kind": "decision"}, (None, None, OTHER_KIND)),
            "LIGH-20": ({"status": "archived"}, (None, None, UNKNOWN_STATE)),
        }
        read = parse_board(board([board_task(key, **fields) for key, (fields, _) in cases.items()]))
        self.assertIsNone(read.error)
        self.assertEqual({i.id: (i.state, i.step, i.reason) for i in read.items},
                         {key: expected for key, (_, expected) in cases.items()})
        first = read.items[0]
        self.assertEqual((first.harness, first.kind, first.projects, first.title, first.started, first.changed),
                         ("infinitary", "ship", ("lighthouse", "LIGH"),   # a name with spaces is no rules name
                          "Lighthouse: a ticker that names its harness", NOW - 600, NOW - 60))
        done = next(i for i in read.items if i.id == "LIGH-16")
        self.assertEqual(done.changed, NOW - 120)                 # when it closed
        self.assertEqual(read.generated, NOW)
        self.assertTrue({"LIGH-1", "t-ligh-1"} <= read.ids)
        self.assertEqual(read.covers, WORKTREES)
        self.assertEqual(read.projects, (("lighthouse", "LIGH", "Lighthouse app"),))
        self.assertEqual(read.private, frozenset({"studio"}))     # a computer's name is never a title word
        question = parse_board(board([board_task("LIGH-21", kind="question")])).items[0]
        self.assertEqual((question.kind, question.state), ("scout", "running"))

    def stand_in(self, name, script):
        return executable(os.path.join(self.tmp.name, name), "#!/bin/sh\n" + script)

    def test_it_reads_the_board_with_its_own_command(self):
        log = os.path.join(self.tmp.name, "axi.log")
        answer = os.path.join(self.tmp.name, "board.json")
        with open(answer, "w", encoding="utf-8") as f:
            json.dump({"channel": "inf:tasks:board", "value": board([board_task("LIGH-1")])}, f)
        axi = self.stand_in("infinitary-axi", f'echo "argv: $*" > "{log}"\ncat "{answer}"\n')
        read = read_infinitary(FleetConfig(infinitary_command=axi), timeout=10)
        self.assertIsNone(read.error)
        self.assertEqual([(i.id, i.state) for i in read.items], [("LIGH-1", "running")])
        with open(log, encoding="utf-8") as f:
            self.assertEqual(f.read(), "argv: api inf:tasks:board --json\n")

    def test_a_refusal_says_why_in_fixed_words(self):
        leaky = "echo 'error: kumquat in a card'\n"
        cases = {
            "closed": (leaky + "echo 'code: NO_CHANNEL'\nexit 1\n", "Infinitary is not open or does not answer"),
            "busy": (leaky + "echo 'code: BUSY'\nexit 1\n", "Infinitary is still busy with an earlier command"),
            "older": (leaky + "echo 'code: VALIDATION_ERROR'\nexit 1\n",
                      "Infinitary does not understand the command (another version of Infinitary?)"),
            "refused": (leaky + "echo 'code: REFUSED'\nexit 1\n",
                        "Infinitary refused the command (was it started from an Infinitary task?)"),
            "off": ("echo 'error: the Infinitary command is off in Settings'\nexit 1\n",
                    "infinitary-axi is switched off (Infinitary: Settings, Integrations, Infinitary command)"),
            "other": (leaky + "exit 3\n", "infinitary-axi exited with code 3"),
            "not json": (leaky, "Infinitary did not return JSON"),
            "another channel": ("echo '{\"channel\": \"inf:kumquat\", \"value\": {}}'\n",
                                "Infinitary's board does not have the expected form"),
        }
        for name, (script, error) in cases.items():
            with self.subTest(name):
                axi = self.stand_in(f"axi-{name.replace(' ', '-')}", script)
                read = read_infinitary(FleetConfig(infinitary_command=axi), timeout=10)
                self.assertEqual((read.error, read.covers), (error, WORKTREES))
        missing = FleetConfig(infinitary_command=os.path.join(self.tmp.name, "no-axi"))
        self.assertEqual(read_infinitary(missing).error,
                         "the infinitary-axi command was not found (fleet.infinitary_command)")


class ClaudeAdapterTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo, _, _ = make_repos(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_states_of_interactive_and_background_sessions(self):
        # busy runs, waiting waits on the captain, idle is paused; in the background working,
        # blocked, done and failed (stuck); stopped is over.
        sessions = [claude_session(self.repo, "busy", "a0000001"),
                    claude_session(self.repo, "waiting", "a0000002", waitingFor="dialog"),
                    claude_session(self.repo, "idle", "a0000003"),
                    claude_session(self.repo, None, "a0000004"),
                    claude_session(self.repo, "compacting", "a0000005"),
                    claude_background(self.repo, "working", "bg_1"), claude_background(self.repo, "blocked", "bg_2"),
                    claude_background(self.repo, "done", "bg_3"), claude_background(self.repo, "failed", "bg_4"),
                    claude_background(self.repo, "stopped", "bg_5")]
        read = parse_agents(sessions, NOW)
        self.assertIsNone(read.error)
        self.assertEqual([(i.id, i.state, i.reason) for i in read.items], [
            ("a0000001", "running", ""), ("a0000002", "needs_captain", ""), ("a0000003", "paused", ""),
            ("a0000004", None, CLOSED), ("a0000005", None, UNKNOWN_STATE),
            ("bg_1", "running", ""), ("bg_2", "needs_captain", ""), ("bg_3", "done", ""), ("bg_4", "problem", ""),
            ("bg_5", None, CLOSED)])
        first = read.items[0]
        self.assertEqual((first.kind, first.projects, first.harness_text, first.session, first.started),
                         ("session", ("lighthouse",), "Claude Code", "claude:a0000001", NOW - 1500))
        self.assertIsNone(read.items[5].session)  # a background session has no session id to join on
        self.assertIn("a0000001", read.ids)

    def test_an_answer_that_is_not_a_list_is_an_error(self):
        self.assertEqual(parse_agents({"sessions": []}, NOW).error, "claude agents did not return a list of sessions")

    def test_it_reads_the_default_profile_from_the_home_folder(self):
        # `claude agents --json` on the default profile, even for a watcher started inside Claude Code.
        home = os.path.join(self.tmp.name, "home")
        os.makedirs(home)
        log = os.path.join(self.tmp.name, "claude.log")
        answer = os.path.join(self.tmp.name, "agents.json")
        with open(answer, "w", encoding="utf-8") as f:
            json.dump([claude_session(self.repo, "waiting", waitingFor="dialog")], f)
        claude = executable(os.path.join(self.tmp.name, "claude"), "#!/bin/sh\n"
                            f'{{ echo "argv: $*"; echo "pwd: $(pwd -P)"; env | sed -n "s/^\\(CLAUDE[A-Z_]*\\)=.*/env: \\1/p"; }} > "{log}"\n'
                            f'cat "{answer}"\n')
        other_profile = {"HOME": home, "CLAUDE_CONFIG_DIR": "/elsewhere/.claude-other", "CLAUDECODE": "1",
                         "CLAUDE_CODE_ENTRYPOINT": "cli", "CLAUDE_CODE_SSE_PORT": "50123"}
        with mock.patch.dict(os.environ, other_profile):
            read = read_claude(FleetConfig(claude_command=claude), timeout=10)
        self.assertIsNone(read.error)
        self.assertEqual([(i.id, i.state) for i in read.items], [(SESSION, "needs_captain")])
        with open(log, encoding="utf-8") as f:
            seen = f.read().splitlines()
        self.assertEqual(seen, ["argv: agents --json", f"pwd: {os.path.realpath(home)}"])

    def test_a_failing_command_says_why_in_fixed_words(self):
        leaky = "#!/bin/sh\necho 'kumquat sk-ant-example /Users/someone/project'\n"
        cases = {"exit 3": (leaky + "exit 3\n", "claude agents exited with code 3"),
                 "not json": (leaky, "claude agents did not return JSON")}
        for name, (script, error) in cases.items():
            with self.subTest(name):
                claude = executable(os.path.join(self.tmp.name, f"claude-{name.replace(' ', '-')}"), script)
                self.assertEqual(read_claude(FleetConfig(claude_command=claude), timeout=10).error, error)
        missing = FleetConfig(claude_command=os.path.join(self.tmp.name, "no-claude"))
        self.assertEqual(read_claude(missing).error, "the claude command was not found (fleet.claude_command)")


class HerdrAdapterTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo, _, _ = make_repos(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_states_words_and_keys_of_its_panes(self):
        # working runs, blocked waits on the captain, done is done, idle is paused.
        read = parse_snapshot(herdr_answer([
            herdr_agent(self.repo, "blocked"),
            herdr_agent(self.repo, "working", "codex", CODEX, pane="w3:p4"),
            herdr_agent(self.repo, "done", "opencode", None, pane="w4:p1"),
            herdr_agent(self.repo, "idle", "superagent", None, pane="w4:p2"),
            herdr_agent(self.repo, "unknown", "claude", OTHER, pane="w4:p3")]), NOW)
        self.assertIsNone(read.error)
        self.assertEqual([(i.id, i.state, i.harness_text, i.session) for i in read.items], [
            (SESSION, "needs_captain", "Claude Code in Herdr", f"claude:{SESSION}"),
            (CODEX, "running", "Codex in Herdr", f"codex:{CODEX}"),
            ("herdr-w4-p1", "done", "OpenCode in Herdr", None),       # no session id: its pane
            ("herdr-w4-p2", "paused", "an agent in Herdr", None),     # an agent not in the list
            (OTHER, None, "Claude Code in Herdr", f"claude:{OTHER}")])
        self.assertEqual(read.items[4].reason, UNKNOWN_STATE)
        self.assertEqual({i.projects for i in read.items}, {("lighthouse",)})
        self.assertTrue({SESSION, CODEX, "herdr-w4-p1"} <= read.ids)

    def test_an_error_answer_or_another_shape_is_an_error(self):
        error = {"id": "cli:api:snapshot", "error": {"code": "not_running", "message": "kumquat"}}
        self.assertEqual(parse_snapshot(error, NOW).error, "Herdr did not return its state")
        self.assertEqual(parse_snapshot({"result": {"panes": []}}, NOW).error,
                         "Herdr's answer does not have the expected form")

    def test_a_herdr_that_does_not_answer_says_so(self):
        herdr = executable(os.path.join(self.tmp.name, "herdr"), "#!/bin/sh\necho 'kumquat socket'\nexit 2\n")
        self.assertEqual(read_herdr(FleetConfig(herdr_command=herdr), timeout=10).error,
                         "Herdr does not answer (herdr exited with code 2)")


class LooseFeedTest(unittest.TestCase):
    """How loose sessions reach the feed."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo, self.linked, self.secret = make_repos(self.tmp.name)
        self.cwd = os.path.join(self.repo, "overlay")

    def tearDown(self):
        self.tmp.cleanup()

    def feed(self, reads, rules=RULES, now=NOW, clock=None):
        return build_feed(reads, parse_rules(rules, "/x/rules.conf"), SALT, now=now, clock=clock)

    def test_the_same_session_in_herdr_and_claude_code_is_one_note(self):
        claude = parse_agents([claude_session(self.cwd, "waiting", waitingFor="dialog")], NOW)
        herdr = parse_snapshot(herdr_answer([herdr_agent(self.cwd, "blocked")]), NOW)
        result = self.feed([claude, herdr])
        self.assertEqual(len(result.feed["notes"]), 1)
        note = result.feed["notes"][0]
        self.assertEqual({k: note[k] for k in ("harness", "kind", "state", "project", "who", "label", "label_from",
                                               "started")},
                         {"harness": "herdr", "kind": "session", "state": "needs_captain", "project": "Lighthouse",
                          "who": "Lighthouse", "label": "Claude Code in Herdr", "label_from": "harness",
                          "started": iso_utc(NOW - 1500)})  # Herdr gives no start: Claude Code's
        self.assertEqual(result.feed["summary"]["needs_captain"], 1)
        self.assertEqual(sum(result.feed["summary"].values()), 1)
        self.assertEqual(sorted(d.reason for d in result.decisions), sorted([PUBLISHED, SAME_SESSION]))
        self.assertEqual(result.feed["sources"], ["herdr"])

    def test_a_loose_session_publishes_only_project_and_state(self):
        claude = parse_agents([claude_session(os.path.join(self.linked, "scripts"), "busy")], NOW)
        note = self.feed([claude]).feed["notes"][0]
        self.assertEqual((note["project"], note["label"], note["label_from"], note["state"]),
                         ("Lighthouse", "Claude Code", "harness", "running"))
        published = json.dumps(self.feed([claude]).feed, ensure_ascii=False)
        for private in (SESSION, "kumquat", "4c1d2e3f", "scripts", self.tmp.name, "48213"):
            self.assertNotIn(private, published)

    def test_an_approved_label_is_the_only_title_a_loose_session_gets(self):
        herdr = parse_snapshot(herdr_answer([herdr_agent(self.cwd, "working")]), NOW)
        note = self.feed([herdr], RULES + f'label {SESSION} "notes that update themselves"\n').feed["notes"][0]
        self.assertEqual((note["label"], note["label_from"]), ("notes that update themselves", "label"))

    def test_a_project_not_allowed_only_counts_and_hides_its_name_everywhere(self):
        claude = parse_agents([claude_session(self.secret, "busy")], NOW)
        result = self.feed([parse_board(board([board_task("LIGH-31", "Lighthouse: port guanabana to the ticker")])),
                            claude])
        self.assertEqual(result.feed["summary"]["running"], 2)
        self.assertEqual([d.reason for d in result.decisions if d.source == "Claude Code"], [PRIVATE_PROJECT])
        self.assertNotIn("guanabana", json.dumps(result.feed, ensure_ascii=False))
        task_note, = result.feed["notes"]
        self.assertIsNone(task_note["label"])  # its title names the private project: no title at all

    def test_a_session_inside_an_orchestrators_task_worktree_is_that_task(self):
        # A loose session inside an orchestrator's task worktree is not counted twice.
        worktree = os.path.join(self.tmp.name, "firstmate", "worktrees", "lh-kumquat")
        os.makedirs(worktree)
        snapshot = {"schema": "fm-fleet-snapshot.v1", "generated": iso_utc(NOW), "tasks": [{
            "id": "lh-kumquat-ticker", "kind": "ship", "project": "/x/projects/lighthouse",
            "spawn_gen": f"s{int(NOW) - 1500}.1.2", "paths": {"worktree": {"path": worktree},
                                                             "status_log": {"last_event": {"age_seconds": 400}}},
            "current_state": {"state": "working", "source": "pane", "freshness": "fresh"},
            "hints": {"pending_decision": False, "blocked_event": False}}]}
        firstmate = parse_fleet(FleetRead(snapshot), now=NOW)
        in_infinitary = os.path.expanduser("~/Library/Application Support/infinitary/work/worktrees/9a8b7c6d")
        claude = parse_agents([claude_session(os.path.join(worktree, "src"), "busy"),
                               claude_session(in_infinitary, "busy", OTHER),
                               claude_session(self.cwd, "idle", "a0000009")], NOW)
        for infinitary in (parse_board(board([])),
                           SourceRead("infinitary", error="Infinitary is not open or does not answer",
                                      covers=WORKTREES)):
            with self.subTest(infinitary_read=infinitary.error is None):
                result = self.feed([firstmate, infinitary, claude])
                reasons = {d.task_id: d.reason for d in result.decisions}
                self.assertEqual((reasons[SESSION], reasons[OTHER], reasons["a0000009"]),
                                 (TASK_WORK, TASK_WORK, PUBLISHED))
                self.assertEqual(result.feed["summary"]["running"], 1)   # the Firstmate task, once
                self.assertEqual(result.feed["summary"]["paused"], 1)    # the session outside any task

    def test_done_shows_ten_minutes_and_idle_thirty_from_when_the_watcher_saw_it(self):
        # Herdr gives no times, so the watcher stamps each state when it first sees it.
        clock = StateClock()

        def at(t, done_status, idle_status="idle"):
            herdr = parse_snapshot(herdr_answer([herdr_agent(self.cwd, done_status),
                                                 herdr_agent(self.cwd, idle_status, "codex", CODEX, "w3:p4")]), t)
            return {d.task_id: d.reason for d in self.feed([herdr], now=t, clock=clock).decisions}

        self.assertEqual(at(NOW, "done"), {SESSION: PUBLISHED, CODEX: PUBLISHED})
        self.assertEqual(at(NOW + 600, "done"), {SESSION: PUBLISHED, CODEX: PUBLISHED})
        self.assertEqual(at(NOW + 601, "done"), {SESSION: DONE_OLD, CODEX: PUBLISHED})
        self.assertEqual(at(NOW + 1800, "done"), {SESSION: DONE_OLD, CODEX: PUBLISHED})
        self.assertEqual(at(NOW + 1801, "done"), {SESSION: DONE_OLD, CODEX: IDLE_OLD})
        self.assertEqual(at(NOW + 1900, "working", "working")[CODEX], PUBLISHED)
        self.assertEqual(at(NOW + 1901, "done", "idle"), {SESSION: PUBLISHED, CODEX: PUBLISHED})  # stamped again
        note = next(n for n in self.feed([parse_snapshot(herdr_answer([herdr_agent(self.cwd, "done")]), NOW + 2000)],
                                         now=NOW + 2000, clock=clock).feed["notes"])
        self.assertEqual(note["changed"], iso_utc(NOW + 1901))

    def test_a_harness_that_could_not_be_read_keeps_its_sessions_stamps(self):
        # A missed Herdr read is no change, so its done and idle sessions do not come back as
        # just done or just idle.
        clock = StateClock()
        other = parse_agents([claude_session(self.cwd, "busy", OTHER)], NOW)  # keeps the feed buildable

        def at(t, herdr):
            return {d.task_id: d.reason for d in self.feed([herdr, other], now=t, clock=clock).decisions}

        def panes(t):
            return parse_snapshot(herdr_answer([herdr_agent(self.cwd, "done"),
                                                herdr_agent(self.cwd, "idle", "codex", CODEX, "w3:p4")]), t)

        self.assertEqual(at(NOW, panes(NOW))[SESSION], PUBLISHED)
        missed = at(NOW + 300, SourceRead("herdr", error="Herdr does not answer (herdr exited with code 2)"))
        self.assertNotIn(SESSION, missed)
        self.assertEqual(at(NOW + 601, panes(NOW + 601)), {SESSION: DONE_OLD, CODEX: PUBLISHED, OTHER: PUBLISHED})
        self.assertEqual(at(NOW + 1801, panes(NOW + 1801))[CODEX], IDLE_OLD)


class SourcesTest(unittest.TestCase):
    """Which harnesses are read, and what happens when one cannot be."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo, _, _ = make_repos(self.tmp.name)
        self.herdr = parse_snapshot(herdr_answer([herdr_agent(self.repo, "blocked")]), NOW)

    def tearDown(self):
        self.tmp.cleanup()

    def test_auto_reads_the_harnesses_found_and_a_list_reads_those(self):
        found = executable(os.path.join(self.tmp.name, "tool"), "#!/bin/sh\nexit 0\n")
        home = os.path.join(self.tmp.name, "firstmate")
        nowhere = os.path.join(self.tmp.name, "nowhere")
        os.makedirs(home)
        fleet = FleetConfig(sources=["auto"], infinitary_command=found, firstmate_home=home,
                            claude_command=nowhere, herdr_command=found)
        self.assertEqual(selected(fleet), (["infinitary", "herdr"], True))
        os.makedirs(os.path.join(home, "bin"))
        executable(os.path.join(home, "bin", "fm-fleet-snapshot.sh"), "#!/bin/sh\nexit 0\n")
        self.assertEqual(selected(fleet), (["infinitary", "firstmate", "herdr"], True))
        listed = FleetConfig(sources=["herdr", "claude"], claude_command=nowhere, herdr_command=nowhere)
        self.assertEqual(selected(listed), (["claude", "herdr"], False))  # read even if not found: it says why
        self.assertEqual(read_firstmate(FleetConfig(sources=["firstmate"])).error, "fleet.firstmate_home is not set")

    def test_a_failing_harness_never_hides_the_others(self):
        def broken(fleet, timeout, should_stop):
            raise RuntimeError("kumquat /Users/someone")

        readers = {"infinitary": broken,
                   "claude": lambda *a: SourceRead("herdr", generated=NOW),     # answers for another harness
                   "herdr": lambda *a: self.herdr}
        reads = read_sources(FleetConfig(sources=["infinitary", "claude", "herdr"]), timeout=5, readers=readers)
        self.assertEqual([(r.harness, r.error) for r in reads], [
            ("infinitary", "unexpected failure while reading it (RuntimeError)"),
            ("claude", "its read does not have the expected form"), ("herdr", None)])

        tmp = self.tmp.name
        store = NoteStore(os.path.join(tmp, "public"), os.path.join(tmp, "config", "rules.conf"),
                          os.path.join(tmp, "state"))
        os.makedirs(os.path.dirname(store.rules_path))
        with open(store.rules_path, "w", encoding="utf-8") as f:
            f.write(RULES)
        fresh = parse_snapshot(herdr_answer([herdr_agent(self.repo, "blocked")]), time.time())
        line = refresh_feed(store, FleetConfig(), read=lambda *a, **k: [reads[0], reads[1], fresh])
        self.assertIn("sources: Herdr (unread: Infinitary, Claude Code)", line)
        self.assertIn("header: HERDR · 1 session · 1 waiting", line)
        with open(store.feed_path, encoding="utf-8") as f:
            self.assertEqual([n["harness"] for n in json.load(f)["notes"]], ["herdr"])

    def test_a_reading_without_a_valid_time_is_left_out_alone(self):
        undated = parse_board(dict(board([board_task("LIGH-1")]), at=None))
        future = parse_snapshot(herdr_answer([herdr_agent(self.repo, "working")]), NOW + 3600)
        claude = parse_agents([claude_session(self.repo, "busy", OTHER)], NOW)
        result = build_feed([undated, future, claude], parse_rules(RULES, "/x/rules.conf"), SALT, now=NOW)
        self.assertEqual([(r.harness, r.error) for r in result.unread],
                         [("infinitary", "it has no valid reading time"), ("herdr", "it has no valid reading time")])
        self.assertEqual(result.feed["sources"], ["claude"])
        self.assertEqual(result.feed["generated"], iso_utc(NOW))

    def test_the_header_names_the_harnesses(self):
        summary = {"running": 1, "validating": 0, "needs_captain": 1, "problem": 0, "paused": 0, "done_recent": 0}
        self.assertEqual(header_text(summary, ["claude"]), "CLAUDE CODE · 2 sessions · 1 waiting")
        self.assertEqual(header_text(summary, ["firstmate"]), "FIRSTMATE · 2 crewmates · 1 waiting")
        self.assertEqual(header_text(summary, ["infinitary", "herdr"]), "AGENTS · 2 at work · 1 waiting")
        task = {"project": "Lighthouse", "who": "Lighthouse", "label": "live notes", "label_from": "title",
                "state": "running", "harness": "infinitary"}
        pane = {"project": "Lighthouse", "who": "Lighthouse", "label": "Codex in Herdr", "label_from": "harness",
                "state": "running", "harness": "herdr"}
        self.assertEqual(note_text(task, ["infinitary", "herdr"]), ("Lighthouse · live notes", "running · Infinitary"))
        self.assertEqual(note_text(pane, ["infinitary", "herdr"]), ("Lighthouse · Codex in Herdr", "running"))
        self.assertEqual(note_text(task, ["infinitary"]), ("Lighthouse · live notes", "running"))


if __name__ == "__main__":
    unittest.main()
