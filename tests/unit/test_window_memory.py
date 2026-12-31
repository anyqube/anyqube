# SPDX-License-Identifier: GPL-2.0-or-later
import fcntl
import json
import os
import pathlib
import stat
import struct
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).parents[2] / "runner"))
import guid  # noqa: E402
import qemu  # noqa: E402
import run  # noqa: E402
import window_memory  # noqa: E402

MB = 1 << 20


class WindowMemory(unittest.TestCase):
    def create(self, size):
        file = window_memory.create(size, os.getgid())
        self.addCleanup(file.close)
        return file

    def test_settings(self):
        with tempfile.TemporaryDirectory() as folder:
            path = pathlib.Path(folder, "x")

            def read(**change):
                good = {"version": 1, "memory": 256, "kernel": __file__, "initrd": __file__}
                path.write_text(json.dumps({**good, **change}), encoding="utf-8")
                return run.read_settings(path)

            on = {"windows": True, "label": "red"}
            for good in (on, {"windows": False}, *({**on, "window_memory": n} for n in (64, 66, 4092)),
                         *({**on, "label": label} for label in guid.LABELS)):
                with self.subTest(good):
                    self.assertLessEqual(good.items(), read(**good).items())
            for bad in 0, 62, 65, 4094, 4096, 4098, -64, 64.0, "64", True, None:
                with self.subTest(bad), self.assertRaisesRegex(run.Refused, "even number"):
                    read(windows=True, window_memory=bad)
            for bad in 1, "true", None:
                with self.subTest(bad), self.assertRaisesRegex(run.Refused, "true or false"):
                    read(windows=bad)
            self.assertEqual(len(guid.LABELS), 8)
            for bad in {}, {"label": "pink"}, {"label": 1}, {"label": ["red"]}, {"label": None}:
                with self.subTest(bad), self.assertRaisesRegex(run.Refused, "colour of the border"):
                    read(windows=True, **bad)
            self.assertEqual(read(windows=False, label="red")["label"], "red")
            with self.assertRaisesRegex(run.Refused, "colour of the border"):
                read(label="pink")
            for bad in {}, {"windows": False}:
                with self.subTest(bad), self.assertRaisesRegex(run.Refused, "needs"):
                    read(window_memory=64, **bad)

    def test_memory(self):
        for size in 64, 4092:
            file = self.create(size)
            found = os.fstat(file.fileno())
            self.assertEqual((found.st_size, stat.S_IMODE(found.st_mode)),
                             ((size + 2) * MB, 0o660))
            data = os.pread(file.fileno(), 3 * MB, 0)
            self.assertFalse(any(data[:4096] + data[8192:]))
            # The place and the number of the pages, which tell Linux the size.
            self.assertEqual(struct.unpack_from("<QQ", data, 4096 + 56), (2 * MB, size * 256))
            for wrong in MB, (size + 3) * MB:
                with self.subTest(wrong), self.assertRaises(PermissionError):
                    file.truncate(wrong)
            with self.assertRaises(PermissionError):  # QEMU could forbid the host to write
                fcntl.fcntl(file, fcntl.F_ADD_SEALS, fcntl.F_SEAL_WRITE)

    def test_options(self):
        def arguments(windows=None):
            spawn = mock.Mock()
            with open(os.devnull, "rb") as null:
                qemu.start(spawn, {"memory": 256, "kernel": "k", "initrd": "i"}, null, 3, null,
                           windows=windows)
                fds = spawn.call_args.args[1]
                hidden = {f"socket,id=control,fd={fds[0]}": "control",
                          f"vhost-vsock-pci,guest-cid=3,vhostfd={fds[1]}": "vsock"}
            return [hidden.get(word, word) for word in spawn.call_args.args[0]], fds[2:]

        before = [
            "qemu-system-x86_64", "-S", "-machine", "q35,accel=kvm,mem-merge=off", "-cpu", "host",
            "-m", "256", "-smp", "1", "-nodefaults", "-no-user-config", "-no-reboot", "-display", "none",
            "-nic", "none", "-serial", "stdio", "-chardev", "control",
            "-mon", "chardev=control,mode=control", "-device", "vsock"]
        after = ["-kernel", "k", "-initrd", "i", "-append", "console=ttyS0 panic=-1 quiet",
                 *qemu.SANDBOX]
        self.assertEqual(arguments(), ([*before, *after], ()))
        file = self.create(64)
        before[3], before[7] = "q35,accel=kvm,mem-merge=off,nvdimm=on", "256,slots=1,maxmem=322M"
        self.assertEqual(arguments(file), ([
            *before, "-object", "memory-backend-file,id=windows,mem-path=/proc/self/fd/"
            f"{file.fileno()},size={66 * MB},align=2M,share=on", "-device", "nvdimm,memdev=windows",
            *after], (file.fileno(),)))


if __name__ == "__main__":
    unittest.main()
