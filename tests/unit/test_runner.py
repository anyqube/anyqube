# SPDX-License-Identifier: GPL-2.0-or-later
import functools
import json
import os
import pathlib
import signal
import socket
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).parents[2] / "runner"))
import lockdown  # noqa: E402
import qemu  # noqa: E402
import run  # noqa: E402


class Runner(unittest.TestCase):
    def test_names(self):
        for name in "a", "Work-1", "x.y_z", "row", "ro.x", "a" * 31:
            self.assertEqual(run.check_name(name), name)
        for name in ("", "1a", ".x", "-x", "a b", "a/b", "a\n", "é", "a" * 32,
                     "ro", "x.ro",  # these two would delete sockets of others
                     "dom0"):
            with self.subTest(name), self.assertRaises(run.Refused):
                run.check_name(name)

    def test_settings(self):
        good = {"version": 1, "memory": 256, "kernel": __file__, "initrd": __file__}
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = pathlib.Path(folder.name, "x")

        def read(text):
            path.write_text(text, encoding="utf-8")
            return run.read_settings(path)

        self.assertEqual(read(json.dumps(good)), good)
        wrong = ({"cid": 5}, {"name": "x"}, {"version": 2}, {"version": True}, {"version": 1.0},
                 {"memory": "256"}, {"memory": 1}, {"kernel": "vmlinuz"},
                 {"initrd": "/nonexistent"})
        bad = [json.dumps(settings) for settings in
               (*({**good, **change} for change in wrong), [], {"version": 1})]
        for text in [*bad, json.dumps(good)[:-1] + ', "memory": 512}',
                     json.dumps(good) + " " * run.MAX_SETTINGS]:
            with self.subTest(text[:200]), self.assertRaises(run.Refused):
                read(text)
        disks = {key: __file__ for key in ("template", "modules", "private")}
        self.assertEqual(read(json.dumps({**good, **disks})), {**good, **disks})
        for key in disks:
            with self.subTest(key), self.assertRaisesRegex(run.Refused, f"x: missing: {key}$"):
                read(json.dumps({**good, **{k: v for k, v in disks.items() if k != key}}))
        with self.assertRaisesRegex(run.Refused, "x: missing: memory; unknown: cid, name$"):
            read(json.dumps({"cid": 5, "name": "x", **good} | {"memory": 1}).replace(
                '"memory": 1, ', ""))
        path.unlink()
        os.mkfifo(path)
        signal.alarm(10)  # opening a pipe must not hang; this ends the test if it does
        for special in path, folder.name, "/dev/null":
            with self.subTest(special), self.assertRaises((run.Refused, IsADirectoryError)):
                run.read_settings(special)
        signal.alarm(0)

    def test_control_messages(self):
        def read(text):
            """What the runner makes of text from a QEMU that keeps its socket open."""
            def spawn(_arguments, fds, **_options):
                sender = os.dup(fds[0])
                self.addCleanup(os.close, sender)
                os.write(sender, text)
            with open(os.devnull, "rb") as null:
                return qemu.start(spawn, {"memory": 64, "kernel": "", "initrd": ""},
                                  null, 3, null)[2]()

        self.addCleanup(signal.alarm, 0)
        signal.alarm(10)  # a runner that waits for the rest of a line must not hang the test
        for text, reason in ((b"x" * (qemu.MAX_LINE + 1), "overlong"), (b"[]\n", "bad"),
                             (b"[" * 60000 + b"\n", "nested|Expecting"), (b"\xff\n", "decode")):
            with self.subTest(text[:9]), self.assertRaisesRegex(ValueError, reason):
                read(text)

    def test_no_new_sockets(self):
        # 41 is socket, 53 socketpair, 425 io_uring_setup. The kernel must kill the last call.
        code = ("import ctypes; c = ctypes.CDLL(None, use_errno=True)\n"
                "for n in (41, 1, 1, 0), (53, 1, 1, 0, bytes(8)), (425, 0, 0):\n"
                "    c.syscall(*n); print(ctypes.get_errno(), flush=True); ctypes.set_errno(0)\n"
                "c.syscall(0x40000000 + 41, 1, 1, 0); print('alive')")
        locked, free = (subprocess.run([sys.executable, "-c", code], preexec_fn=limit, text=True,
                                       capture_output=True, check=False)
                        for limit in (lockdown.apply, None))
        self.assertEqual((locked.stdout, locked.returncode), ("1\n1\n1\n", -signal.SIGSYS))
        self.assertEqual((free.stdout[:4], free.stdout[-6:]), ("0\n0\n", "alive\n"))

    def sockets(self):
        """A directory of our own in place of /var/run/qubes. Only root may give files away."""
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        for target, name, value in ((lockdown, "SOCKETS", folder.name), (os, "chown", mock.Mock()),
                                    (os, "fchown", mock.Mock())):
            patch = mock.patch.object(target, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        return pathlib.Path(folder.name)

    def test_cleanup_spares_longer_names(self):
        folder = self.sockets()
        ends = "sock", "ro.sock", "pid", "notify"
        for name in "work", "work.x", "work-2":
            for end in ends:
                (folder / f"qubesdb.{name}.{end}").touch()

        def spawn(_arguments, env, **_options):
            with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as ready:
                ready.sendto(b"READY=1", env["NOTIFY_SOCKET"])
        run.start_qubesdb(spawn, "", "work", 3)
        self.assertEqual({path.name for path in folder.iterdir()},
                         {f"qubesdb.{name}.{end}" for name in ("work.x", "work-2") for end in ends})

    def test_policy_socket_is_taken_before_the_daemon_starts(self):
        folder, state = self.sockets(), tempfile.TemporaryDirectory()
        self.addCleanup(state.cleanup)
        found = []

        def spawn(_arguments, daemon_of=None, **_options):
            if daemon_of is not None:
                found.append((folder / "policy.sock").is_file())
            raise run.Refused("stop here")
        with mock.patch.multiple(
                run, find_qubesdb=mock.Mock(), take_lock=mock.Mock(), STATE=state.name,
                spawner=lambda *_: spawn, claim_cid=lambda: (None, 3)), \
                mock.patch.object(lockdown, "prepare_sockets",
                                  functools.partial(lockdown.prepare_sockets, str(folder))), \
                mock.patch.object(qemu, "start", return_value=(None, None, None)), \
                mock.patch.object(signal, "signal"), \
                self.assertRaisesRegex(run.Refused, "stop here"):
            run.run("work", {}, None)
        self.assertEqual(found, [True])

    def test_a_broken_private_disk_does_not_hide_the_result(self):
        spawn = mock.Mock()
        spawn.return_value.wait.return_value = 0
        for broken in OSError(5, "Input/output error"), IndexError("too short"):
            said, state = [], tempfile.TemporaryDirectory()
            self.addCleanup(state.cleanup)
            with self.subTest(broken), mock.patch.multiple(
                    run, find_qubesdb=mock.Mock(), take_lock=mock.Mock(), STATE=state.name,
                    host_zone=lambda: "Etc/UTC", spawner=lambda *_: spawn, lockdown=mock.Mock(),
                    claim_cid=lambda: (None, 3), start_qubesdb=mock.Mock(),
                    start_qrexec=mock.Mock()), \
                    mock.patch.object(run.shutil, "which", return_value="/x"), \
                    mock.patch.object(run.disks, "open_all", return_value={"private": None}), \
                    mock.patch.object(run.disks, "needs_recovery", side_effect=[False, broken]), \
                    mock.patch.object(qemu, "say", lambda text, output=2: output == 2 and
                                      said.append(text)), \
                    mock.patch.object(qemu, "start", return_value=(
                        None, mock.Mock(), lambda *_: "how it ended")), \
                    mock.patch.object(signal, "signal"):
                self.assertEqual(run.run("work", {"private": "/x"}, None), "how it ended")
                self.assertEqual(said, [f"the private disk can no longer be read: {broken}"])

    def test_qrexec_gets_no_rules_and_a_closed_directory(self):
        folder = self.sockets()
        spawn = mock.Mock()
        with mock.patch.object(lockdown, "QREXEC", f"{folder}/qrexec"), mock.patch.dict(
                os.environ, {"ANYQUBE_QREXEC_RULES": "/x", "QREXEC_SERVICE_PATH": "/x"}):
            (folder / "qrexec/work").mkdir(parents=True)
            (folder / "qrexec/work/old").touch()  # left by a killed runner
            run.start_qrexec(spawn, "qrexec-daemon", "work", 3)
            self.assertEqual(list((folder / "qrexec/work").iterdir()), [])
            self.assertEqual((folder / "qrexec/work").stat().st_mode & 0o777, 0o700)
            os.chown.assert_called_once_with(f"{folder}/qrexec/work", *[0x70020003] * 2)
            # A directory that is left keeps its CID from another qube, also without a process.
            glob = pathlib.Path.glob
            with mock.patch.object(lockdown, "FIRST_QREXEC", os.getuid() - 3), mock.patch.object(
                    pathlib.Path, "glob", lambda path, pattern:
                    [] if str(path) == "/proc" else glob(path, pattern)):
                self.assertTrue(lockdown.in_use(3))
                lockdown.remove_qrexec("work")
                self.assertFalse(lockdown.in_use(3))
        self.assertLessEqual(spawn.call_args.kwargs["env"].keys(),
                             {"PATH", "LD_LIBRARY_PATH", "QREXEC_STARTUP_NOWAIT",
                              "QUBES_RPC_CONFIG_PATH"})
        self.assertEqual(spawn.call_args.kwargs["qrexec_of"], 3)

    def test_only_a_qrexec_user_is_taken(self):
        for user in (0, 1000, lockdown.FIRST_DAEMON + 3, lockdown.FIRST_QREXEC,
                     lockdown.FIRST_QREXEC + 65536):
            # Without the check, giving up root would fail here with another text.
            with self.subTest(user), self.assertRaisesRegex(OSError, "still starting"):
                lockdown.become_qrexec(user)

    def test_user_in_use(self):
        with mock.patch.object(lockdown, "FIRST_USER", os.getuid()):
            self.assertTrue(lockdown.in_use(0))
        with mock.patch.object(lockdown, "FIRST_DAEMON", os.getuid()):
            self.assertTrue(lockdown.in_use(0))
        self.assertFalse(lockdown.in_use(3))
