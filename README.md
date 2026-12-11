# fleetnotes

Sticky notes for your live stream, and an optional ticker of what your coding agents are doing (in Infinitary, [Firstmate](https://github.com/kunchenguid/firstmate), Claude Code or Herdr), filtered so that only what you approved ever reaches the screen.

![The fleetnotes ticker: two captain's notes, then fleet notes for tasks that are waiting on the captain, done and validating](docs/demo.gif)

<sub>The demo uses made-up notes and projects.</sub>

fleetnotes draws a strip of sticky notes in your streaming software (any app with a browser source, such as OBS) that scrolls like a TV news ticker, or, with another [theme](#themes), looks like a sports or a markets newscast. It has two parts:

- **Captain's notes.** Short notes you type in a terminal: one pinned note ("Today: building the sync engine") and one temporary note ("Back in 5"). They need nothing else.
- **Fleet notes (optional).** If you run coding agents, the strip also shows who is doing what, such as "Lighthouse · the chat bot answers questions — validating · CI", with an anonymous header like "FIRSTMATE · 7 crewmates · 1 waiting" or "AGENTS · 9 at work · 1 waiting". Nothing about a project is shown until you allow that project, and every text passes a blocklist first.

It is a small Python tool with no dependencies, for macOS and Linux.

## Quick start

You need Python 3.11 or newer.

```sh
pipx install git+https://github.com/mikeastwoody/fleetnotes
fleetnotes serve        # keep this running; it prints the overlay's address
```

Then, in another terminal:

```sh
fleetnotes pin "Today: building the sync engine"
```

In OBS, add a **Browser** source:

- URL: `http://127.0.0.1:8765/`
- Width `968`, height `132`
- Tick **Shutdown source when not visible**

The note appears within five seconds. To change the scrolling speed, add `?speed=120` to the URL (20 to 240 pixels per second; the default is 60, and 70 for the markets tape).

To show the overlay in Spanish, add `?lang=es` (with a speed too: `?speed=120&lang=es`). The phrases, the header and the ages change, for example "El secondmate de Driftwood · Slack integration — espera al capitán · 4 min", "Lighthouse · Codex en Herdr — en marcha" and "AGENTES · 9 en marcha · 1 espera". Your notes and the task labels are shown as you wrote them. Without the parameter, or with any other value, the overlay is in English.

## Themes

Three designs for the same notes, in the same 968×132 browser source:

```sh
fleetnotes theme            # the themes, the chosen one marked with *
fleetnotes theme sports     # an open overlay changes within 5 s; OBS needs no change
```

| Theme | What it looks like |
|---|---|
| `notes` | The sticky notes in one continuous ticker. The default. |
| `sports` | A sports newscast: one note at a time, with its state on a slanted block, the fleet's counts as a scoreboard and a bar that fills while the note is up. A note just done comes in behind a "DONE!" banner. |
| `markets` | A markets newscast: a headline turns through your notes and what is waiting, stuck or done (every note when nothing is), a tape below carries them all, with the local time at the right. |

To give one browser source its own theme, whatever you choose in the terminal, add `?theme=sports` to its URL.

A theme only changes how the notes look. What reaches the screen is decided the same way in all three: a note you remove, a project you deny or `fleetnotes off` leaves at the overlay's next read, and a sentence too wide for its place scrolls to its end before it leaves. A theme is a folder of style, art and fonts in [`fleetnotes/overlay/themes`](fleetnotes/overlay/themes), never code. The backgrounds behind the sentences of `sports` and `markets` are pictures generated with Higgsfield, darkened so the words over them stay readable.

## Captain's notes

```sh
fleetnotes add "Chat: what is a crewmate?"     # temporary, 30 minutes
fleetnotes add "Long break at 18:00" --for 2h  # 30m, 2h, 1h30m (up to 12 h)
fleetnotes pin "Today: notes that update themselves"
fleetnotes list                                # what is stored and what is shown
fleetnotes rm 2                                # remove note 2 of the list
fleetnotes clear                               # remove every note
fleetnotes off                                 # panic switch: the overlay draws nothing
fleetnotes on
```

The overlay shows the newest pinned note and the newest temporary note. A note can be up to 90 characters long, and an emoji counts as 2. A new pinned note replaces the previous one.

Every note is checked before it is written. A note is refused if it mentions credentials, money (prices, invoices, revenue), clients, file paths, email addresses or links, or if it contains one of your own blocked phrases. The error names the rule that matched and never repeats your text, because your terminal may be on stream.

## Fleet notes (optional)

fleetnotes reads your coding agents through one adapter per agent harness, each only with that harness's own read-only command. It never opens a harness's data or state folders and never writes anything there.

| Harness | What fleetnotes runs | What each note is |
|---|---|---|
| Infinitary | `infinitary-axi api inf:tasks:board --json` | A work task or question |
| [Firstmate](https://github.com/kunchenguid/firstmate) | `bin/fm-fleet-snapshot.sh --json` in your Firstmate home | A ship or scout task |
| Claude Code | `claude agents --json` | A session |
| Herdr | `herdr api snapshot` | An agent in a pane |

By default (`sources = ["auto"]`) fleetnotes reads every harness it finds on this computer: `infinitary-axi`, `claude` and `herdr` on your `PATH` or in their usual folders, and Firstmate once `firstmate_home` is set. To choose, list them in the config (see [Configuration](#configuration)):

```toml
[fleet]
sources = ["firstmate", "claude"]
firstmate_home = "~/firstmate"
```

1. Allow the projects you are happy to show, each under a public name of up to 16 characters:

   ```sh
   fleetnotes fleet allow lighthouse "Lighthouse"
   ```

   A project is named by its repository folder (Firstmate's project folder, or the git repository a Claude Code or Herdr session works in; a linked worktree counts as its repository), or for Infinitary by its repository, its key, or its name when that has no spaces.

2. Preview what would be published. This writes nothing:

   ```sh
   fleetnotes fleet plan
   ```

3. Keep the feed fresh while you stream:

   ```sh
   fleetnotes fleet watch      # until Ctrl-C; removes the feed when it stops
   ```

A harness that cannot be read is left out and named in the log, and the others keep showing. If none can be read, the last feed stays and the overlay hides it after 180 seconds.

Each fleet note says who is working and on what. "Who" is the project's public name, "Secondmate of <project>" for work in a Firstmate secondmate's home, or "<machine>: <project>" for a machine listed in `[[fleet.remotes]]`. "What" is the label you approved for that task or session (`fleetnotes fleet label <id> "what it does"`, with the id `fleet plan --ids` shows) or, if there is none:

- for a task (Infinitary, Firstmate), its title after cleaning; when nothing public is left of the title, the note reads "a crewmate at work";
- for a session (Claude Code, Herdr), the fixed words of its harness: "Claude Code", "Codex in Herdr", "an agent in Herdr". A session's prompt, name, terminal title and transcript never reach the feed.

The states follow each harness's own: waiting on you (a decision, a question, a permission prompt), stuck, validating, running, paused or done. A done note shows for 10 minutes, and a session at rest shows as paused for 30 minutes; then they are neither shown nor counted. Queued, closed and dropped work is not counted. The same agent session seen by two harnesses is one note, and a session working inside an Infinitary or Firstmate task's worktree is that task's work, so it is not counted twice.

The header names the harness when there is only one ("INFINITARY · 3 crewmates", "CLAUDE CODE · 2 sessions"). With several, it reads "AGENTS · 9 at work", and each note names its harness after its state, unless its words already do.

Some notes on each harness:

- **Infinitary** answers only while it is open and its Infinitary command switch (Settings, Integrations) is on. It refuses the command when one of its own tasks runs it, so start `fleet watch` from your own terminal. `fleet.infinitary_command` points at `infinitary-axi` if it is neither on your `PATH` nor inside `Infinitary.app`.
- **Firstmate** is read through its own read-only view, also for each local secondmate home and each machine in `[[fleet.remotes]]`.
- **Claude Code** is read on the default profile (without `CLAUDE_CONFIG_DIR`), so a watcher started inside a Claude Code session still sees your own sessions. Sessions of tools that keep their own profile do not appear.
- **Herdr** gives no times: the watcher notes when it first saw each state.

### What the public filter does

The fleet feed is **closed by default**:

- Without an allowed project, nothing is published. A broken rules file, or `fleetnotes off`, also publishes nothing.
- Tasks and sessions of projects you have not allowed only add to the anonymous counts in the header.
- Titles lose asides in brackets, ticket numbers, hashes, task and session ids, paths, file names, domains, IP addresses, links and email addresses, and are cut at a word boundary. A title that still matches a blocked word, or names a project you have not allowed, is dropped whole: a title is shown complete or not at all.
- A label or name that contains any task or session id is never shown.
- Task and session ids are replaced by an opaque key (an HMAC with a local salt). Backlog notes, status messages, prompts, folders, computer names, pull requests and ssh hosts are used only to decide; they are never copied into the feed.
- `deny` and `unlabel` reach the screen at the overlay's next read. `allow` and `label` wait for the next refresh, which checks them against every task and session id first.

The rules live in a private file (by default `~/.config/fleetnotes/rules.conf`, mode 600). The commands above edit it for you; see [`examples/rules.example.conf`](examples/rules.example.conf) for its format. `fleetnotes fleet plan --ids` adds the task and session ids to the preview so you can label them. It refuses while `FLEETNOTES_ON_AIR=1` is set, so export that variable in the terminal you stream from.

### Other machines

To include a Firstmate home on another computer, add it to the config. fleetnotes runs that machine's read-only view over ssh in batch mode, so it never prompts for a password, and it gives up after `snapshot_timeout`. A machine that does not answer is left out and counted in the log. The other machine needs key-based ssh access, `/bin/sh` and `perl`, which macOS and most Linux systems include.

```toml
[[fleet.remotes]]
name = "Studio Mac"            # public
host = "studio"                # ssh destination or ~/.ssh/config alias
home = "/Users/you/firstmate"
```

## Configuration

Everything works without a config file: the captain's notes use the defaults below, and the fleet feed publishes nothing until you allow a project. Then it reads the harnesses it finds. To change something, copy [`examples/config.example.toml`](examples/config.example.toml) to `~/.config/fleetnotes/config.toml`, or point `FLEETNOTES_CONFIG` or `--config` at another file.

| Key | Default | What it is |
|---|---|---|
| `output_dir` | `~/.local/share/fleetnotes/public` | The public JSON files the overlay reads |
| `state_dir` | `~/.local/state/fleetnotes` | Private files: lock, salt, the `off` switch |
| `rules_file` | `rules.conf` next to the config | Private fleet rules |
| `blocked_phrases` | none | Extra phrases no public text may contain |
| `serve.host`, `serve.port` | `127.0.0.1`, `8765` | Where `fleetnotes serve` listens |
| `fleet.sources` | `["auto"]` | The harnesses to read: `["auto"]` (those found) or a list of `"infinitary"`, `"firstmate"`, `"claude"`, `"herdr"` |
| `fleet.infinitary_command` | empty (found) | Path of `infinitary-axi` |
| `fleet.firstmate_home` | empty (not read) | Your Firstmate home |
| `fleet.claude_command` | empty (found) | Path of `claude` |
| `fleet.herdr_command` | empty (found) | Path of `herdr` |
| `fleet.refresh_seconds` | `60` | 5 to 90 |
| `fleet.snapshot_timeout` | `45` | 5 to 60 |
| `fleet.remotes` | none | Up to 4 other machines' Firstmate homes |

`XDG_CONFIG_HOME`, `XDG_DATA_HOME` and `XDG_STATE_HOME` are respected. fleetnotes needs no secrets, so none go in this file.

## Safety notes

- `fleetnotes serve` listens on `127.0.0.1` and answers only the overlay, its three JSON files and the files of its themes. It never serves the rest of any folder.
- The overlay inserts every text as plain text, never as HTML, and accepts only the fields of its [file contracts](docs/contracts.md).
- The CLI shows your home folder as `~`, and the watcher's log has counts, harness names and rule names only, never titles, labels or ids.
- The overlay loads the Space Grotesk and JetBrains Mono fonts of the `notes` theme from Google Fonts. Without a network connection it falls back to system fonts. The `sports` and `markets` themes ship their own fonts (Barlow Condensed and IBM Plex, under the SIL Open Font License).
- Your streaming software shows whatever is in `output_dir`. Do not point it at a folder that holds anything else.

## Using it from your own tools

fleetnotes is also a library. A streaming toolkit that knows when the stream is live can pass that to the CLI, so that `fleet watch` stops with the stream and `fleet plan --ids` refuses while it is live:

```python
from fleetnotes.cli import main

main(["fleet", "watch"], should_stop=lambda: not stream_is_live(), on_air=stream_is_live)
```

`fleetnotes.notes.NoteStore` and `fleetnotes.fleet.build_feed` are the pieces underneath. The JSON files are documented in [docs/contracts.md](docs/contracts.md).

## Development

```sh
git clone https://github.com/mikeastwoody/fleetnotes
cd fleetnotes
python3 -m unittest discover -s tests -t . -v
```

The overlay tests need Chrome or Chromium and are skipped without one (set `CHROME_BIN` to point at it). See [CONTRIBUTING.md](CONTRIBUTING.md).

## Status

This is a personal project, shared as is. It comes with no support and no response times. Issues are welcome. Please report security problems privately, as described in [SECURITY.md](SECURITY.md).

fleetnotes is not affiliated with Infinitary, Firstmate, Claude Code or Herdr. It only runs their own read-only commands.

## License

[MIT](LICENSE). The license covers the code. It does not grant any right to the author's name, brand or logos. The fonts in the themes keep their own license, the `OFL.txt` beside them.
