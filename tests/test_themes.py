"""Tests for the overlay's themes (fleetnotes.themes and the "flip" and "headline" movements).

The movements run in headless Chrome on the test clock of tests.test_overlay,
served by the real ``fleetnotes serve`` routes from a temp output folder, so a
test changes the files between two reads of the open page, as the CLI would.

Intent: the ask for several designs a user picks like themes, whose rules for
what text reaches the screen are the ones of the sticky notes: a note that is
retracted, replaced or expired leaves at the next read, "off" draws nothing,
and no sentence is cut.

Run from the repository root:
    python -m unittest discover -s tests -t . -v
"""

import json
import os
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fleetnotes.server import make_server
from fleetnotes.themes import THEMES_DIR, current_theme, theme_ids
from tests.test_overlay import CHROME, NOW, Chrome, ago, fleet, note, pinned

# What the page shows: the theme's stage (or none) and the sticky-note board.
PAGE = r"""(() => {
  const s = document.querySelector('.stage'), b = document.getElementById('board');
  // The words of every element under n, one space between them.
  const text = n => n ? (n.children.length ? [...n.childNodes].map(c => c.nodeType === 1 ? text(c) : c.textContent)
      .filter(Boolean).join(' ') : n.textContent) : '';
  const all = q => s ? [...s.querySelectorAll(q)] : [];
  return {
    theme: s && s.dataset.theme,
    filled: Boolean(s && s.classList.contains('filled')),
    board: getComputedStyle(b).display !== 'none' && b.classList.contains('filled'),
    boardText: b.textContent,
    stageText: s ? s.textContent : '',
    cards: all('.lane .card, .main > .window > .card').map(text),
    category: text(all('.cat')[0]),
    of: text(all('.of')[0]),
    score: all('.score > div').map(text),
    tag: all('.top > .tag > *').map(e => e.textContent),
    tape: all('.q').map(q => [q.className, text(q)]),
    sting: all('.sting').length,
    flash: all('.flash').map(f => text(f)),
    clock: text(all('.clock')[0]),
    pageKept: window.keptSinceLoad === true,
  };
})()"""

# For the note in the slot: whether its start is inside its place now, and whether its end is once
# every scroll has finished. Measured on screen, not read from what the overlay computed.
ENDS = r"""(() => {
  const place = document.querySelector('.stage .window').getBoundingClientRect();
  const lines = [...document.querySelectorAll('.stage .window .card .l1, .stage .window .card .l2, .stage .window .card .line')];
  const at = t => { for (const a of document.getAnimations()) { a.pause(); a.currentTime = t; } };
  at(500);
  const started = lines.map(l => l.getBoundingClientRect().left >= place.left - 1);
  const hidden = Math.max(...lines.map(l => l.getBoundingClientRect().width - place.width));
  at(600000);
  const ended = lines.map(l => l.getBoundingClientRect().right <= place.right + 1);
  return { started, ended, hidden, seconds: Number(document.querySelector('.stage .window .card').dataset.seconds) };
})()"""

# The background the theme draws behind its sentence: its file, its size, the relative luminance of its
# lightest pixel, and of each colour of the words over it, all as the browser decodes and computes them.
ART = r"""(async () => {
  const url = getComputedStyle(document.querySelector('.stage .art')).backgroundImage.slice(5, -2);
  const img = new Image();
  img.src = url;
  await img.decode();
  const canvas = Object.assign(document.createElement('canvas'), { width: img.naturalWidth, height: img.naturalHeight });
  const draw = canvas.getContext('2d');
  draw.drawImage(img, 0, 0);
  const px = draw.getImageData(0, 0, canvas.width, canvas.height).data;
  const lin = v => v <= 10 ? v / 255 / 12.92 : ((v / 255 + 0.055) / 1.055) ** 2.4;
  const lum = (r, g, b) => 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b);
  let lightest = 0;
  for (let i = 0; i < px.length; i += 4) lightest = Math.max(lightest, lum(px[i], px[i + 1], px[i + 2]));
  const words = [...document.querySelectorAll('.stage .window .card *')].filter(e => !e.children.length && e.textContent);
  return {
    file: new URL(url).pathname, size: [img.naturalWidth, img.naturalHeight], lightest,
    words: words.map(e => [e.textContent, lum(...getComputedStyle(e).color.match(/\d+/g).slice(0, 3).map(Number))]),
  };
})()"""

