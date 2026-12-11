"""The overlay's themes: the folders in ``overlay/themes`` and the chosen one.

A theme is style, art and fonts, never code: its ``manifest.json`` only names
one of the overlay's own movements and a few values for it. ``fleetnotes
theme <id>`` writes the choice to ``theme.json`` in the output folder, which
an open overlay reads with the notes.
"""

from __future__ import annotations

import json
import os
import re

from fleetnotes.fileio import read_json, write_public_json

THEMES_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "overlay", "themes")
THEME_FILENAME = "theme.json"
THEME_SCHEMA = "fleetnotes-theme.v1"
DEFAULT_THEME = "notes"

CONTENT_TYPES = {
    ".json": "application/json",
    ".css": "text/css; charset=utf-8",
    ".woff2": "font/woff2",
    ".svg": "image/svg+xml",
    ".webp": "image/webp",
    ".txt": "text/plain; charset=utf-8",
}
"""What a theme folder may serve, by extension; nothing a browser runs."""

_ID_RE = re.compile(r"[a-z][a-z0-9-]{0,31}")
_NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")


def theme_ids() -> list[str]:
    """The packaged themes, the default first."""
    found = [name for name in os.listdir(THEMES_DIR)
             if _ID_RE.fullmatch(name) and os.path.isfile(os.path.join(THEMES_DIR, name, "manifest.json"))]
    return sorted(found, key=lambda name: (name != DEFAULT_THEME, name))


def describe(theme: str) -> str:
    """The one line a theme's manifest says about itself."""
    with open(os.path.join(THEMES_DIR, theme, "manifest.json"), encoding="utf-8") as f:
        return json.load(f)["name"]


def theme_files() -> dict[str, tuple[str, str]]:
    """Every file of every theme: URL path -> (file, content type).

    The server's closed list: a theme's manifest and style, and what is in its
    ``art`` and ``fonts`` folders.
    """
    files = {}
    for theme in theme_ids():
        root = os.path.join(THEMES_DIR, theme)
        names = ["manifest.json", "theme.css"]
        for folder in ("art", "fonts"):
            if os.path.isdir(os.path.join(root, folder)):
                names += [f"{folder}/{name}" for name in os.listdir(os.path.join(root, folder))
                          if _NAME_RE.fullmatch(name)]
        for name in names:
            path = os.path.join(root, name)
            kind = CONTENT_TYPES.get(os.path.splitext(name)[1])
            if kind and os.path.isfile(path):
                files[f"/themes/{theme}/{name}"] = (path, kind)
    return files


def current_theme(output_dir: str) -> str:
    """The theme the overlay draws unless its URL says otherwise: the default
    when none is chosen, the file cannot be read or it names no packaged one."""
    data = read_json(os.path.join(output_dir, THEME_FILENAME))
    if data and data.get("schema") == THEME_SCHEMA and data.get("theme") in theme_ids():
        return data["theme"]
    return DEFAULT_THEME


def choose_theme(output_dir: str, theme: str) -> None:
    """Write the choice; ``ValueError`` for a theme that is not packaged."""
    if theme not in theme_ids():
        raise ValueError("unknown theme")
    write_public_json(os.path.join(output_dir, THEME_FILENAME), {"schema": THEME_SCHEMA, "theme": theme})
