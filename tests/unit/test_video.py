# SPDX-License-Identifier: GPL-2.0-or-later
"""The video in README.md shows the commands of the guide, and gives time to read."""
import itertools
import json
import os
import pathlib
import re
import signal
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

TOP = pathlib.Path(__file__).parents[2]
sys.path.insert(0, str(TOP / "video"))
import guide  # noqa: E402
import record  # noqa: E402

AGAIN = "Record a new video: make video. It needs KVM and the programs that DEVELOPMENT.md names."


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

    def type(self, text, *hold):
        super().type(text, *hold)
        self.ended += not text.startswith("anyqube start ")

    def said(self, name):
        """Much output from two commands."""
        return "\n" * sum(30 for _, act in self.acts
                          if act[-1] == "make" or act[-1].startswith("sudo apt install"))

    def until(self, what, test, seconds):
        return ["1"]

    def state(self, name):
        return ["0"] * self.ended

    def place(self, name):
        return [0, 0, 100, 100]

    def wipe(self, name):
        self.acts.append((self.clock.now, ("wipe", name)))

    def terminal(self, name, *size):
        self.terminals[name] = None
        self.window(name, name)


class Video(unittest.TestCase):
    def setUp(self):
        self.text = (TOP / "README.md").read_text(encoding="utf-8")

    def rehearse(self):
        clock = Clock()
        with mock.patch.object(record, "time", clock):
            recorder = Rehearsal(clock)
            recorder.terminal("first terminal")
            recorder.story(self.text)
            recorder.part()
        return recorder

    def test_the_video_shows_the_guide(self):
        video = guide.VIDEO.read_bytes()
        old = guide.SHOWN.read_text(encoding="utf-8").splitlines()
        new = guide.shown(self.text, video).splitlines()
        for shown, wanted in itertools.zip_longest(old, new):
            self.assertEqual(shown, wanted, f"\nThe video shows: {shown}\nREADME.md says:  {wanted}\n"
                             + AGAIN)
        self.assertEqual(video[:6], b"GIF89a")
        self.assertLessEqual(len(video), guide.LARGEST)
        self.assertIn("](video/try.gif)", self.text)

    def test_every_changed_text_is_noticed(self):
        before = guide.shown(self.text, b"")
        title, *chapters = guide.titles(self.text)
        steps = [line for block in guide.steps(self.text).values() for step in block for line in step
                 if line and "apt install" not in line]  # that one has several lines
        for old in (f"## {title}\n", *(f"### {name}\n" for name in chapters),
                    *(f"\n{line}\n" for line in steps), "libpng-dev", guide.skipped(self.text),
                    f"**{guide.stop(self.text)[2:]}**"):
            with self.subTest(old):
                self.assertIn(old, self.text)
                words = old.rstrip("\n*")
                changed = old.replace(words, words + " x")
                self.assertNotEqual(guide.shown(self.text.replace(old, changed, 1), b""), before)
        self.assertNotEqual(guide.shown(self.text, b"other"), before)

    def test_what_is_typed(self):
        steps = guide.steps(self.text)
        self.assertEqual(steps["second terminal"][0][1], "anyqube run test-qube xterm")
        self.assertRegex(steps["packages"][1][1], r"^sudo apt install make [a-z0-9 +.-]+ tmux$")

    def test_anyqube_still_says_what_the_recorder_and_the_guide_wait_for(self):
        runner = (TOP / "runner/qemu.py").read_text(encoding="utf-8")
        self.assertIn(f'say("{record.WINDOWS}")', runner)
        self.assertIn(f"`{record.WINDOWS}`", self.text)
        self.assertIn('say(f"{start.name} is ready and takes commands")', runner)
        self.assertIn("`test-qube is ready and takes commands`", self.text)
        self.assertIn(record.DELETE, (TOP / "bin/anyqube").read_text(encoding="utf-8"))

    def test_a_missing_text_is_an_error(self):
        def without(pattern):
            return re.sub(pattern, "", self.text, count=1, flags=re.M)
        for text, get, message in (
                (without("^<!-- video: window of Fedora -->\n"), guide.steps, "window of Fedora"),
                (without("^# .+\n(?=git clone)"), guide.steps, "comment above it: git clone"),
                (without(r"\*\*(?=[^*]*Ctrl-C)"), guide.stop, "Ctrl-C"),
                (without('Where it says "'), guide.skipped, "Where it says"),
                (without("^### 4.*\n"), guide.titles, "four chapters")):
            with self.subTest(message), self.assertRaisesRegex(ValueError, message):
                get(text)

    def test_the_pause_is_enough_for_a_slow_reader(self):
        for words, seconds in (1, 3), (6, 3), (7, 3.5), (20, 10):
            self.assertEqual(guide.pause("word " * words), seconds)

    def typed(self):
        """What is typed, with what comes after it: its time, and the actions."""
        acts = self.rehearse().acts
        return [(act[-1], when, acts[number + 1:]) for number, (when, act) in enumerate(acts)
                if act[:2] == ("xdotool", "type")]

    def test_every_comment_and_command_is_typed(self):
        blocks = guide.steps(self.text)
        tidy = blocks.pop("tidy up")
        expected = [line for block in blocks.values() for step in block for line in step if line]
        expected += [guide.stop(self.text)] + [line for step in tidy for line in step if line]
        self.assertEqual([text for text, _, _ in self.typed() if text not in ("y", "yes")], expected)

    def test_every_chapter_has_its_title(self):
        title, *chapters = guide.titles(self.text)
        cards = [part for part in self.rehearse().parts if part[2] == "card"]
        self.assertEqual([part[3] for part in cards], [title, *chapters])
        for start, end, _, text in cards:
            self.assertGreaterEqual(end - start, guide.pause(text) - 1e-6)

    def test_a_command_stands_still_before_enter_and_a_comment_does_not(self):
        alone = [step[0] for block in guide.steps(self.text).values() for step in block if not step[1]]
        alone.append(guide.stop(self.text))
        for text, when, after in self.typed():
            with self.subTest(text):
                self.assertEqual(after[0][1], ("xdotool", "key", "Return"))
                if text.startswith("# ") and text not in alone:
                    self.assertEqual(after[0][0], when)
                    self.assertEqual(after[1][0], when)  # its command
                    self.assertEqual(after[1][1][1], "type")
                else:
                    self.assertGreaterEqual(after[0][0], when + 3 - 1e-6)

    def test_terminals_are_emptied_only_after_much_output(self):
        acts, last, found = [act for _, act in self.rehearse().acts], None, []
        for act in acts:
            if act[0] == "wipe" or act[-1] == "ctrl+l":
                found.append((last, act))
            if act[:2] == ("xdotool", "type"):
                last = act[-1].split()[0:3]
        self.assertEqual(found, [
            (["sudo", "apt", "install"], ("wipe", "first terminal")),
            (["make"], ("wipe", "first terminal")), (["y"], ("xdotool", "key", "ctrl+l"))])

    def test_a_comment_fits_its_terminal(self):
        blocks = guide.steps(self.text)
        for texts, letters in ((blocks["window of Fedora"], 80 - len("[user@test-qube ~]$ ")),
                               (blocks["second terminal"], 62 - len("you@ubuntu:~$ ")),
                               ([(guide.stop(self.text), "")], 62 - len("you@ubuntu:~$ "))):
            for comment, _ in texts:
                self.assertLess(len(comment), letters, f"too long for its window: {comment}")

    def test_an_emptied_terminal_keeps_its_prompt(self):
        clear = "\x1b[H\x1b[2J\x1b[3J"
        self.assertEqual(record.emptied("made\r\nyou@ubuntu:~$ "), clear + "you@ubuntu:~$ ")
        self.assertEqual(record.emptied("you@ubuntu:~$ start\r\nruns\r\n"), clear)

    def test_what_is_drawn(self):
        for kind, text, expected in (
                ("", "", []), ("waiting", "", ["a note"]),
                ("card", "word " * 9, ["word word word word word", "word word word word"])):
            with tempfile.TemporaryDirectory() as folder, \
                    mock.patch.object(record, "WORK", pathlib.Path(folder)):
                drawn = record.picture(0, kind, text, "a note")
                files = sorted(pathlib.Path(folder).iterdir())
                self.assertEqual([path.read_text(encoding="utf-8") for path in files], expected)
            self.assertEqual(drawn.count("drawtext"), len(expected))


