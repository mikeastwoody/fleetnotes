# Security policy

## Reporting a problem

Please report security problems privately, through GitHub's **Report a vulnerability** button on the repository's Security tab. Do not open a public issue for them.

This is a personal project: there is no response-time commitment, but private reports are read first.

## What counts

fleetnotes exists to keep private text off a live stream, so these are security problems:

- Text that reaches `notes.json` or `fleet.json` without passing the rules: a task or session id, a title or label of a project that is not allowed, a blocked word, a path, an email address or a link, or anything of a Claude Code or Herdr session beyond its allowed project, its state and its harness's fixed words.
- `fleetnotes serve` answering anything other than the overlay, its three JSON files and its themes' files, or listening beyond the configured address.
- Script or HTML injection into the overlay.
- Command injection through the config, the rules file or a remote machine's settings, including the ssh command line, or fleetnotes running anything but each harness's read-only command.
- The CLI or the watcher's log printing task or session ids, titles, labels or blocked text (`fleet plan --ids` prints ids on purpose).

Not in scope: what you choose to allow or label yourself, your streaming software, the agent harnesses themselves (Infinitary, Firstmate, Claude Code, Herdr), and the fonts the overlay loads from Google Fonts.

## Supported versions

Only the latest release gets fixes.
