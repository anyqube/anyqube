# SPDX-License-Identifier: GPL-2.0-or-later
import functools
import os
import pathlib
import select
import signal
import socket
import subprocess
import sys
import tempfile
import termios
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).parents[2] / "runner"))
import guid  # noqa: E402
import held_lines  # noqa: E402
import lockdown  # noqa: E402
import qemu  # noqa: E402
import run  # noqa: E402
import startup  # noqa: E402

KILLS = "The next Ctrl-C kills the qube at once and can lose files"
ASKS = "The next Ctrl-C does not kill the qube yet. The one after it does, and can lose files"
STOPPING = "stopping the VM as soon as Fedora can. A disk check may be running. "
READY = "\r\nANYQUBE-INIT READY\r\n"
# A QEMU that writes this text. Unless STOPS is False, it ends when the power button is pressed.
FAKE = """
import json, os, sys
control, text, end = int(sys.argv[1]), sys.argv[2], {"True": "shutdown", "None": "reset"}.get(sys.argv[3])
os.write(1, text.encode())
for line in os.fdopen(os.dup(control)):
    os.write(control, b'{"return": {}}\\n')
    if end and json.loads(line)["execute"] == "system_powerdown":
        os.write(control, b'{"event": "SHUTDOWN", "data": {"reason": "guest-%s"}}\\n' % end.encode())
        break
"""


