# File contracts

The overlay reads three JSON files from the output folder every 5 seconds. All are public by design: anything in them may appear on stream. Writers must use an atomic replace (write a temp file, then rename), as fleetnotes does.

A reader must ignore a file whose `schema` it does not know. The overlay fails closed: an unreadable `notes.json` hides everything, and an unreadable, foreign or stale `fleet.json` hides the fleet notes. A missing or unreadable `theme.json` draws the `notes` theme.

## `notes.json` — `fleetnotes-notes.v1`

The captain's notes, written by `fleetnotes add`, `pin`, `rm`, `clear`, `off` and `on`.

```json
{
  "schema": "fleetnotes-notes.v1",
  "updated": "2026-11-04T12:39:50Z",
  "off": false,
  "notes": [
    {"key": "a1b2c3", "text": "Today: notes that update themselves", "pinned": true, "expires": null},
    {"key": "d4e5f6", "text": "Chat: what is a crewmate?", "pinned": false, "expires": "2026-11-04T13:09:50Z"}
  ]
}
```

| Field | Meaning |
|---|---|
| `off` | `true` hides the whole board, fleet included (`fleetnotes off`). |
| `notes[].key` | Opaque id of the note. |
| `notes[].text` | One line, at most 90 wide (an emoji or wide character counts 2). Already checked against the blocklist. |
| `notes[].pinned` | The overlay shows the newest pinned note and the newest temporary one. |
| `notes[].expires` | UTC time when a temporary note stops showing; `null` for no expiry. |

## `theme.json` — `fleetnotes-theme.v1`

The chosen theme, written by `fleetnotes theme <id>`. There is none until you choose one.

```json
{"schema": "fleetnotes-theme.v1", "theme": "sports"}
```

An id that names no theme draws `notes`. A `?theme=` in the overlay's URL wins over this file.

### Theme folders

A theme is `fleetnotes/overlay/themes/<id>/`, with `manifest.json`, `theme.css` and optionally `art/` and `fonts/`. `fleetnotes serve` lists those files when it starts and serves only them, with these types: `.json`, `.css`, `.woff2`, `.svg`, `.webp`, `.txt`. A theme holds no code: its manifest picks one of the overlay's own movements, and the overlay alone decides which notes are drawn.

| Key | Meaning |
|---|---|
| `name` | One line that `fleetnotes theme` prints. |
| `motion` | `crawl` (the continuous ticker), `flip` (one note at a time) or `headline` (a headline above, a tape below). |
| `colors` | Optional: `accent`, `accent-dark`, `accent-light`, each `#rrggbb`; the style sheet reads them as `--accent` and so on. |
| `seconds` | `flip`: how long a note stays, 3 to 10. A longer sentence stays until it has been read to its end. |
| `speed` | `headline`: pixels per second of the tape, 20 to 240. `?speed=` wins over it. |
| `fonts` | The faces to load before the theme shows, as CSS font shorthands such as `700 40px 'FN Barlow'`. |

The `notes` theme is built into the overlay page, so the page draws it without loading anything of its folder.

## `fleet.json` — `fleetnotes-feed.v2`

The public projection of your coding agents, written by `fleetnotes fleet watch`. It is built from each agent harness's own read-only command (Infinitary's `infinitary-axi api inf:tasks:board --json`, Firstmate's `bin/fm-fleet-snapshot.sh --json` with schema `fm-fleet-snapshot.v1`, `claude agents --json` and `herdr api snapshot`, whose formats belong to their makers) and holds only these keys; `fleetnotes.fleet.validate_feed` rejects anything else.

```json
{
  "schema": "fleetnotes-feed.v2",
  "generated": "2026-11-04T12:39:50Z",
  "summary": {"running": 4, "validating": 1, "needs_captain": 1, "problem": 0, "paused": 1, "done_recent": 0},
  "sources": ["firstmate", "herdr"],
  "notes": [
    {"key": "3f9c0a1b7e", "project": "Driftwood", "who": "Secondmate of Driftwood",
     "label": "Slack integration", "label_from": "title", "kind": "ship", "state": "validating",
     "step": "ci", "harness": "firstmate", "started": "2026-11-04T12:22:00Z", "changed": "2026-11-04T12:38:00Z"},
    {"key": "8d21e4f05c", "project": "Lighthouse", "who": "Lighthouse",
     "label": "Codex in Herdr", "label_from": "harness", "kind": "session", "state": "running",
     "harness": "herdr", "started": null, "changed": "2026-11-04T12:31:00Z"}
  ]
}
```

| Field | Meaning |
|---|---|
| `generated` | When the harnesses were read (the oldest reading used). The overlay hides the fleet notes once this is more than 180 s old. |
| `summary` | Anonymous counts of every task and session, including those of projects that are not allowed. |
| `sources` | The harnesses this feed counts, in this order: `infinitary`, `firstmate`, `claude`, `herdr`. A harness that could not be read is not listed. |
| `notes` | At most 10, ordered by state (`needs_captain`, `problem`, `done`, `validating`, `running`, `paused`), newest change first. |
| `key` | HMAC-SHA256 of the task or session id with a local salt, first 10 hex characters. Stable, opaque. |
| `project` | The allowlisted public name (up to 16 characters). |
| `who` | `project`, `"Secondmate of <project>"` or `"<machine>: <project>"`; always ends with `project`. The words `Secondmate of ` are a fixed English form, not display text: a writer must not translate them, and a reader may show them in its own language (see below). |
| `label`, `label_from` | What the task or session does: the approved label (`"label"`), the cleaned task title (`"title"`), the fixed words of a session's harness (`"harness"`: `"Claude Code"`, `"<agent> in Herdr"` such as `"Codex in Herdr"`, or `"an agent in Herdr"`), or `null`/`null` when nothing public is left. Up to 60 characters. |
| `kind` | `ship` (a work task), `scout` (a research task or question) or `session` (a Claude Code session or an agent in Herdr). |
| `state` | `running`, `validating`, `needs_captain`, `problem`, `paused` or `done` (shown for 10 minutes; a session at rest is `paused` for 30 minutes). |
| `step` | Optional: `review`, `test`, `lint`, `docs`, `push`, `pr`, `ci` or `rebase`. |
| `position`, `total` | Optional non-negative integers (a queue position while validating). |
| `harness` | The harness the note comes from; one of `sources`. |
| `started`, `changed` | UTC times of when the task or session started and of its last change, or `null`. |

Task and session ids, backlog text, status messages, prompts, folders, computer names, pull requests, secondmate ids and ssh hosts are read only to decide what to publish; they never appear in this file.

### From `fleetnotes-feed.v1`

0.3.0 writes `fleetnotes-feed.v2`: it adds `sources`, `harness`, the `session` kind and `label_from: "harness"`, which a 0.2.0 reader rejects. The overlay of 0.3.0 still draws a `fleetnotes-feed.v1` feed, as Firstmate's. `validate_feed` accepts only v2.

### Languages

The feed is the same whatever language the overlay shows: its vocabulary (`state`, `step`, `kind`, `harness`) is closed and the overlay turns it into phrases. The harness names (Infinitary, Firstmate, Claude Code, Herdr) and agent names are never translated. With `?lang=es` the overlay shows:

- a `who` that is exactly `"Secondmate of " + project` as `"El secondmate de " + project`. Any other `who`, such as `"<machine>: <project>"` or a project whose public name itself starts with those words, is shown as it is;
- a `label` with `label_from: "harness"` that ends in `" in Herdr"` with `" en Herdr"` instead, and `"an agent in Herdr"` as `"un agente en Herdr"`. Any other label is shown as it is.