NOTES_OFF = {"schema": "fleetnotes-notes.v1", "off": True, "notes": []}
NO_NOTES = {"schema": "fleetnotes-notes.v1", "off": False, "notes": []}


def theme_file(theme):
    return {"schema": "fleetnotes-theme.v1", "theme": theme}


@unittest.skipIf(CHROME is None, "Chrome not found (set CHROME_BIN)")
class ThemeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.server = make_server("127.0.0.1", 0, cls.tmp.name)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.url = f"http://127.0.0.1:{cls.server.server_address[1]}/"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.tmp.cleanup()

    def setUp(self):
        for name in os.listdir(self.tmp.name):
            os.remove(os.path.join(self.tmp.name, name))

    def write(self, **files):
        """notes=, fleet= or theme=: the data, a raw string for a broken file, None to remove it."""
        for name, data in files.items():
            path = os.path.join(self.tmp.name, name + ".json")
            if data is None:
                if os.path.exists(path):
                    os.remove(path)
                continue
            with open(path, "w", encoding="utf-8") as f:
                f.write(data if isinstance(data, str) else json.dumps(data, ensure_ascii=False))

    def open(self, query=""):
        chrome = Chrome(self.url + query, NOW * 1000)
        self.addCleanup(chrome.close)
        chrome.run(0)
        return chrome

    def at(self, chrome, ms):
        chrome.run(ms)
        return chrome.evaluate(PAGE)

    # -- choosing -------------------------------------------------------------------------------

    def test_an_open_page_changes_theme_at_the_next_read_without_reloading(self):
        self.write(notes=pinned("Today: themes"))
        chrome = self.open()
        chrome.evaluate("window.keptSinceLoad = true")
        page = self.at(chrome, 1000)
        self.assertEqual((page["theme"], page["board"]), (None, True))
        for step, theme in enumerate(("sports", "markets", "sports"), 1):
            self.write(theme=theme_file(theme))
            page = self.at(chrome, step * 5000)
            with self.subTest(theme=theme):
                self.assertEqual((page["theme"], page["filled"], page["board"]), (theme, True, False))
                self.assertEqual(page["boardText"], "")            # nothing left behind in the ticker
                self.assertIn("Today: themes", page["stageText"])
        self.write(theme=theme_file("notes"))
        page = self.at(chrome, 20_000)
        self.assertEqual((page["theme"], page["board"], page["pageKept"]), (None, True, True))
        self.assertIn("Today: themes", page["boardText"])

    def test_the_url_wins_over_the_chosen_theme(self):
        self.write(notes=pinned("Today: themes"), theme=theme_file("markets"))
        for query, theme in (("?theme=sports", "sports"), ("?theme=notes", None), ("", "markets"),
                             ("?theme=", "markets"), ("?theme=nope", None)):
            with self.subTest(query=query):
                self.assertEqual(self.at(self.open(query), 6000)["theme"], theme)

    def test_a_theme_that_is_unknown_or_unreadable_draws_the_sticky_notes(self):
        self.write(notes=pinned("Today: themes"), theme=theme_file("sports"))
        for bad in (theme_file("disco"), theme_file("../sports"), theme_file(None), "{not json",
                    {"schema": "other", "theme": "sports"}, None):
            with self.subTest(bad=bad):
                self.write(theme=theme_file("sports"))
                chrome = self.open()
                self.assertEqual(self.at(chrome, 1000)["theme"], "sports")
                self.write(theme=bad)
                page = self.at(chrome, 6000)
                self.assertEqual((page["theme"], page["board"]), (None, True))

    # -- what reaches the screen ----------------------------------------------------------------

    def test_a_retracted_or_replaced_note_leaves_at_the_next_read(self):
        shown = note("a1", "needs_captain", "retracted sentence")
        kept = note("a2", "problem", "kept sentence")
        # What takes its place: the next note, or the same note with its new words.
        cases = {
            "fleet deny": (fleet([kept]), "kept sentence"),
            "fleet unlabel": (fleet([note("a1", "needs_captain"), kept]), "a crewmate at work"),
            "a new label": (fleet([note("a1", "needs_captain", "another one"), kept]), "another one"),
        }
        for theme in ("sports", "markets"):
            for name, (change, after) in cases.items():
                with self.subTest(theme=theme, case=name):
                    self.write(fleet=fleet([shown, kept]), notes=None)
                    chrome = self.open(f"?theme={theme}")
                    page = self.at(chrome, 4900)
                    self.assertEqual(page["cards"], [page["cards"][0]])
                    self.assertIn("retracted sentence", page["cards"][0])
                    self.write(fleet=change)
                    page = self.at(chrome, 5100)
                    self.assertNotIn("retracted sentence", page["stageText"])
                    self.assertIn(after, page["stageText"])

    def test_a_captains_note_that_is_removed_replaced_or_expired_leaves_at_the_next_read(self):
        expiring = {"schema": "fleetnotes-notes.v1", "off": False,
                    "notes": [{"key": "m1", "text": "Retracted note", "pinned": False, "expires": ago(-3)}]}
        cases = {"rm": (pinned("Retracted note"), NO_NOTES), "pin": (pinned("Retracted note"), pinned("New", "m2")),
                 "expired": (expiring, expiring)}
        for theme in ("sports", "markets"):
            for name, (before, after) in cases.items():
                with self.subTest(theme=theme, case=name):
                    self.write(notes=before, fleet=fleet([note("a1", label="fleet sentence")]))
                    chrome = self.open(f"?theme={theme}")
                    self.assertIn("Retracted note", self.at(chrome, 1000)["stageText"])
                    self.write(notes=after)
                    self.assertNotIn("Retracted note", self.at(chrome, 5100)["stageText"])

    def test_off_an_unreadable_notes_file_or_an_old_feed_clear_the_stage(self):
        feed = fleet([note("a1", label="fleet sentence")])
        cases = {"off": dict(notes=NOTES_OFF), "broken notes": dict(notes="{not json"),
                 "stale feed": dict(fleet=fleet([note("a1", label="fleet sentence")], generated_ago=400)),
                 "no feed": dict(fleet=None)}
        for theme in ("sports", "markets"):
            for name, change in cases.items():
                with self.subTest(theme=theme, case=name):
                    self.write(notes=None, fleet=feed)
                    chrome = self.open(f"?theme={theme}")
                    self.assertTrue(self.at(chrome, 1000)["filled"])
                    self.write(**change)
                    page = self.at(chrome, 5100)
                    self.assertFalse(page["filled"])
                    self.assertNotIn("fleet sentence", page["stageText"])
                    self.assertEqual(page["cards"], [])

    def test_text_is_never_html(self):
        self.write(notes=pinned("<img src=x onerror=alert(1)>"), fleet=fleet([note("a1", label="<b>bold</b>")]))
        for theme in ("sports", "markets"):
            with self.subTest(theme=theme):
                chrome = self.open(f"?theme={theme}")
                self.assertIn("<img src=x onerror=alert(1)>", self.at(chrome, 1000)["stageText"])
                self.assertEqual(chrome.evaluate("document.querySelectorAll('.stage img').length"), 0)

    def test_the_longest_sentences_are_shown_from_start_to_end_before_they_leave(self):
        who = "Studio Mac Spare: HarborWatchAppXY"
        label = "FULL MIGRATION OF THE WIDGET AND LIVE ACTIVITY TO THE ISLE"
        long_note = ("Today: sticky notes with whole sentences for each job, from the secondmates and the Studio "
                     "Mac, yes")[:90]
        cases = {"fleet": (None, fleet([note("a1", "needs_captain", label, project="HarborWatchAppXY", who=who),
                                        note("a2", "problem", "next")])),
                 "captain": (pinned(long_note), fleet([note("a2", "problem", "next")]))}
        for theme, query in (("sports", ""), ("sports", "&lang=es"), ("markets", ""), ("markets", "&lang=es")):
            for name, (manual, feed) in cases.items():
                with self.subTest(theme=theme, query=query, case=name):
                    self.write(notes=manual, fleet=feed)
                    chrome = self.open(f"?theme={theme}{query}")
                    first = self.at(chrome, 100)["cards"][0]
                    ends = chrome.evaluate(ENDS)
                    self.assertGreater(ends["hidden"], 0)            # it does not fit: it has to scroll
                    self.assertTrue(all(ends["started"]), ends)
                    self.assertTrue(all(ends["ended"]), ends)
                    # 1.6 s to read its start, then 110 px/s to its end: it is still there then.
                    read_by = int((1.6 + ends["hidden"] / 110) * 1000)
                    self.assertEqual(self.at(chrome, read_by)["cards"], [first])
                    later = self.at(chrome, read_by + 3000)["cards"]
                    self.assertNotIn(first, later)

    # -- art ------------------------------------------------------------------------------------

    # Intent: each newscast has a picture behind its sentence, and the words over it stay readable.
    def test_every_word_over_a_background_picture_contrasts_with_its_lightest_pixel(self):
        self.write(fleet=fleet([note("a1", "needs_captain", "a job")]))
        for theme, art in (("sports", "stadium.webp"), ("markets", "panel.webp")):
            with self.subTest(theme=theme):
                chrome = self.open(f"?theme={theme}")
                self.at(chrome, 1000)
                seen = chrome.evaluate(ART)
                self.assertEqual((seen["file"], seen["size"]), (f"/themes/{theme}/art/{art}", [3840, 224]))
                self.assertTrue(seen["words"])
                for text, light in seen["words"]:
                    # WCAG contrast of normal text: 4.5 to 1 or more.
                    self.assertGreaterEqual((light + 0.05) / (seen["lightest"] + 0.05), 4.5, text)

    # -- sports ---------------------------------------------------------------------------------

    def test_sports_turns_one_note_at_a_time_with_its_state_and_the_counts(self):
        self.write(notes=pinned("Today: themes"),
                   fleet=fleet([note("a1", "needs_captain", "first job"), note("a2", label="second job"),
                                note("a3", label="third job", started=60)],
                               {"running": 2, "validating": 0, "needs_captain": 1, "problem": 0, "paused": 0,
                                "done_recent": 0}))
        chrome = self.open("?theme=sports&lang=es")
        expected = [("Capitán", "1 de 1", "nota del capitán Today: themes"),
                    ("Espera", "1 de 1", "Lighthouse espera al capitán · 5 min first job"),
                    ("En marcha", "1 de 2", "Lighthouse construyendo · 18 min second job"),
                    ("En marcha", "2 de 2", "Lighthouse construyendo · 1 min third job"),
                    ("Capitán", "1 de 1", "nota del capitán Today: themes")]
        for i, (category, of, card) in enumerate(expected):
            page = self.at(chrome, i * 6000 + 700)           # 6 s each
            with self.subTest(i=i):
                self.assertEqual(page["cards"], [card])
                self.assertEqual((page["category"], page["of"]), (category, of))
                self.assertEqual(page["score"], ["3 crewmates", "1 espera"])

    def test_sports_brings_a_note_just_done_behind_a_banner_but_not_one_already_done(self):
        first = fleet([note("a1", label="a job"), note("a2", "done", "old news", changed=60)])
        self.write(fleet=first)
        chrome = self.open("?theme=sports")
        self.assertEqual(self.at(chrome, 100)["sting"], 0)
        self.write(fleet=fleet(first["notes"] + [note("a3", "done", "fresh news", changed=1)]))
        page = self.at(chrome, 5100)
        self.assertEqual(page["sting"], 1)
        page = self.at(chrome, 6600)
        self.assertEqual((page["sting"], page["category"]), (0, "Done!"))
        self.assertIn("fresh news", page["cards"][-1])

    # Bug: with two notes done at once, the banner of the second one played after a read had taken it
    # away or put it back to work.
    def test_no_banner_for_a_waiting_note_that_a_read_takes_away_or_puts_back_to_work(self):
        first = [note("a1", label="a job")]
        # The newest gets its banner first, so the older one is the one that waits.
        done = [note("a2", "done", "newest news", changed=1), note("a3", "done", "older news", changed=2)]
        cases = {"removed": [], "back to work": [note("a3", label="older news")]}
        for theme, banner, check_at in (("sports", "sting", 11_800), ("markets", "flash", 10_100)):
            for name, left in cases.items():
                with self.subTest(theme=theme, case=name):
                    self.write(fleet=fleet(first))
                    chrome = self.open(f"?theme={theme}")
                    self.at(chrome, 100)
                    self.write(fleet=fleet(first + done))
                    self.at(chrome, 5100)
                    self.write(fleet=fleet(first + done[:1] + left))
                    page = self.at(chrome, check_at)
                    self.assertFalse(page[banner], page)

    # Intent: every newly done note gets the banner. Bug: one that went back to work and was done again
    # (each turn of an agent session) got none until the page was reloaded.
    def test_a_note_done_again_gets_the_banner_again_but_not_after_a_read_without_the_feed(self):
        working = fleet([note("a1", label="a job")])
        done = fleet([note("a1", "done", "a job", changed=1)])
        for theme, banner in (("sports", "sting"), ("markets", "flash")):
            with self.subTest(theme=theme):
                self.write(fleet=working)
                chrome = self.open(f"?theme={theme}")
                self.at(chrome, 100)
                for read, (feed, shown) in enumerate(((done, True), (working, False), (done, True),
                                                      (None, False), (done, False)), 1):
                    self.write(fleet=feed)
                    page = self.at(chrome, read * 5000 + 100)
                    self.assertEqual(bool(page[banner]), shown, (read, page))

    # -- markets --------------------------------------------------------------------------------

    def test_markets_headlines_what_needs_attention_and_tapes_every_note(self):
        notes = [note("a1", "needs_captain", "waiting job"), note("a2", "problem", "stuck job"),
                 note("a3", "validating", "checked job"), note("a4", label="running job"),
                 note("a5", "paused", "resting job")]
        self.write(notes=pinned("Today: themes"), fleet=fleet(notes))
        chrome = self.open("?theme=markets")
        heads = [self.at(chrome, i * 6000 + 700)["cards"][0] for i in range(4)]
        self.assertEqual(heads, ["Today: themes", "Lighthouse: waiting job", "Lighthouse: stuck job",
                                 "Today: themes"])
        page = chrome.evaluate(PAGE)
        self.assertEqual(page["tape"][:6], [
            ["q state-manual", "Captain Today: themes"],
            ["q state-needs_captain", "Lighthouse waiting job waiting on the captain · 5 min"],
            ["q state-problem", "Lighthouse stuck job stuck · firstmate is on it"],
            ["q state-validating", "Lighthouse checked job validating · 18 min"],
            ["q state-running", "Lighthouse running job building · 18 min"],
            ["q state-paused", "Lighthouse resting job paused"]])
        self.assertEqual(page["tag"], ["FIRSTMATE", "4 crewmates · 1 waiting"])
        self.assertRegex(page["clock"], r"^\d\d:\d\d$")

    def test_markets_headlines_every_note_when_none_needs_attention(self):
        self.write(fleet=fleet([note("a1", label="first job"), note("a2", label="second job", changed=900)]))
        chrome = self.open("?theme=markets")
        self.assertEqual([self.at(chrome, i * 6000 + 700)["cards"][0] for i in range(3)],
                         ["Lighthouse: first job", "Lighthouse: second job", "Lighthouse: first job"])

    def test_markets_covers_the_headline_with_a_note_just_done_for_three_and_a_half_seconds(self):
        first = [note("a1", "needs_captain", "a job")]
        self.write(fleet=fleet(first))
        chrome = self.open("?theme=markets")
        self.at(chrome, 100)
        self.write(fleet=fleet(first + [note("a2", "done", "fresh news", changed=1)]))
        self.assertEqual(self.at(chrome, 5100)["flash"], ["Done! Lighthouse: fresh news"])
        self.assertEqual(len(self.at(chrome, 8400)["flash"]), 1)
        page = self.at(chrome, 8600)
        self.assertEqual((page["flash"], page["cards"][-1]), ([], "Lighthouse: fresh news"))

    def test_markets_takes_the_banner_off_when_its_note_is_retracted(self):
        first = [note("a1", "needs_captain", "a job")]
        done = note("a2", "done", "retracted news that is far too long for the banner to show at once",
                    changed=1, project="HarborWatchAppXY", who="Studio Mac Spare: HarborWatchAppXY")
        self.write(fleet=fleet(first))
        chrome = self.open("?theme=markets")
        self.at(chrome, 100)
        self.write(fleet=fleet(first + [done]))
        self.assertEqual(len(self.at(chrome, 5100)["flash"]), 1)
        self.write(fleet=fleet(first))
        page = self.at(chrome, 10_100)                       # the banner would still be up
        self.assertEqual(page["flash"], [])
        self.assertNotIn("retracted news", page["stageText"])


