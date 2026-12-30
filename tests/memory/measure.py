# SPDX-License-Identifier: GPL-2.0-or-later
"""Usage: measure.py KERNEL INITRAMFS [--until-input-closes]
Starts the tiny VM with speed.c in it, on KVM, with 128 MB of shared memory, once as an
ivshmem device and once as a virtual memory module (NVDIMM). Checks what the VM wrote there and
prints the speeds. It leaves no file: the memory has no name outside.
With the option it stops early when its input closes. A signal could not reach it behind sudo.
A low speed is a result, not a failure. A missing /dev/dax0.0 is a failure. MB means 1048576 bytes."""
import array
import ctypes
import mmap
import os
import pathlib
import platform
import re
import secrets
import signal
import statistics
import struct
import subprocess
import sys
import threading

KVM = "/dev/kvm"
CPUINFO = "/proc/cpuinfo"
MB = 1 << 20
HALF = 64 * MB
ROUNDS = 5
TIME_LIMIT = 500  # seconds; more than all copies can take, because speed.c limits each
PR_SET_PDEATHSIG = 1
DAX_START = 2 * MB  # of the module's memory, before the part that the VM sees as /dev/dax0.0
DECIDES = "dax"  # the plan is to share window memory this way
WAYS = {
    "dax": "memory module (/dev/dax0.0)",
    "resource2_wc": "write-combining (resource2_wc)",
    "resource2": "uncached (resource2)",
    "devmem": "cached (/dev/mem)",
    "normal": "normal memory, not shared",
}


class Failed(Exception):
    pass


class Stopper:
    """Ends the VM early. It raises nothing, because a second stop would then disturb the first."""
    vm, stopped = None, False

    def watch(self, vm):
        self.vm = vm
        if self.stopped:  # before the VM was known
            vm.kill()

    def stop(self, *_):
        self.stopped = True
        if self.vm:
            self.vm.kill()

    def stop_when_input_closes(self):
        while os.read(0, 1000):
            pass
        self.stop()


