# SPDX-License-Identifier: GPL-2.0-or-later
"""The help of command.py says what the terminal of a qube is, and what does not work in it."""
import pathlib
import subprocess
import sys
import unittest

COMMAND = pathlib.Path(__file__).parents[2] / "runner/command.py"


class CommandHelp(unittest.TestCase):
    def test_terminal(self):
        text = subprocess.check_output([sys.executable, COMMAND, "--help"], text=True)
        text = " ".join(text.split())  # the lines are as long as the terminal is wide
        for part in ("It is a tmux session", "keys of tmux are switched off",
                     "cannot scroll back to earlier output", "COMMAND | less",
                     "mouse wheel sends arrow keys", "earlier commands, not earlier output"):
            with self.subTest(part):
                self.assertIn(part, text)


if __name__ == "__main__":
    unittest.main()