class Startup(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.socket = pathlib.Path(folder.name, "work/qrexec.work")
        self.socket.parent.mkdir()
        self.now = 1000
        for target, name, value in ((lockdown, "QREXEC", folder.name),
                                    (startup.time, "monotonic", lambda: self.now)):
            patch = mock.patch.object(target, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        self.start = startup.Startup("work")

    def after(self, seconds, line=True, paused=False, stopping=False):
        self.now += seconds
        return self.start.news(line, paused, stopping)

    def test_no_answer(self):
        self.after(10000, line=False)
        self.assertIsNone(self.after(1))
        self.assertIsNone(self.after(59))
        self.assertFalse(self.start.failed)
        self.assertEqual(self.after(1), "work does not take commands: its program for them did not "
                         "start within 60 seconds. The qube is being stopped. Start it again.")
        self.assertTrue(self.start.failed)
        self.assertIsNone(self.after(1))

    def test_an_answer_counts_as_ready_and_lasts(self):
        self.socket.touch()  # the line of Fedora was lost
        self.assertIsNone(self.after(5, line=False))
        self.assertEqual(self.start.ready_at, 1005)
        self.socket.unlink()
        self.assertIsNone(self.after(1000))
        self.assertFalse(self.start.failed)

    def test_no_message_while_it_stops_or_is_paused(self):
        self.after(0)
        self.assertIsNone(self.after(1000, paused=True))
        self.assertIsNone(self.after(1000, stopping=True))
        self.assertFalse(self.start.failed)

    def test_still_starting(self):
        self.assertIsNone(self.after(59, line=False))
        self.assertEqual(self.after(1, line=False),
                         "work is still starting, for 1 minute. Ctrl-C stops it")
        self.assertIsNone(self.after(59, line=False))
        self.assertEqual(self.after(1, line=False, stopping=True),
                         f"work is still starting, for 2 minutes. {ASKS}")
        self.start.interrupts.append(self.now)
        self.assertEqual(self.after(60, line=False, stopping=True),
                         f"work is still starting, for 3 minutes. {KILLS}")
        self.assertIsNone(self.after(60, line=False, paused=True))
        self.assertIn("for 100 minutes", self.after(96 * 60, line=False))
        self.assertIsNone(self.start.ready_at)

    def test_the_clock_for_windows_waits(self):
        windows = guid.Windows.__new__(guid.Windows)
        windows.told, windows.connected, windows.folder, windows.limit = False, False, None, None
        windows.display = ":1"
        windows.process = mock.Mock(**{"poll.return_value": None})
        self.now += 10000
        self.assertIsNone(windows.news())
        windows.start_clock()
        self.now += guid.WAIT - 1
        windows.start_clock()  # does not start again
        self.assertIsNone(windows.news())
        self.now += 1
        self.assertIn("within 300 seconds", windows.news())


class Signals(unittest.TestCase):
    def test_the_runner_counts_ctrl_c_and_only_that(self):
        """What the handlers of run.py leave for qemu.py."""
        killed, state = [], tempfile.TemporaryDirectory()
        self.addCleanup(state.cleanup)
        spawn, handlers = mock.Mock(), {}
        spawn.return_value.wait.return_value = 0

        def wait(_daemons, signals, _connection, _desktop, start):
            now = 1000
            for number in (signal.SIGTERM, signal.SIGHUP, signal.SIGTERM, signal.SIGINT,
                           signal.SIGINT):
                now += 5
                with mock.patch.object(run.time, "monotonic", return_value=now):
                    handlers[number](number, None)
                killed.append(start.killed())
            return len(signals)
        with mock.patch.multiple(
                run, find_qubesdb=mock.Mock(), take_lock=mock.Mock(), STATE=state.name,
                host_zone=lambda: "Etc/UTC", spawner=lambda *_: spawn, lockdown=mock.Mock(),
                claim_cid=lambda: (None, 3), start_qubesdb=mock.Mock(), start_qrexec=mock.Mock()), \
                mock.patch.object(run.shutil, "which", return_value="/x"), \
                mock.patch.object(run.disks, "open_all", return_value={"private": None}), \
                mock.patch.object(run.disks, "needs_recovery", return_value=False), \
                mock.patch.object(qemu, "start", return_value=(None, mock.Mock(), wait)), \
                mock.patch.object(signal, "signal", handlers.__setitem__), \
                mock.patch.object(qemu, "say") as say:
            self.assertEqual(run.run("work", {"private": "/x"}, None), 5)
        say.assert_called_once_with("work is running with CID 3", 1)  # print() could wait
        self.assertEqual(killed, [False] * 4 + [True])


class Waiting(unittest.TestCase):
    """qemu.py with a pretended QEMU, in real time."""
    dead = mock.Mock(**{"poll.return_value": 1})  # a helper that has ended

    def run_fake(self, text, stops, events=(), daemons=None, limit=2, connection=None, say=None,
                 outputs=()):
        """events: what happens after how many seconds, a signal, "ready" or a function.
        stops: None if the VM resets at the power button. say: in place of keeping the messages."""
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        started, said = [], []

        def spawn(_arguments, fds, **options):
            started.append(subprocess.Popen(
                [sys.executable, "-c", FAKE, str(fds[0]), text, str(stops)], pass_fds=fds,
                **options))
            return started[0]
        files = {name: open(os.devnull, "rb")
                 for name in ("root", "layer", "swap", "private", "modules", "kernel", "initrd")}
        for file in files.values():
            self.addCleanup(file.close)
        with open(f"{folder.name}/log", "ab") as log, mock.patch.object(qemu, "say", say or said.append), \
                mock.patch.object(qemu, "STOP_SECONDS", limit), \
                mock.patch.object(startup, "WAIT", 1), \
                mock.patch.object(lockdown, "QREXEC", folder.name):
            pair = socket.socketpair()
            self.addCleanup(pair[0].close)
            with mock.patch.object(qemu.socket, "socketpair", return_value=pair):
                _, resume, wait = qemu.start(spawn, {"memory": 64, "kernel": "", "initrd": ""},
                                             files["root"], 3, log, files, outputs=outputs)
            resume()
            start, signals = startup.Startup("work"), []

            def happens(event):
                if event == "ready":
                    (pathlib.Path(folder.name, "work")).mkdir()
                    pathlib.Path(folder.name, "work/qrexec.work").touch()
                    return
                if callable(event):
                    event(start)
                    return
                signals.append(time.monotonic())
                if event == "Ctrl-C":
                    start.interrupts.append(signals[-1])
            timers = [threading.Timer(seconds, happens, [event]) for seconds, event in events]
            timers.append(threading.Timer(15, started[0].kill))  # a broken runner could wait for ever
            for timer in timers:
                timer.start()
            began = time.monotonic()
            result = wait(daemons, signals, connection, None, start)
            self.seconds = time.monotonic() - began
            for timer in timers:
                timer.cancel()
        started[0].kill()
        started[0].wait()
        return said, result

    def test_stops_cleanly(self):
        said, result = self.run_fake(READY, True)
        self.assertIn("work does not take commands", said[0])
        self.assertIn("stopping the VM", said[1])
        self.assertEqual(result,
                         "the VM was stopped cleanly because it does not take commands")

    def test_a_helper_that_ends_before_it_is_ready_stops_it(self):
        said, result = self.run_fake("", True, daemons={"QubesDB": self.dead})
        self.assertEqual(said, ["its QubesDB ended, so the qube has to stop", STOPPING + ASKS])
        self.assertEqual(result, "the VM was stopped cleanly because its QubesDB ended")
        said, result = self.run_fake("", None, daemons={"QubesDB": self.dead})
        self.assertEqual(result, "the VM crashed or restarted. It had to stop because its QubesDB "
                         "ended")

    def test_a_helper_that_is_killed_while_the_vm_ends(self):
        """The runner sees both at once. One that ends by itself then is normal."""
        for code, wanted in (-9, "its QubesDB was killed while the VM stopped"), (1, 0):
            daemon = mock.Mock(**{"poll.return_value": None})
            real = qemu.Control.read

            def read(control, daemon=daemon, code=code):
                more = real(control)
                if not more:
                    daemon.poll.return_value = code
                return more
            with self.subTest(code), mock.patch.object(qemu.Control, "read", read):
                self.assertEqual(self.run_fake("", True, [(0, "ready"), (0.5, "SIGTERM")],
                                               {"QubesDB": daemon})[1], wanted)

    def test_lines_of_the_helpers(self):
        """They show while the VM runs. While too many messages wait, they stay in the pipe, and the
        runner goes on."""
        events = [(0, "ready"), (2, "SIGTERM")]
        for behind in False, True:
            lines = held_lines.HeldLines(held_lines.QUBESDB)
            os.write(lines.end, b"vchan closed\nother\n")
            with self.subTest(behind), mock.patch.object(qemu, "behind", lambda behind=behind: behind):
                said, result = self.run_fake("", True, events, outputs=[lines])
                self.assertEqual(("other" in said, result), (not behind, 0))
                self.assertNotIn("vchan closed", said)
                self.assertEqual(lines.read(), behind)

    def test_what_the_next_ctrl_c_does_when_it_is_ready(self):
        """Each message is right: the next Ctrl-C does what the last one said."""
        limit = "stopping the VM, which can take up to 9 seconds. "
        for daemons, events, texts in (
                ({"passt": self.dead}, [(1, "Ctrl-C"), (2.5, "Ctrl-C")], [limit + ASKS, KILLS]),
                (None, [(1, "SIGTERM"), (2.5, "Ctrl-C")], [limit + KILLS])):
            said, result = self.run_fake("", False, [(0, "ready"), *events], daemons, 9)
            with self.subTest(events):
                self.assertEqual(said[-len(texts):], texts)
                self.assertIn("because of a second signal", result)
                self.assertEqual("because its passt ended" in result, daemons is not None)
                self.assertLess(self.seconds, 5)

    def test_still_starting_while_it_stops(self):
        def old(start):
            start.began -= 65
        said = self.run_fake("", False, [(0, "Ctrl-C"), (1, old), (2.5, "Ctrl-C")])[0]
        self.assertEqual(said, [STOPPING + KILLS, f"work is still starting, for 1 minute. {KILLS}"])
        said = self.run_fake("", False, [(1, old), (2.5, "Ctrl-C"), (4, "Ctrl-C")],
                             {"passt": self.dead})[0]  # only a helper asked for the stop
        self.assertEqual(said[1:3],
                         [STOPPING + ASKS, f"work is still starting, for 1 minute. {ASKS}"])

    def test_hangs_also_while_it_stops(self):
        said, result = self.run_fake(READY, False)
        self.assertIn("work does not take commands", said[0])
        self.assertEqual(result, "the VM did not stop within 2 seconds and was killed. "
                         "It had to stop because it does not take commands")

    def test_only_a_second_ctrl_c_kills_before_it_is_ready(self):
        said, result = self.run_fake("", False, [
            (0, "SIGHUP"), (1.5, "SIGTERM"), (3, "Ctrl-C"), (3.1, "Ctrl-C"), (5, "Ctrl-C")])
        self.assertEqual(result, "the VM was killed because of a second Ctrl-C")
        self.assertGreater(self.seconds, 4.5)  # so neither the others nor the 2 seconds did it
        self.assertEqual(said, [STOPPING + ASKS, STOPPING + KILLS])

    def test_a_helper_that_ends_does_not_kill_before_it_is_ready(self):
        said, result = self.run_fake("", False, [(4, "Ctrl-C"), (5.5, "Ctrl-C")],
                                     {"passt": self.dead})
        self.assertEqual(said, ["its passt ended, so the qube has to stop", STOPPING + ASKS,
                                STOPPING + KILLS])
        self.assertEqual(result, "the VM was killed because of a second Ctrl-C. It had to stop "
                         "because its passt ended")
        self.assertGreater(self.seconds, 5)

    def test_requests_from_before_do_not_kill_a_ready_qube(self):
        said, result = self.run_fake("", False, [(0, "SIGHUP"), (1.5, "SIGHUP"), (3, "ready")])
        self.assertEqual(said, [
            STOPPING + ASKS, f"stopping the VM, which can take up to 2 seconds. {KILLS}"])
        self.assertIn("did not stop within 2 seconds", result)
        self.assertGreater(self.seconds, 4.9)  # 2 seconds from ready on
        events = [(0, "SIGHUP"), (1.5, "ready"), (2.5, "SIGTERM")]
        self.assertIn("second signal", self.run_fake("", False, events)[1])

    def test_says_when_it_takes_commands(self):
        """Failed and slow steps show up to then, the rest up to READY."""
        text = (f"[FAILED] Failed to start x.service - X.{READY}ANYQUBE-INIT NOTE late\n"
                "[FAILED] Failed to start y.service - Y.\r\n")
        said = self.run_fake(text, True, [(0.7, "ready"), (2, "SIGTERM")])[0]
        self.assertEqual(said[:3], ["the VM | [FAILED] Failed to start x.service - X.",
                                    "the VM | [FAILED] Failed to start y.service - Y.",
                                    "work is ready and takes commands"])
        said = self.run_fake("", True, [(0, "SIGTERM"), (0.5, "ready")])[0]
        self.assertNotIn("is ready", " ".join(said))  # it stops


class Messages(unittest.TestCase):
    """What the runner shows of the console, and how."""
    def setUp(self):
        self.said, self.now, self.width = [], 1000, None
        for name, value in (("say", self.said.append), ("columns", lambda: self.width)):
            self.patch(qemu, name, value)
        self.patch(qemu.time, "monotonic", lambda: self.now)
        read, write = os.pipe()
        self.addCleanup(os.close, read)
        self.addCleanup(os.close, write)
        self.console = qemu.Console(read, None, "work")

    def patch(self, *arguments):
        patch = mock.patch.object(*arguments)
        patch.start()
        self.addCleanup(patch.stop)

    def show(self, *lines):
        """What the runner says about these lines, without the name."""
        self.said.clear()
        for line in lines:
            self.console.show(line.encode("latin-1"))
        self.assertTrue(all(row.startswith("work | ") for row in self.said))
        return [row.removeprefix("work | ") for row in self.said]

    def test_slow_steps_every_10_seconds(self):
        slow = "[ ***  ] {}A start job is running for Relabel /rw and /home (1min 2s / no limit)\r"
        self.assertEqual(self.show(slow.format(""), slow.format("")),
                         ["waiting for Relabel /rw and /home (1min 2s / no limit)"])
        self.now += 9.9
        self.assertEqual(self.show(slow.format("")), [])
        self.now += 0.1
        self.assertEqual(len(self.show(slow.format("(1 of 2) "))), 1)

    def test_only_some_lines_of_fedora(self):
        self.assertEqual(self.show("work login: ", "[  OK  ] Started x.", "x [FAILED] y"), [])
        clock = "[FAILED] Failed to start Update time from ClockVM."
        self.assertEqual(self.show(clock + "\r"), [clock])  # no failure is hidden
        self.console.started = True
        self.now += 100
        self.assertEqual(self.show(clock, "[ *** ] A start job is running for x (1s / 2s)"), [])
        self.assertEqual(self.show("ANYQUBE-INIT FAIL x"), ["x"])

    def test_control_characters(self):
        every = "".join(map(chr, range(256)))
        for before in "ANYQUBE-INIT NOTE ", "ANYQUBE-INIT FAIL ", "[FAILED] ":
            with self.subTest(before):
                self.assertEqual("".join(self.show(before + every)).removeprefix("[FAILED] "),
                                 every[32:127])

    def test_long_lines_cannot_look_like_the_runner(self):
        self.width = 40
        rows = self.show("ANYQUBE-INIT NOTE " + "x" * 33 + "work is ready and takes commands" * 9)
        self.assertEqual(rows[1], "work is ready and takes commandsw")
        self.assertEqual((max(map(len, self.said)), len("".join(rows))), (40, 200))
        self.assertEqual(self.console.rows, len(rows))

    def test_the_limit_leaves_room_for_errors(self):
        shown = []
        for before, limit in (("ANYQUBE-INIT PROGRESS ", 300), ("ANYQUBE-INIT NOTE ", 400),
                              ("[FAILED] ", 470), ("ANYQUBE-INIT FAIL ", 500)):
            rows = self.show(*[before + "x"] * 1000)
            self.assertEqual((rows[-1], rows.count(rows[-1])), ("more, which is not shown", 1))
            self.assertIn("x", rows[0])
            shown += rows
            self.assertEqual(len(shown), limit)

    def test_the_limit_holds_in_any_order(self):
        self.width = 40  # several rows for each line
        for order in ("FAIL", "[FAILED] ", "NOTE", "PROGRESS"), ("[FAILED] ", "PROGRESS", "FAIL", "NOTE"):
            with self.subTest(order):
                self.console.rows = self.console.full = 0
                shown = [row for kind in order for row in self.show(*[
                    (kind if "[" in kind else f"ANYQUBE-INIT {kind} ") + "x" * 90] * 600)]
                self.assertLessEqual(len(shown), 500)
                self.assertGreater(len(shown), 490)
                self.assertEqual(self.console.rows, len(shown))

    def test_the_limit_holds_when_errors_come_first(self):
        fail = "ANYQUBE-INIT FAIL x"
        shown = self.show(*[fail] * 499, "ANYQUBE-INIT PROGRESS x", "ANYQUBE-INIT NOTE x",
                          "[FAILED] x", fail, fail)
        self.assertEqual((len(shown), shown[-1]), (500, "more, which is not shown"))

    def test_nothing_follows_the_line_about_more(self):
        self.width = 40
        self.show(*["ANYQUBE-INIT NOTE x"] * 397)
        self.assertEqual(self.show("ANYQUBE-INIT NOTE " + "x" * 100, "ANYQUBE-INIT NOTE x"),
                         ["more, which is not shown"])

    def test_every_kind_of_failed_step(self):
        lines = ["[DEPEND] Dependency failed for x.", "[ TIME ] Timed out waiting for x."]
        self.assertEqual(self.show(*lines, "[ WARN ] x"), lines)

    def test_a_long_name_in_a_narrow_terminal(self):
        self.width, self.console.name = 30, "n" * 31
        self.said.clear()
        self.console.show(b"ANYQUBE-INIT NOTE " + b"x" * 25)
        self.assertEqual(self.said, [f"{'n' * 31} | {'x' * size}" for size in (10, 10, 5)])

    def test_a_line_without_end_is_not_kept(self):
        ours, qube = os.pipe()
        with open(ours, "rb"), tempfile.TemporaryFile() as log:
            console = qemu.Console(ours, log, "work")
            for _ in range(50):
                os.write(qube, b"x" * 1000)
                console.read()
                self.assertEqual(len(console.line), 400)
            os.write(qube, b"\nANYQUBE-INIT READY\n")
            os.close(qube)
            console.read()
            self.assertEqual((console.ready, log.tell()), (True, 50020))


def in_terminal(test):
    """During this test the error output is a real terminal. A failure must not leave the test before
    the old output is back: unittest writes it at once. An alarm ends every wait, also those of the
    code under test."""
    def too_late(*_):
        raise AssertionError("the test waits for ever")

    @functools.wraps(test)
    def run_test(self):
        self.ours, theirs = os.openpty()
        self.readers, saved = {self.ours}, os.dup(2)
        os.dup2(theirs, 2)
        os.close(theirs)
        before = signal.signal(signal.SIGALRM, too_late)
        try:
            with mock.patch.object(qemu, "waiting", None):
                try:
                    signal.alarm(30)
                    test(self)
                finally:
                    signal.alarm(10)
                    self.close()
                    # Nothing of this test may reach the old output or the next test.
                    while qemu.waiting and not qemu.waiting.empty():
                        time.sleep(0.01)
                    qemu.finish()
        finally:
            signal.alarm(0)
            signal.signal(signal.SIGALRM, before)
            os.dup2(saved, 2)
            os.close(saved)
    return run_test


class Terminal(unittest.TestCase):
    """What happens when the terminal takes no text."""

    def pipe(self):
        """The error output is now a pipe that nobody reads."""
        reader, writer = os.pipe()
        self.readers.add(reader)
        os.dup2(writer, 2)
        os.close(writer)

    def close(self):
        """Nobody has the terminal any more, so every write to it ends with an error."""
        while self.readers:
            os.close(self.readers.pop())

    def arrived(self, seconds=5):
        text, end = b"", time.monotonic() + seconds
        while time.monotonic() < end and b"last" not in text:
            if select.select([self.ours], [], [], 0.1)[0]:
                text += os.read(self.ours, 65536)
        return text.decode().split()

    def in_time(self, function, *arguments):
        """Whether this ends by itself. After 5 seconds it can go on in any case."""
        timer = threading.Timer(5, self.close)
        timer.start()
        began = time.monotonic()
        result = function(*arguments)
        timer.cancel()
        self.assertLess(time.monotonic() - began, 4.5, "it waited for the terminal")
        return result

    @in_terminal
    def test_the_width_is_that_of_the_terminal(self):
        termios.tcsetwinsize(2, (24, 40))
        self.assertEqual(qemu.columns(), 40)
        with mock.patch.object(qemu, "say") as say:
            read, write = os.pipe()
            qemu.Console(read, None, "work").show(b"ANYQUBE-INIT NOTE " + b"x" * 100)
            os.close(read)
            os.close(write)
        self.assertEqual([len(call.args[0]) for call in say.call_args_list], [40, 40, 40, 8])
        termios.tcsetwinsize(2, (0, 0))  # some terminals do not know it
        self.assertIsNone(qemu.columns())
        self.pipe()
        self.assertIsNone(qemu.columns())

    @in_terminal
    def test_messages_wait_for_ctrl_q(self):
        qemu.stop_waiting()
        termios.tcflow(2, termios.TCOOFF)  # like Ctrl-S
        for word in "first", "second", "last":
            self.in_time(qemu.say, word)
        self.assertFalse(select.select([self.ours], [], [], 0.3)[0])
        termios.tcflow(2, termios.TCOON)
        self.assertEqual(self.arrived(), ["first", "second", "last"])

    @in_terminal
    def test_nobody_reads_the_terminal(self):
        qemu.stop_waiting()
        self.pipe()  # like a connection that is lost
        self.in_time(lambda: [qemu.say("x" * 1000) for _ in range(5000)])
        left = qemu.waiting.qsize()  # the pipe has taken some
        self.assertTrue(qemu.MAX_WAITING - 100 < left <= qemu.MAX_WAITING, left)
        self.in_time(qemu.finish, 1)

    @in_terminal
    def test_the_last_messages_arrive(self):
        qemu.stop_waiting()
        for word in *["x"] * 200, "last":
            qemu.say(word)
        qemu.finish()
        self.assertTrue(qemu.waiting.empty())
        self.assertEqual(len(self.arrived()), 201)
        termios.tcflow(2, termios.TCOOFF)
        self.in_time(qemu.say, "lost")
        self.in_time(qemu.finish, 0.5)

    @in_terminal
    def test_other_programs_wait_for_the_terminal(self):
        self.assertFalse(qemu.behind())
        termios.tcflow(2, termios.TCOOFF)
        qemu.stop_waiting()
        self.assertFalse(qemu.behind())
        for _ in range(qemu.MAX_WAITING // 2 + 2):  # the thread has one of them
            self.in_time(qemu.say, "x")
        self.assertTrue(qemu.behind())
        termios.tcflow(2, termios.TCOON)
        self.in_time(qemu.finish)
        self.assertFalse(qemu.behind())

    @in_terminal
    def test_the_newest_messages_are_kept(self):
        """The last one can be why the qube ended."""
        termios.tcflow(2, termios.TCOOFF)
        qemu.stop_waiting()
        self.in_time(qemu.say, "first")
        end = time.monotonic() + 5
        while not qemu.waiting.empty():  # until the thread has it, and waits for the terminal
            self.assertLess(time.monotonic(), end, "the thread takes no message")
            time.sleep(0.01)
        words = *["x"] * (qemu.MAX_WAITING + 100), "last"
        self.in_time(lambda: [qemu.say(word) for word in words])
        self.assertTrue(qemu.waiting.full())
        threading.Timer(0.5, termios.tcflow, (2, termios.TCOON)).start()
        self.in_time(qemu.finish)
        self.assertTrue(qemu.waiting.empty())
        self.assertEqual(self.arrived()[-1:], ["last"])

    @in_terminal
    def test_signals_are_for_the_main_thread(self):
        before = set(threading.enumerate())
        qemu.stop_waiting()
        qemu.say("last")
        self.arrived()  # so the thread has begun
        thread, = set(threading.enumerate()) - before
        status = pathlib.Path(f"/proc/self/task/{thread.native_id}/status").read_text("ascii")
        blocked = int(status.split("SigBlk:")[1].split()[0], 16)
        for number in run.STOP_SIGNALS:
            self.assertTrue(blocked >> number - 1 & 1, number)

    @in_terminal
    def test_the_end_of_the_runner(self):
        """The real last lines of run.py, as after a VM: it says why it ended, but not for ever."""
        def start(seconds):
            termios.tcflow(2, termios.TCOOFF)
            child = subprocess.Popen([sys.executable, "-c", f"""if True:
                import runpy, sys
                sys.path.insert(0, {str(pathlib.Path(run.__file__).parent)!r})
                import qemu
                qemu.finish.__defaults__ = {seconds},
                qemu.stop_waiting()
                sys.argv = ["run.py", "/missing/last"]
                runpy.run_path({run.__file__!r}, run_name="__main__")"""])
            self.addCleanup(child.wait)
            self.addCleanup(child.kill)
            return child
        child = start(30)
        with self.assertRaises(subprocess.TimeoutExpired):
            child.wait(2)
        termios.tcflow(2, termios.TCOON)
        self.assertEqual(child.wait(10), 1)
        self.assertIn("early:", self.arrived())
        self.assertEqual(start(0.5).wait(10), 1)

    @in_terminal
    def test_the_runner_goes_on(self):
        """Its messages are the real ones. It still watches the firewall rule, and a stop works."""
        for what in "stopped", "closed":  # in this order: the second one is final
            looks, connection = [], mock.Mock(watched=[], **{"news.return_value": None})
            connection.look.side_effect = lambda looks=looks: looks.append(time.monotonic())
            termios.tcflow(2, termios.TCOOFF)
            events = [(0.5, "ready"), (2.5, "SIGHUP")]
            if what == "closed":
                events.append((2.4, lambda _: self.close()))
            _, result = self.in_time(lambda events=events, connection=connection: Waiting.run_fake(
                self, "", True, events, connection=connection, say=qemu.say))
            self.assertEqual(result, 0, what)
            self.assertGreater(len([at for at in looks if looks[0] + 1 < at]), 1, what)


if __name__ == "__main__":
    unittest.main()
