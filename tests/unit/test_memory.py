# SPDX-License-Identifier: GPL-2.0-or-later
"""The host's part of tests/memory, with a pretended VM. Nothing starts here."""
import contextlib
import io
import os
import pathlib
import signal
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "memory"))
import measure  # noqa: E402

SIZE = 4096
SECOND = 10**9


class Vm:
    """Says what speed.c would say. "damage" may change the memory after each writing."""

    def __init__(self, damage=lambda memory: None, refused=()):
        self.memory, self.seed, self.checked = bytearray(2 * SIZE), None, False
        self.damage, self.refused = damage, refused

    def send(self, text):
        if text == "checked\n":
            self.checked = True
        else:
            self.seed, self.checked = int(text, 16), False

    def lines(self):
        yield "MEM-KERNEL 6.8.0-test"
        for way in measure.WAYS:
            if way in self.refused:
                yield f"MEM-WAY {way} no Linux made it uncached-minus"
                continue
            yield f"MEM-WAY {way} yes"
            for _ in range(measure.ROUNDS):
                yield f"MEM-READY {way}"
                if way != "normal":
                    assert self.memory[:SIZE] == measure.pattern(self.seed, SIZE)
                    self.memory[SIZE:] = measure.pattern(~self.seed % 2**64, SIZE)
                    self.damage(self.memory)
                yield f"MEM-DONE {way} {SIZE} {SECOND} {SIZE} {SECOND}"
                assert self.checked
                self.memory[:] = bytes(2 * SIZE)  # as the VM does before the next way
        yield "MEM-END"

    def talk(self):
        return measure.talk(self.lines(), self.send, self.memory)


def reads(*speeds):
    """Copies with these reading speeds in MB/s."""
    return [[64 * measure.MB, round(64 / s * SECOND), 64 * measure.MB, SECOND] for s in speeds]


@mock.patch.object(measure, "HALF", SIZE)
class Talk(unittest.TestCase):
    def test_all_ways(self):
        kernel, results = Vm().talk()
        self.assertEqual(kernel, "6.8.0-test")
        self.assertEqual({way: len(r) for way, r in results.items()}, dict.fromkeys(measure.WAYS, 5))

    def test_one_wrong_byte(self):
        def damage(memory):
            memory[SIZE + 1234] ^= 1
        with self.assertRaisesRegex(measure.Failed, "WRONG COPY"):
            Vm(damage).talk()

    def test_refused_way_has_a_reason(self):
        results = Vm(refused=["devmem"]).talk()[1]
        self.assertEqual(results["devmem"], "Linux made it uncached-minus")

    def test_hostile_or_broken_vm(self):
        start = ["MEM-WAY resource2_wc yes", "MEM-READY resource2_wc"]
        for lines, message in (
                (["MEM-NOKVM"], "does not run on KVM"),
                ([], "ended before"),
                (["MEM-END"], "ended before"),
                (start, "ended before"),
                (start + ["MEM-WRONG resource2_wc 8"], "WRONG COPY"),
                (["MEM-WAY other yes"], "unexpected"),
                (["MEM-WAY normal yes", "MEM-WAY normal yes"], "unexpected"),
                (["MEM-DONE resource2_wc 8 1 8 1"], "said"),
                (start + ["MEM-DONE resource2_wc 8 0 8 1"], "unexpected"),
                (start + ["MEM-DONE resource2_wc 0 1 8 1"], "unexpected"),
                (start + [f"MEM-DONE resource2_wc 8 1 {SIZE + 8} 1"], "unexpected"),
                (start + ["MEM-DONE resource2_wc 8 1 -8 1"], "said"),
                (start + start[1:], "said")):
            with self.subTest(lines=lines), self.assertRaisesRegex(measure.Failed, message):
                measure.talk(lines, lambda text: None, bytearray(2 * SIZE))


class Report(unittest.TestCase):
    def test_slowest_and_middle(self):
        copies = [[64 * measure.MB, 64 * SECOND // n, 32 * measure.MB, SECOND] for n in (4, 1, 64, 2, 32)]
        self.assertEqual(measure.speeds(copies), [1, 4, 32, 32])

    def test_limits(self):
        for speed, word in ((1000, "fast enough"), (999, "unclear"), (200, "unclear"),
                            (199, "too slow"), (1, "too slow")):
            line = measure.verdict(reads(1, 1, speed, 5000, 5000), "Some CPU")
            with self.subTest(speed=speed):
                self.assertTrue(line.startswith(f"Reading: {word}. "), line)
                self.assertIn("write-combining (resource2_wc). Processor: Some CPU", line)

    def test_no_other_way_decides(self):
        results = dict.fromkeys(measure.WAYS, reads(*[5000] * 5)) | {"resource2_wc": "No such file"}
        last = measure.report("Some CPU", True, "6.8", results).splitlines()[-1]
        self.assertEqual(last, "Reading: unclear. write-combining (resource2_wc) is not available: "
                               "No such file. Processor: Some CPU")

    def test_a_low_speed_is_no_failure(self):
        results = dict.fromkeys(measure.WAYS, reads(*[1] * 5))
        with mock.patch.object(measure, "KVM", "/"), contextlib.redirect_stdout(io.StringIO()) as out, \
                mock.patch.object(measure, "run", return_value=("6.8", results)):
            self.assertEqual(measure.main("kernel", "initramfs"), 0)
        self.assertIn("Reading: too slow", out.getvalue())

    def test_no_speed_without_kvm(self):
        with mock.patch.object(measure, "KVM", "/nonexistent/kvm"), \
                contextlib.redirect_stdout(io.StringIO()) as out, \
                mock.patch.object(measure, "run", side_effect=AssertionError("it started")):
            self.assertEqual(measure.main("kernel", "initramfs"), 2)
        self.assertIn("no KVM", out.getvalue())
        self.assertNotIn("MB/s", out.getvalue())

    def ends_the_vm(self, stop):
        with tempfile.TemporaryDirectory() as folder:
            vm = pathlib.Path(folder, "qemu-system-x86_64")
            vm.write_text(f"#!/bin/bash\necho VM $$ > {folder}/pid\nexec sleep 40\n", encoding="utf-8")
            vm.chmod(0o755)
            read, write = os.pipe()
            code = "import sys, measure; measure.KVM = '/'; sys.exit(measure.main('k', 'i', sys.argv[1]))"
            with subprocess.Popen([sys.executable, "-Bc", code, "--until-input-closes"], stdin=read,
                                  cwd=measure.__file__.rpartition("/")[0], stdout=subprocess.PIPE,
                                  env={**os.environ, "PATH": f"{folder}:{os.environ['PATH']}"}) as run:
                os.close(read)
                pid = pathlib.Path(folder, "pid")
                while not (pid.exists() and pid.read_text(encoding="utf-8").endswith("\n")):
                    self.assertIsNone(run.poll())
                stop(run, write)
                self.assertEqual(run.wait(20), 1)
            self.assertFalse(os.path.exists("/proc/" + pid.read_text(encoding="utf-8").split()[1]))

    def test_a_closed_input_ends_the_vm(self):
        self.ends_the_vm(lambda run, write: os.close(write))

    def test_several_stops_at_once_end_the_vm(self):
        def stop(run, write):
            run.send_signal(signal.SIGINT)
            os.close(write)
            run.send_signal(signal.SIGTERM)
        for _ in range(5):
            self.ends_the_vm(stop)


if __name__ == "__main__":
    unittest.main()