class ThemeFolderTest(unittest.TestCase):
    """Intent: a theme is a folder with style, art and fonts, never code."""

    def test_the_three_themes_with_the_default_first(self):
        self.assertEqual(theme_ids(), ["notes", "markets", "sports"])
        with tempfile.TemporaryDirectory() as output:
            self.assertEqual(current_theme(output), "notes")

    def test_a_manifest_names_one_of_the_overlays_movements_and_values_for_it(self):
        for theme in theme_ids():
            with self.subTest(theme=theme):
                with open(os.path.join(THEMES_DIR, theme, "manifest.json"), encoding="utf-8") as f:
                    manifest = json.load(f)
                self.assertLessEqual(set(manifest), {"name", "motion", "colors", "seconds", "speed", "fonts"})
                self.assertIn(manifest["motion"], ("crawl", "flip", "headline"))
                self.assertLessEqual(set(manifest.get("colors", {})), {"accent", "accent-dark", "accent-light"})

    # Intent: a background picture stays light enough for a browser source: under 200 KB.
    def test_every_background_picture_is_a_webp_under_200_kb(self):
        for theme, art in (("sports", "stadium.webp"), ("markets", "panel.webp")):
            with self.subTest(theme=theme):
                path = os.path.join(THEMES_DIR, theme, "art", art)
                with open(path, "rb") as f:
                    head = f.read(12)
                self.assertEqual((head[:4], head[8:]), (b"RIFF", b"WEBP"))
                self.assertLess(os.path.getsize(path), 200_000)

    def test_no_theme_holds_code_and_every_font_folder_has_its_licence(self):
        for folder, _, names in os.walk(THEMES_DIR):
            for name in names:
                path = os.path.join(folder, name)
                self.assertIn(os.path.splitext(name)[1], (".json", ".css", ".woff2", ".svg", ".webp", ".txt"), path)
                if name.endswith((".svg", ".css")):
                    with open(path, encoding="utf-8") as f:
                        text = f.read().lower()
                    for code in ("<script", "javascript:", "onload=", "@import", "http://fonts", "https://"):
                        self.assertNotIn(code, text, path)
            if any(n.endswith(".woff2") for n in names):
                with open(os.path.join(folder, "OFL.txt"), encoding="utf-8") as f:
                    self.assertIn("SIL Open Font License", f.read())


if __name__ == "__main__":
    unittest.main()
