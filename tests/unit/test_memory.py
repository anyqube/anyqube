# SPDX-License-Identifier: GPL-2.0-or-later
"""The host's part of tests/memory, with a pretended VM. Nothing starts here."""
import contextlib
import io
import os
import pathlib
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "memory"))
import measure  # noqa: E402

SIZE = 4096
SECOND = 10**9


class Vm:
    """Says what speed.c would say. "damage" may change the memory after each writing."""

    def __init__(self, damage=lambda memory: None, refused=()):
        self.ivshmem, self.dax = bytearray(2 * SIZE), bytearray(2 * SIZE)
        self.seed, self.checked = None, False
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
                memory = self.dax if way == "dax" else self.ivshmem
                if way != "normal":
                    assert memory[:SIZE] == measure.pattern(self.seed, SIZE)
                    memory[SIZE:] = measure.pattern(~self.seed % 2**64, SIZE)
                    self.damage(memory)
                yield f"MEM-DONE {way} {SIZE} {SECOND} {SIZE} {SECOND}"
                assert self.checked
                memory[:] = bytes(2 * SIZE)  # as the VM does before the next way
        yield "MEM-END"

    def talk(self):
        return measure.talk(self.lines(), self.send, self.ivshmem, self.dax)


def reads(*speeds):
    """Copies with these reading speeds in MB/s."""
    return [[64 * measure.MB, round(64 / s * SECOND), 64 * measure.MB, SECOND] for s in speeds]


def gone(pid):
    """Whether this process ends within 10 seconds."""
    for _ in range(100):
        if not os.path.exists(f"/proc/{pid}"):
            return True
        time.sleep(0.1)
    return False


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
                measure.talk(lines, lambda text: None, bytearray(2 * SIZE), bytearray(2 * SIZE))


