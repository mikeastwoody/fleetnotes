# Changelog

## 0.4.0 — unreleased

- Themes: `fleetnotes theme` lists them and `fleetnotes theme <id>` picks one; an open overlay changes within 5 s, and `?theme=<id>` in a browser source's URL wins over the command. `notes`, the default, is the sticky-note ticker, unchanged.
- `sports`: a sports newscast that turns one note at a time, with the state, the fleet's counts and a banner for a note just done.
- `markets`: a markets newscast with a headline above, a tape of every note below and the local time.
- `sports` and `markets` draw a background picture behind the sentence (a night stadium, a blue chart panel), generated with Higgsfield.
- In all themes the same notes reach the screen as before, and no sentence is cut.
- New `theme.json` (`fleetnotes-theme.v1`) in the output folder; `fleetnotes serve` also answers it and the packaged themes' files. See [docs/contracts.md](docs/contracts.md).

## 0.3.0 — unreleased

- The fleet feed reads four agent harnesses, one adapter each, all with their own read-only commands: Infinitary (`infinitary-axi api inf:tasks:board --json`), Firstmate (as before), Claude Code (`claude agents --json`) and Herdr (`herdr api snapshot`). The same rules file and public filter apply to all of them.
- A Claude Code session or an agent in Herdr shows only its project (the git repository it works in, when allowed) and its state, with "Claude Code" or "Codex in Herdr" as its words unless you label it. The same session in both is one note, and a session inside an Infinitary or Firstmate task's worktree counts as that task.
- A harness that cannot be read drops out alone and is named in the log; the others keep showing.
- With several harnesses the header reads "AGENTS · 9 at work" and each note names its harness; with one, it names that harness ("CLAUDE CODE · 2 sessions"). The overlay speaks these in Spanish too ("AGENTES · 9 en marcha", "Codex en Herdr").
- `fleet plan` lists the harnesses it read and why any was not read.
- Firstmate's times from a remote machine are now shifted onto the main view's clock.

Breaking changes:

- `fleet.json` is now `fleetnotes-feed.v2`, with `sources`, a per-note `harness`, the `session` kind and `label_from: "harness"`. The overlay still draws a v1 feed; `validate_feed` and older overlays reject the other version. See [docs/contracts.md](docs/contracts.md).
- New `[fleet]` keys `sources` (default `["auto"]`: every harness found), `infinitary_command`, `claude_command` and `herdr_command`. An empty `firstmate_home` now only leaves Firstmate out; it no longer turns the feed off, and `FleetConfig.enabled` is gone.
- `fleetnotes.fleet.build_feed` takes a list of harness reads (`fleetnotes.harness.read_sources`) instead of one Firstmate snapshot, and Firstmate's reader moved to `fleetnotes.harness.firstmate`.

## 0.2.0 — unreleased

- The overlay speaks Spanish with `?lang=es`: the state phrases, the steps, the header ("7 crewmates · 1 espera"), the ages ("ahora", "hace 5 min"), the captain's note, "un crewmate en marcha" and "El secondmate de <project>". Without the parameter, or with any other value, the overlay is the same as in 0.1.0.
- `fleetnotes-feed.v1` is unchanged. The overlay translates the feed's fixed `"Secondmate of <project>"` form itself, so 0.1.0 readers and writers keep working; [docs/contracts.md](docs/contracts.md) now says the form is fixed.

## 0.1.0 — unreleased

First public version.

- Captain's notes: `add`, `pin`, `list`, `rm`, `clear`, `off`, `on`, with a built-in blocklist and your own blocked phrases.
- `fleetnotes serve`: the overlay and its two JSON files on 127.0.0.1.
- Optional Firstmate feed: `fleet allow|deny|label|unlabel|plan|watch`, closed by default, with secondmate homes and remote machines over ssh.
- File contracts `fleetnotes-notes.v1` and `fleetnotes-feed.v1`.
