# SPDX-License-Identifier: GPL-2.0-or-later
"""The video in README.md shows the commands of the guide, and gives time to read."""
import pathlib
import sys
import tempfile
import textwrap
import unittest
from unittest import mock

TOP = pathlib.Path(__file__).parents[2]
sys.path.insert(0, str(TOP / "video"))
import guide  # noqa: E402
import record  # noqa: E402

AGAIN = "Record a new video: make video. It needs KVM and the programs that DEVELOPMENT.md names."
CHAPTERS = ["1. Install", "2. Create and start a qube", "3. Install a program in it (xeyes)",
            "4. Tidy up"]


class Clock:
    """Time that passes only when the recorder waits."""
    now = 0

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class Rehearsal(record.Recorder):
    """The recorder without a screen and without a qube: every step works at once."""

    def __init__(self, clock):
        super().__init__(0, 0)
        self.clock, self.began, self.ended, self.acts = clock, 0, 1, []

    def call(self, *command):
        self.acts.append((self.clock.now, command))
        if command[0] == "xdotool" and command[1:] == ("key", "ctrl+c"):
            self.ended += 1
        return 0, "x:1 y:1"

    def type(self, text):
        super().type(text)
        self.ended += not text.startswith("anyqube start ")

    def until(self, what, test, seconds):
        return ["1"]

    def state(self, name):
        return ["0"] * self.ended

    def place(self, name):
        return [0, 0, 100, 100]

    def terminal(self, name, x, y, rows):
        self.window(name, name, x, y)


class Video(unittest.TestCase):
    def setUp(self):
        self.text = (TOP / "README.md").read_text(encoding="utf-8")

    def rehearse(self):
        clock = Clock()
        with mock.patch.object(record, "time", clock):
            recorder = Rehearsal(clock)
            recorder.story(self.text)
            recorder.part()
        return recorder

    def test_the_video_shows_the_guide(self):
        video = guide.VIDEO.read_bytes()
        self.assertEqual(guide.SHOWN.read_text(encoding="utf-8"), guide.shown(self.text, video), AGAIN)
        self.assertEqual(video[:6], b"GIF89a")
        self.assertLessEqual(len(video), guide.LARGEST)
        self.assertIn("](video/try.gif)", self.text)

    def test_a_changed_command_is_noticed(self):
        before = guide.shown(self.text, b"")
        for old, new in (("dnf install xeyes", "dnf install xclock"), ("list\n", "list --all\n"),
                         ("### 4. Tidy up", "### 4. Clean up"), ("libpng-dev", "libjpeg-dev")):
            self.assertIn(old, self.text)
            self.assertNotEqual(guide.shown(self.text.replace(old, new), b""), before)
        self.assertNotEqual(guide.shown(self.text, b"other"), before)

    def test_what_is_typed(self):
        blocks = guide.commands(self.text)
        self.assertEqual(blocks["second terminal"], ["anyqube run test-qube xterm"])  # no comment
        self.assertEqual(len(blocks["packages"]), 2)
        self.assertRegex(blocks["packages"][1], r"^sudo apt install make [a-z0-9 +.-]+ tmux$")

    def test_a_lost_mark_is_an_error(self):
        with self.assertRaisesRegex(ValueError, "window of Fedora"):
            guide.commands(self.text.replace("<!-- video: window of Fedora -->\n", ""))

    def test_the_pause_is_enough_for_a_slow_reader(self):
        for words, seconds in (1, 3), (6, 3), (7, 3.5), (20, 10):
            self.assertEqual(guide.pause("word " * words), seconds)

    def test_every_command_is_typed(self):
        typed = [command[-1] for _, command in self.rehearse().acts if command[1] == "type"]
        expected = [line for block in guide.commands(self.text).values() for line in block]
        self.assertEqual([line for line in typed if line not in ("y", "yes")], expected)

    def test_every_chapter_has_its_title(self):
        title, *chapters = guide.titles(self.text)
        self.assertEqual(chapters, CHAPTERS)
        self.assertEqual([part[3] for part in self.rehearse().parts if part[2] == "card"],
                         [title, *chapters])

    def test_nothing_moves_while_one_reads(self):
        recorder, before = self.rehearse(), None
        for start, _, kind, text in recorder.parts:
            if text != before:
                with self.subTest(text):
                    calm = [act for act in recorder.acts
                            if start <= act[0] < start + guide.pause(text)]
                    self.assertEqual(calm, [])
                    self.assertGreaterEqual(recorder.clock.now, start + guide.pause(text))
                    if kind != "card":
                        self.assertLessEqual(len(textwrap.wrap(text, record.LINE)), record.LINES)
            before = text

    def test_a_long_text_is_drawn_line_by_line(self):
        text = "word " * 20
        for kind in "", "waiting", "card":
            with tempfile.TemporaryDirectory() as folder, \
                    mock.patch.object(record, "WORK", pathlib.Path(folder)):
                drawn = record.picture(0, kind, text)
                files = sorted(pathlib.Path(folder).iterdir())
                lines = [path.read_text(encoding="utf-8") for path in files]
            self.assertEqual(drawn.count("drawtext"), len(lines))
            self.assertGreater(len(lines), 1)
            self.assertNotIn("\n", "".join(lines))
            self.assertEqual("waiting time, shortened" in lines, kind == "waiting")


if __name__ == "__main__":
    unittest.main()