class FailsSafely(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = pathlib.Path(folder.name)

    def patch(self, thing, name, new):
        patcher = mock.patch.object(thing, name, new)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def record(self, broken):
        """What the recorder says when this command fails, and the recorder."""
        clock = Clock()

        class Broken(Rehearsal):
            stopped = 0

            def state(self, name):
                failed = any(act[-1] == broken for _, act in self.acts)
                return ["0"] * (self.ended - failed) + ["1"] * failed

            def start(self):
                pass

            def finish(self):
                pass

            def end(self):
                self.stopped += 1

        recorder = Broken(clock)
        recorder.terminal("first terminal")
        self.patch(record, "Recorder", lambda *_: recorder)
        self.patch(record, "time", clock)
        for name in "hide", "check_packages", "watch", "interrupt_once", "ignore_signals":
            self.patch(record, name, mock.Mock())
        self.patch(record.os, "umask", mock.Mock())
        self.patch(record.os, "chdir", mock.Mock())
        with mock.patch("builtins.print"):
            return record.inside(0, 0), recorder

    def test_a_failed_command_is_named_and_the_qube_is_stopped(self):
        for broken in "make", "anyqube create test-qube":
            said, recorder = self.record(broken)
            self.assertEqual(said, f'FAIL: the step "{broken}" did not work: it ended with code 1')
            self.assertEqual(recorder.stopped, 1)
            self.assertEqual([act for _, act in recorder.acts if act[1] == "type"][-1][-1], broken)

    def test_the_old_video_is_kept(self):
        old, note = self.folder / "try.gif", self.folder / "try.txt"
        for path in old, note:
            path.write_text("old", encoding="utf-8")
        self.patch(guide, "VIDEO", old)
        self.patch(guide, "SHOWN", note)
        self.patch(record, "WORK", self.folder)
        (self.folder / "home").mkdir()
        (self.folder / "home/parts.json").write_text(json.dumps([[0, 9, "", ""]]), encoding="utf-8")
        code, broken = 0, False

        def run(command, **_):
            if command[0] == "ffmpeg":
                command[-1].write_bytes(b"GIF89a new")
                if broken:
                    raise subprocess.CalledProcessError(1, "ffmpeg")
            return mock.Mock(stdout="9")
        self.patch(record.subprocess, "run", run)
        self.patch(record, "refuse", lambda: None)
        self.patch(record, "prepare", mock.Mock())
        self.patch(record, "interrupt_once", mock.Mock())
        self.patch(record, "supervise", lambda _: code)
        with mock.patch("builtins.print"):
            code = 1
            self.assertEqual(record.main(), "the old video was kept")
            code, broken = 0, True
            self.assertIn("the old video was kept: ", record.main())
            broken = False
            with mock.patch.object(guide, "LARGEST", 5):
                self.assertIn("more than 5", record.main())
            with mock.patch.dict(os.environ, PACKAGES="trial"):
                self.assertEqual(record.main(), 0)
            self.assertEqual((old.read_text("utf-8"), note.read_text("utf-8")), ("old", "old"))
            with mock.patch.dict(os.environ):
                os.environ.pop("PACKAGES", None)
                self.assertEqual(record.main(), 0)
            self.assertEqual(old.read_bytes(), b"GIF89a new")

    def test_the_end_stops_the_runner_and_waits(self):
        done = self.folder / "done"
        script = ("import pathlib, signal, sys, time\n"
                  "def stop(*_): time.sleep(0.5); pathlib.Path(sys.argv[1]).touch(); sys.exit()\n"
                  "signal.signal(signal.SIGTERM, stop); print(flush=True); time.sleep(60)")
        with subprocess.Popen([sys.executable, "-c", script, done, "/x/runner/run.py"],
                              stdout=subprocess.PIPE) as runner:
            runner.stdout.readline()
            self.assertIn(runner.pid, record.runners())
            # Only ours: on this computer others can run.
            self.patch(record, "runners", lambda: [] if runner.poll() is not None else [runner.pid])
            record.Recorder(0, 0).end()
            self.assertTrue(done.exists())
            self.assertEqual(runner.wait(), 0)

    def test_the_inner_part_cleans_up_when_the_outer_one_ends(self):
        inner = ("import pathlib, sys, threading, time, record\n"
                 "record.interrupt_once()\n"
                 "threading.Thread(target=record.watch, args=[sys.stdin.buffer], daemon=True).start()\n"
                 "try: print('ready', flush=True); time.sleep(60)\n"
                 "except KeyboardInterrupt: time.sleep(0.5); pathlib.Path(sys.argv[1]).touch()")
        outer = ("import sys, record\nrecord.interrupt_once()\n"
                 "record.supervise([sys.executable, '-B', '-c', *sys.argv[1:]])")
        for number in signal.SIGTERM, signal.SIGHUP, signal.SIGINT, signal.SIGKILL:
            done = self.folder / f"done-{number}"
            with self.subTest(number), subprocess.Popen(
                    [sys.executable, "-B", "-c", outer, inner, done], stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL, env={**os.environ, "PYTHONPATH": str(TOP / "video")}
                    ) as process:
                process.stdout.readline()
                process.send_signal(number)
                process.wait(20)
                if number == signal.SIGKILL:  # nobody can wait for the inner part then
                    process.stdout.read()
                self.assertTrue(done.exists())

    def test_the_inner_part_can_end_first(self):
        inner = ("import sys, threading, time, record\n"
                 "threading.Thread(target=record.watch, args=[sys.stdin.buffer], daemon=True).start()\n"
                 "time.sleep(0.3)")
        with mock.patch.dict(os.environ, PYTHONPATH=str(TOP / "video")):
            self.assertEqual(record.supervise([sys.executable, "-B", "-c", inner]), 0)

    def test_the_picture_shows_no_local_time(self):
        run = self.patch(record.subprocess, "run", mock.Mock())
        self.patch(record.pathlib, "Path", mock.MagicMock())
        record.hide()
        self.assertIn(["mount", "--bind", "/usr/share/zoneinfo/Etc/UTC",
                       os.path.realpath("/etc/localtime")], [call.args[0] for call in run.mock_calls])


if __name__ == "__main__":
    unittest.main()