def pattern(seed, size):
    """The same as fill() in pattern.h."""
    words = array.array("Q", range(size // 8)).tobytes()
    seeds = seed.to_bytes(8, "little") * (size // 8)
    mixed = int.from_bytes(words, "little") ^ int.from_bytes(seeds, "little")
    return mixed.to_bytes(size, "little")


def dax_header():
    """Tells Linux to offer the module as /dev/dax0.0. It is "struct nd_pfn_sb" in Linux'
    drivers/nvdimm/pfn.h, and belongs 4096 bytes after the start of the module."""
    page = 4096
    head = struct.pack("<16s16s16sIHHQQIIIIIH", b"NVDIMM_DAX_INFO", secrets.token_bytes(16),
                       bytes(16),  # the parent has no name
                       0, 1, 4,  # flags, version 1.4
                       DAX_START, 2 * HALF // page,
                       1,  # Linux keeps its notes about the pages in normal memory
                       0, 0, 2 * MB,  # nothing unused at the start and end; alignment
                       page, 64).ljust(page - 8, b"\0")
    low = high = 0  # Fletcher's checksum; the field itself counts as zero
    for (word,) in struct.iter_unpack("<I", head + bytes(8)):
        low = (low + word) % 2**32
        high = (high + low) % 2**32
    return head + struct.pack("<II", low, high)


def talk(lines, send, ivshmem, dax):
    """Plays the host's part. Returns the VM's kernel, and for each way its copies or the
    reason why there are none. Nothing that the VM says is trusted."""
    kernel, results, open_way, seed = "unknown", {}, None, None
    for line in lines:
        if not line.startswith("MEM-"):
            continue
        word, _, rest = line.partition(" ")
        if word == "MEM-NOKVM":
            raise Failed("The VM does not run on KVM. Emulation would mislead, so there is no speed.")
        if word == "MEM-KERNEL" and re.fullmatch(r"[\w.+~-]{1,80}", rest, re.ASCII):
            kernel = rest
        elif word == "MEM-WAY" and (m := re.fullmatch(r"(\w+) (?:yes|no ([ -~]{1,100}))", rest)):
            if m[1] not in WAYS or m[1] in results:
                raise Failed(f"unexpected: {line!r}")
            open_way = None if m[2] else m[1]
            memory = dax if open_way == "dax" else ivshmem
            results[m[1]] = m[2] or []
        elif word == "MEM-READY" and rest == open_way and seed is None:
            seed = secrets.randbits(64)
            if open_way != "normal":
                memory[:HALF] = pattern(seed, HALF)
            send(f"{seed:016x}\n")
        elif word == "MEM-DONE" and seed is not None and (
                m := re.fullmatch(r"(\w+) (\d{1,9}) (\d{1,12}) (\d{1,9}) (\d{1,12})", rest, re.ASCII)):
            numbers = [int(n) for n in m.groups()[1:]]
            if m[1] != open_way or not all(numbers) or max(numbers[0], numbers[2]) > HALF:
                raise Failed(f"unexpected: {line!r}")
            size = numbers[2]
            if open_way != "normal" and memory[HALF:HALF + size] != pattern(~seed % 2**64, size):
                raise Failed(f"WRONG COPY: the VM wrote something else through {WAYS[open_way]}")
            results[open_way].append(numbers)
            seed = None
            send("checked\n")
        elif word == "MEM-END":
            break
        elif word == "MEM-WRONG":
            raise Failed(f"WRONG COPY: the VM read something else than was written: {rest!r}")
        else:
            raise Failed(f"The VM said {line!r}")
    if set(results) != set(WAYS) or any(
            isinstance(r, list) and len(r) != ROUNDS for r in results.values()):
        raise Failed("The VM ended before it was done.")
    return kernel, results


def speeds(copies):
    """Returns the slowest and the middle speed for reading, then for writing, in MB/s."""
    each = [[c[i] / MB / (c[i + 1] / 1e9) for c in copies] for i in (0, 2)]
    return [f(e) for e in each for f in (min, statistics.median)]


def verdict(result, processor):
    """The last line, from the middle reading speed of the way that decides."""
    way = WAYS[DECIDES]
    if isinstance(result, str):
        return f"Reading: unclear. {way} is not available: {result}. Processor: {processor}"
    speed = speeds(result)[1]
    word = "fast enough" if speed >= 1000 else "too slow" if speed < 200 else "unclear"
    return f"Reading: {word}. Middle speed {speed:.1f} MB/s, {way}. Processor: {processor}"


def report(processor, nested, kernel, results):
    lines = [f"Processor: {processor}", f"Kernel of the host: {platform.release()}",
             f"Kernel of the VM: {kernel}"]
    if nested:
        lines.append("This host is a VM itself. Take the numbers as a hint, not for a real computer.")
    lines += ["", f"{'MB/s':32}{'read':>20}{'write':>20}",
              f"{'':32}{'slowest':>10}{'middle':>10}{'slowest':>10}{'middle':>10}"]
    for way, name in WAYS.items():
        if isinstance(results[way], str):
            lines.append(f"{name:32}  not available: {results[way]}")
            continue
        lines.append(f"{name:32}" + "".join(f"{s:10.1f}" for s in speeds(results[way])))
        least = min(min(c[0], c[2]) for c in results[way])
        if least < HALF:
            lines.append(f"  Slow copies were stopped after 10 s. The smallest had {least // MB} of 64 MB.")
    return "\n".join([*lines, "", verdict(results[DECIDES], processor)])


def run(kernel, initramfs, stopper):
    """Starts the VM and returns what talk() returns."""
    fd = os.memfd_create("anyqube-memory-speed")
    os.ftruncate(fd, 2 * HALF)
    module = os.memfd_create("anyqube-memory-module")
    os.ftruncate(module, DAX_START + 2 * HALF)
    os.pwrite(module, dax_header(), 4096)
    log = []
    libc, me = ctypes.CDLL(None), os.getpid()

    def tie():
        """Have the kernel kill the VM when this program ends in any way."""
        if libc.prctl(PR_SET_PDEATHSIG, ctypes.c_ulong(signal.SIGKILL)) or os.getppid() != me:
            os._exit(126)

    def lines():
        while raw := vm.stdout.readline(1000):
            log.append(raw.decode("ascii", "backslashreplace").strip())
            del log[:-30]
            for way, name in WAYS.items():
                if log[-1] == f"MEM-WAY {way} yes":
                    print(f"Measuring {name}", flush=True)
            yield log[-1]

    def send(text):
        vm.stdin.write(text.encode())
        vm.stdin.flush()

    with mmap.mmap(fd, 2 * HALF) as ivshmem, mmap.mmap(module, 2 * HALF, offset=DAX_START) as dax:
        ivshmem[:] = dax[:] = bytes(2 * HALF)  # so that no page is new during a measurement
        with subprocess.Popen(
                ["qemu-system-x86_64", "-machine", "q35,accel=kvm,nvdimm=on", "-cpu", "host",
                 "-m", "512M,slots=1,maxmem=1G",
                 "-smp", "1", "-nodefaults", "-no-reboot", "-display", "none", "-serial", "stdio",
                 "-nic", "none", "-object",
                 f"memory-backend-file,id=px,mem-path=/proc/self/fd/{fd},size=128M,share=on",
                 "-device", "ivshmem-plain,memdev=px", "-object",
                 f"memory-backend-file,id=module,mem-path=/proc/self/fd/{module},"
                 f"size={DAX_START + 2 * HALF},align=2M,share=on",
                 "-device", "nvdimm,memdev=module", "-kernel", kernel, "-initrd", initramfs,
                 "-append", "console=ttyS0 panic=-1 quiet"],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                pass_fds=[fd, module], preexec_fn=tie) as vm:
            timer = threading.Timer(TIME_LIMIT, vm.kill)
            timer.daemon = True
            try:
                stopper.watch(vm)
                timer.start()
                return talk(lines(), send, ivshmem, dax)
            except (Failed, OSError) as error:
                raise Failed("\n".join([*map(repr, log), str(error)])) from error
            finally:
                timer.cancel()
                vm.kill()
                os.close(fd)
                os.close(module)


def main(kernel, initramfs, option=None):
    if not os.path.exists(KVM):
        print(f"No speed: this computer has no KVM ({KVM} is missing). Emulation would mislead.")
        return 2
    stopper = Stopper()
    before = {number: signal.signal(number, stopper.stop)
              for number in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)}
    if option == "--until-input-closes":
        threading.Thread(target=stopper.stop_when_input_closes, daemon=True).start()
    info = pathlib.Path(CPUINFO).read_text(encoding="utf-8")
    model = re.search(r"^model name\s*: (.+)$", info, re.M)
    try:
        result = run(kernel, initramfs, stopper)
    except Failed as error:
        print(f"{'Stopped early.' if stopper.stopped else error}\nFAIL. There is no speed.")
        return 1
    finally:
        for number, handler in before.items():
            signal.signal(number, handler)
    print(report(model[1] if model else "unknown", re.search(r"^flags.*\bhypervisor\b", info, re.M),
                 *result))
    if isinstance(missing := result[1][DECIDES], str):
        print(f"FAIL. {WAYS[DECIDES]} could not be measured: {missing}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))
