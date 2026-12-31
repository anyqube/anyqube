# SPDX-License-Identifier: GPL-2.0-or-later
import json
import os
import pathlib
import signal
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).parents[2] / "runner"))
import lockdown  # noqa: E402
import network  # noqa: E402
import qemu  # noqa: E402
import run  # noqa: E402

GOOD = "0.0~git20260120.386b5f5-1ubuntu0.1"


class Network(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = pathlib.Path(folder.name)
        self.log, self.children = self.folder / "log", []
        for patch in (mock.patch.dict(os.environ, {"PATH": f"{folder.name}:{os.environ['PATH']}"}),
                      mock.patch.object(lockdown, "passt_identity", return_value={})):
            patch.start()
            self.addCleanup(patch.stop)
        self.addCleanup(lambda: [(child.kill(), child.communicate()) for child in self.children])

    def program(self, name, text):
        (self.folder / name).write_text(f"#!/bin/bash\n{text}\n", encoding="utf-8")
        (self.folder / name).chmod(0o755)

    def programs(self, version=GOOD, listed="cat {rule}"):
        """An nft that keeps the rule in a file and lists it, and a passt that only waits."""
        rule = self.folder / "rule"
        self.program("nft", f"""if [ "$1" = --interactive ]; then
            read -r line; echo "$line" > {rule}; exec cat > /dev/null
        fi
        {listed.format(rule=rule)}""")
        self.program("passt", f"""if [ "$1" = --version ]; then echo "passt {version}"; exit; fi
        cp {rule} {self.log}; echo "$@" >> {self.log}; exec sleep 60""")

    def spawn(self, arguments, fds=(), passt_of=None, outlives=False, **options):
        self.children.append(subprocess.Popen(arguments, pass_fds=fds, **options))
        return self.children[-1]

    def connect(self):
        ours, theirs = socket.socketpair()
        self.addCleanup(ours.close)
        self.addCleanup(theirs.close)
        return network.Connection(self.spawn, network.find(5), 5, theirs)

    def test_setting(self):
        path = self.folder / "x"
        for value, good in (True, True), (False, True), (1, False), ("true", False), (None, False):
            path.write_text(json.dumps({"version": 1, "memory": 256, "kernel": __file__,
                                        "initrd": __file__, "network": value}), encoding="utf-8")
            with self.subTest(value):
                if good:
                    self.assertIs(run.read_settings(path)["network"], value)
                else:
                    with self.assertRaisesRegex(run.Refused, "network must be true or false"):
                        run.read_settings(path)

    def test_missing_or_old_programs(self):
        for version in GOOD, "2026_01_20.386b5f5", "0.0~git20270101.1-1":
            self.programs(version)
            self.assertEqual(network.find(5), [f"{self.folder}/nft", f"{self.folder}/passt"])
        for version in "0.0~git20240220.1e6f92b-1", "2026_01_19.386b5f5", "1.0", "":
            self.programs(version)
            with self.subTest(version), self.assertRaisesRegex(ValueError, "passt must be of"):
                network.find(5)
        for name in "nft", "passt":
            with mock.patch("shutil.which", lambda program, gone=name: program != gone), \
                    self.assertRaisesRegex(ValueError, f"{name} is not in PATH"):
                network.find(5)

    def test_rule_comes_first(self):
        self.programs()
        self.connect()
        end = time.monotonic() + 10
        while not (self.log.exists() and self.log.read_text().count("\n") == 2):
            self.assertLess(time.monotonic(), end)
            time.sleep(0.01)
        rule, options = self.log.read_text().splitlines()
        self.assertIn(f"meta skuid {0x70030005} jump qube", rule)
        self.assertIn("table inet anyqube_5 { flags owner;", rule)
        for wanted in "--ipv4-only", "--no-map-gw", "--tcp-ports none", "--udp-ports none":
            self.assertIn(wanted, options)

    def test_no_passt_without_the_rule(self):
        for listed in "true", "echo 'meta skuid 1879244805 jump qube'", "echo flags owner":
            self.programs(listed=listed)
            with self.subTest(listed), mock.patch("time.monotonic", side_effect=range(0, 100, 3)), \
                    self.assertRaisesRegex(ValueError, "could not be set"):
                self.connect()
            self.assertFalse(self.log.exists())

    def test_the_other_ends_too(self):
        for number, name in enumerate(("firewall rule", "passt", "watcher")):
            self.programs()
            connection = self.connect()
            connection.look()
            self.assertEqual((connection.ended, connection.news()), (None, None))
            pair = self.children[-3:]
            pair[number].kill()
            pair[number].wait()
            connection.look()
            self.assertIsNotNone(pair[1].returncode)
            pair[0].wait(10)
            self.assertEqual((connection.watched, connection.news()), ([], None))
            connection.since -= 1
            self.assertIn(f"without network, because its {name} ended", connection.news())
            self.assertIsNone(connection.news())

    def test_the_runner_is_killed(self):
        """Here nothing ties passt to the runner, just as with AppArmor."""
        self.programs()
        ready, write = os.pipe()
        with open(ready, encoding="ascii") as reports:
            runner = os.fork()
            if not runner:
                try:
                    self.connect()
                    os.write(write, " ".join(str(child.pid) for child in self.children).encode())
                    os.kill(os.getpid(), signal.SIGKILL)
                finally:
                    os._exit(1)
            os.close(write)
            self.assertEqual(os.waitpid(runner, 0)[1], signal.SIGKILL)
            processes = [f"/proc/{pid}/cmdline" for pid in reports.read().split()]
        self.assertEqual(len(processes), 3)

        def alive(path):
            try:
                return bool(pathlib.Path(path).read_bytes())  # a zombie has none
            except (FileNotFoundError, ProcessLookupError):
                return False
        end = time.monotonic() + 10
        while any(map(alive, processes)):
            self.assertLess(time.monotonic(), end)
            time.sleep(0.01)

    def test_only_a_qube_with_network_gets_a_card(self):
        def arguments(card):
            spawn, (ours, theirs) = mock.Mock(), socket.socketpair()
            with ours, theirs, open(os.devnull, "rb") as null, \
                    mock.patch("socket.socketpair", return_value=(ours, theirs)):
                qemu.start(spawn, {"memory": 64, "kernel": "", "initrd": ""}, null, 3, null,
                           card=card)
            return " ".join(spawn.call_args.args[0]), spawn.call_args.args[1]
        self.assertNotIn("virtio-net", arguments(None)[0])
        ours, theirs = socket.socketpair()
        with ours, theirs:
            words, fds = arguments(ours)
            self.assertIn(f"addr.str={ours.fileno()} -device virtio-net-pci,", words)
            self.assertIn(ours.fileno(), fds)

    def test_user_in_use(self):
        with mock.patch.object(lockdown, "FIRST_PASST", os.getuid()):
            self.assertTrue(lockdown.in_use(0))


if __name__ == "__main__":
    unittest.main()