class Header(unittest.TestCase):
    def test_header(self):
        header = measure.dax_header(128 << 20)
        self.assertEqual(len(header), 4096)
        self.assertEqual(header[:16], b"NVDIMM_DAX_INFO\0")
        self.assertNotEqual(header[16:32], bytes(16))
        self.assertEqual(header[32:48], bytes(16))
        self.assertEqual(struct.unpack_from("<IHHQQIIIIIH", header, 48),
                         (0, 1, 4, 2 << 20, 32768, 1, 0, 0, 2 << 20, 4096, 64))
        self.assertEqual(header[94:4088], bytes(3994))
        words = struct.unpack("<1022I", header[:4088])
        low = sum(words)  # each word counts once below, and above once for each word from it on
        high = sum(word * (1024 - i) for i, word in enumerate(words))
        self.assertEqual(struct.unpack("<II", header[4088:]), (low % 2**32, high % 2**32))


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
                self.assertIn("memory module (/dev/dax0.0). Processor: Some CPU", line)

    def test_no_other_way_decides(self):
        results = dict.fromkeys(measure.WAYS, reads(*[5000] * 5)) | {"dax": "No such file"}
        last = measure.report("Some CPU", True, "6.8", results).splitlines()[-1]
        self.assertEqual(last, "Reading: unclear. memory module (/dev/dax0.0) is not available: "
                               "No such file. Processor: Some CPU")

    def test_a_low_speed_is_no_failure(self):
        results = dict.fromkeys(measure.WAYS, reads(*[1] * 5))
        with mock.patch.object(measure, "KVM", "/"), contextlib.redirect_stdout(io.StringIO()) as out, \
                mock.patch.object(measure, "run", return_value=("6.8", results)):
            self.assertEqual(measure.main("kernel", "initramfs"), 0)
        self.assertIn("Reading: too slow", out.getvalue())

    def test_no_memory_module_is_a_failure(self):
        good = dict.fromkeys(measure.WAYS, reads(*[5000] * 5))
        for missing in ["dax"], [way for way in measure.WAYS if way != "normal"]:
            results = good | dict.fromkeys(missing, "/dev/dax0.0 did not appear")
            with self.subTest(missing=missing), mock.patch.object(measure, "KVM", "/"), \
                    contextlib.redirect_stdout(io.StringIO()) as out, \
                    mock.patch.object(measure, "run", return_value=("6.8", results)):
                self.assertEqual(measure.main("kernel", "initramfs"), 1)
                self.assertRegex(out.getvalue(), "\nFAIL. .*: /dev/dax0.0 did not appear\n$")

    def test_signal_handlers_are_put_back(self):
        numbers = signal.SIGINT, signal.SIGTERM, signal.SIGHUP
        before = [signal.getsignal(n) for n in numbers]
        for result in {"return_value": ("6.8", dict.fromkeys(measure.WAYS, reads(1)))}, \
                {"side_effect": measure.Failed("x")}:
            with mock.patch.object(measure, "KVM", "/"), \
                    contextlib.redirect_stdout(io.StringIO()), mock.patch.object(measure, "run", **result):
                measure.main("kernel", "initramfs")
            self.assertEqual([signal.getsignal(n) for n in numbers], before)

    def test_no_speed_without_kvm(self):
        with mock.patch.object(measure, "KVM", "/nonexistent/kvm"), \
                contextlib.redirect_stdout(io.StringIO()) as out, \
                mock.patch.object(measure, "run", side_effect=AssertionError("it started")):
            self.assertEqual(measure.main("kernel", "initramfs"), 2)
        self.assertIn("no KVM", out.getvalue())
        self.assertNotIn("MB/s", out.getvalue())

    def ends_the_vm(self, stop, code=1):
        with tempfile.TemporaryDirectory() as folder:
            vm = pathlib.Path(folder, "qemu-system-x86_64")
            vm.write_text(f"#!/bin/bash\necho VM $$ > {folder}/pid\nexec sleep 40\n", encoding="utf-8")
            vm.chmod(0o755)
            read, write = os.pipe()
            program = "import sys, measure; measure.KVM = '/'; sys.exit(measure.main('k', 'i', sys.argv[1]))"
            with subprocess.Popen([sys.executable, "-Bc", program, "--until-input-closes"], stdin=read,
                                  cwd=measure.__file__.rpartition("/")[0], stdout=subprocess.PIPE,
                                  env={**os.environ, "PATH": f"{folder}:{os.environ['PATH']}"}) as run:
                os.close(read)
                pid = pathlib.Path(folder, "pid")
                while not (pid.exists() and pid.read_text(encoding="utf-8").endswith("\n")):
                    self.assertIsNone(run.poll())
                stop(run, write)
                self.assertEqual(run.wait(20), code)
            vm = pid.read_text(encoding="utf-8").split()[1]
            if code == -signal.SIGKILL:  # then nobody waited for the VM's end
                self.assertTrue(gone(vm))
            else:
                self.assertFalse(os.path.exists(f"/proc/{vm}"))

    def test_a_closed_input_ends_the_vm(self):
        self.ends_the_vm(lambda run, write: os.close(write))

    def test_a_killed_test_leaves_no_vm(self):
        self.ends_the_vm(lambda run, write: run.kill(), -signal.SIGKILL)

    def run_script(self, number):
        """Runs run.sh with a pretended kernel, KVM and QEMU, and sends this signal to all of its
        processes, as Ctrl-C does, or for SIGKILL only to run.sh. Returns what it said."""
        with tempfile.TemporaryDirectory() as folder:
            top = pathlib.Path(folder)
            for part in "tests/memory", "tests/vsock", "build", "bin", "runner":
                (top / part).mkdir(parents=True)
            tests = pathlib.Path(measure.__file__).parents[1]
            for name, old, new in (("memory/run.sh", "/dev/kvm", "/dev/null"),
                                   ("memory/measure.py", '"/dev/kvm"', '"/dev/null"')):
                text = (tests / name).read_text(encoding="utf-8")
                self.assertIn(old, text)
                (top / "tests" / name).write_text(text.replace(old, new), encoding="utf-8")
            shutil.copy(tests.parent / "runner/window_memory.py", top / "runner")
            (top / "build/memory.cpio").touch()
            for name, text in (("tests/vsock/modules.sh", 'mkdir -p "$2"'),
                               ("bin/qemu-system-x86_64", f"echo VM $$ > {top}/pid; exec sleep 40")):
                (top / name).write_text(f"#!/bin/bash\n{text}\n", encoding="utf-8")
                (top / name).chmod(0o755)
            with subprocess.Popen(
                    ["bash", top / "tests/memory/run.sh"], stdout=subprocess.PIPE, text=True,
                    stderr=subprocess.STDOUT, start_new_session=True,
                    env={**os.environ, "PATH": f"{top}/bin:{os.environ['PATH']}",
                         "GUEST_KERNEL": "/dev/null"}) as run:
                pid = top / "pid"
                while not (pid.exists() and pid.read_text(encoding="utf-8").endswith("\n")):
                    self.assertIsNone(run.poll())
                (run.send_signal if number == signal.SIGKILL else
                 lambda n: os.killpg(run.pid, n))(number)
                said = run.communicate(timeout=20)[0]
            vm = pid.read_text(encoding="utf-8").split()[1]
            if number == signal.SIGKILL:
                self.assertTrue(gone(vm))
            else:
                self.assertFalse(os.path.exists(f"/proc/{vm}"))
            return run.returncode, said

    def test_ctrl_c_gives_a_plain_message(self):
        self.assertEqual(self.run_script(signal.SIGINT), (1, "Stopped early.\nFAIL. There is no speed.\n"))

    def test_a_killed_script_leaves_no_vm(self):
        self.assertEqual(self.run_script(signal.SIGKILL)[0], -signal.SIGKILL)

    def test_several_stops_at_once_end_the_vm(self):
        def stop(run, write):
            run.send_signal(signal.SIGINT)
            os.close(write)
            run.send_signal(signal.SIGTERM)
        for _ in range(5):
            self.ends_the_vm(stop)


if __name__ == "__main__":
    unittest.main()
