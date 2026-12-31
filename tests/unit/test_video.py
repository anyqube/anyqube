# SPDX-License-Identifier: GPL-2.0-or-later
"""The video in README.md shows the commands of the guide."""
import pathlib
import sys
import unittest

TOP = pathlib.Path(__file__).parents[2]
sys.path.insert(0, str(TOP / "video"))
import guide  # noqa: E402

AGAIN = "Record a new video: make video. It needs KVM and the programs that DEVELOPMENT.md names."


class Video(unittest.TestCase):
    def setUp(self):
        self.text = (TOP / "README.md").read_text(encoding="utf-8")

    def test_the_video_shows_the_guide(self):
        video = guide.VIDEO.read_bytes()
        self.assertEqual(guide.SHOWN.read_text(encoding="utf-8"),
                         guide.shown(guide.commands(self.text), video), AGAIN)
        self.assertEqual(video[:6], b"GIF89a")
        self.assertLessEqual(len(video), guide.LARGEST)
        self.assertIn("](video/try.gif)", self.text)

    def test_a_changed_command_is_noticed(self):
        before = guide.shown(guide.commands(self.text), b"")
        for old, new in ("dnf install xeyes", "dnf install xclock"), ("list\n", "list --all\n"):
            self.assertIn(old, self.text)
            self.assertNotEqual(guide.shown(guide.commands(self.text.replace(old, new)), b""), before)
        self.assertNotEqual(guide.shown(guide.commands(self.text), b"other"), before)

    def test_comments_are_not_typed(self):
        self.assertEqual(guide.commands(self.text)[1], ["./bin/anyqube run test-qube xterm"])

    def test_a_lost_mark_is_an_error(self):
        with self.assertRaisesRegex(ValueError, "window of Fedora"):
            guide.commands(self.text.replace("<!-- video: window of Fedora -->\n", ""))


if __name__ == "__main__":
    unittest.main()
