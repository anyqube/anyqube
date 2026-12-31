# SPDX-License-Identifier: GPL-2.0-or-later
"""Shows windows of the tiny VM on a virtual screen, with the runner and qubes-guid. Called by
check_disks.py."""
import contextlib
import os
import pathlib
import re
import shutil
import signal
import socket
import struct
import subprocess
import sys
import time
from unittest import mock

import guid
import lockdown

DISPLAY, WIDTH, HEIGHT = ":7", 1000, 500
PICTURE, GREY = 0x20a060, 0x808080
KEY, COPY, PASTE = "guid sent 124\r\n", "guid sent 139\r\n", "guid sent 140\r\n"
GONE = "its windows are gone, and unsaved work in them may be lost. A new start"
ADVICE = "set \"windows\": false in its settings", "\"sudo runner/command.py --terminal "
XSERVER = lockdown.FIRST_USER  # no qube has CID 0
OPEN = """import os, sys
for path in sys.argv[1:]:
    try:
        os.close(os.open(path, os.O_RDONLY))
        print(path)
    except OSError:
        pass"""


def entry(family, number, cookie):
    return struct.pack(">H", family) + b"".join(struct.pack(">H", len(field)) + field for field in (
        socket.gethostname().encode(), number, b"MIT-MAGIC-COOKIE-1", cookie))


def start_screen(base):
    """An X server that lets in only who has the cookie. Its /tmp is not that of this computer."""
    from Xlib import display, error  # pylint: disable=import-outside-toplevel
    subprocess.run(["mount", "-t", "tmpfs", "tmpfs", "/tmp"], check=True)
    os.mkdir("/tmp/.X11-unix")
    os.chmod("/tmp/.X11-unix", 0o1777)
    own = entry(guid.LOCAL, DISPLAY[1:].encode(), os.urandom(16))
    for path, owner, data in (("/run/server-cookie", XSERVER, own), (
            "/run/cookies", 0, entry(guid.LOCAL, b"8", b"of another screen") + own)):
        with open(os.open(path, os.O_CREAT | os.O_WRONLY, 0o400), "wb") as file:
            file.write(data)
        os.chown(path, owner, owner)
    os.environ.update(DISPLAY=DISPLAY, XAUTHORITY="/run/cookies")
    server = subprocess.Popen(
        ["Xvfb", DISPLAY, "-screen", "0", f"{WIDTH}x{HEIGHT}x24", "-br", "-s", "0", "-noreset",
         "-nolisten", "tcp", "-extension", "GLX", "-auth", "/run/server-cookie"], user=XSERVER,
        group=XSERVER, extra_groups=[], stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def connect():
        try:
            return display.Display(DISPLAY)
        except (error.DisplayError, OSError):
            return None
    screen = base.wait_for(connect, 20)
    base.check("the virtual screen runs", screen and server.poll() is None)
    return screen, own


def guids():
    """The process ID of each live qubes-guid, by the name of its qube."""
    lines = subprocess.check_output(["ps", "-eww", "-o", "pid=,args="], text=True).splitlines()
    return {words[words.index("-N") + 1]: int(words[0]) for words in map(str.split, lines)
            if words[1].endswith("/qubes-guid")}


def advised(qube):
    return ADVICE[0] in qube.said() and f'{ADVICE[1]}{qube.name}"' in qube.said()


def places(cid):
    """The processes that see the private directory of this qubes-guid."""
    found = []
    for mounts in pathlib.Path("/proc").glob("[0-9]*/mountinfo"):
        try:
            if f"uid={lockdown.FIRST_GUID + cid}," in mounts.read_text():
                found.append(mounts.parts[2])
        except OSError:  # it has ended
            continue
    return found


def holds(qube, device):
    """Whether the runner of this qube has something open on this device."""
    found = []
    for link in pathlib.Path(f"/proc/{qube.runner.pid}/fd").iterdir():
        with contextlib.suppress(OSError):  # closed again
            found.append(link.stat().st_dev)
    return device in found


def run(base):  # pylint: disable=too-many-locals,too-many-statements
    from Xlib import X, XK  # pylint: disable=import-outside-toplevel
    from Xlib.ext import xtest  # pylint: disable=import-outside-toplevel
    check, wait_for = base.check, base.wait_for
    # Without it every check below that a qube is refused would prove nothing.
    check("qubes-guid is there", shutil.which("qubes-guid"))
    initrd = base.RUN / "window.cpio"  # Linux unpacks both archives
    initrd.write_bytes(b"".join(pathlib.Path(base.BUILD, name).read_bytes() for name in (
        "runner-initramfs.cpio", "window-initramfs.cpio")))
    base.FIX["initrd"] = str(initrd)

    def runs(qube):
        return qube.runner.poll() is None and subprocess.run(
            ["qubesdb-cmd", "-c", "read", "-d", qube.name, "/seen"], capture_output=True, text=True,
            check=False).stdout.strip() == qube.name

    def stop(qube):
        qube.runner.terminate()
        qube.ends("SIGTERM", 1, "")

    def refused(what, text, **options):
        qube = base.Qube("dark", windows=True, label="red", **options)
        qube.ends(what, 1, "dark was not started: " + text, 20)
        check("  and the runner says how to go on", advised(qube) and (
            'remove "window_memory"' in qube.said()) == ("window_memory" in options))
        check("  and neither the VM nor qubes-guid ran",
              not guids() and not qube.log.read_bytes())

    refused("no display", "DISPLAY", window_memory=64)
    os.environ["DISPLAY"] = DISPLAY
    refused("no cookie file", "XAUTHORITY is not set")
    screen, own = start_screen(base)
    root = screen.screen().root
    with mock.patch.dict(os.environ, DISPLAY=":6"):
        refused("no cookie for this screen", "/run/cookies has no cookie for the screen :6")
    paths = [path for path in os.environ["PATH"].split(":")
             if not os.path.exists(f"{path}/qubes-guid")]
    with mock.patch.dict(os.environ, PATH=":".join(paths)):
        refused("no qubes-guid", "qubes-guid is not in PATH")
    closed = base.replaced("qubes-guid", "exec REAL \"$@\"\n")
    closed.chmod(0o700)  # as if it was built in a private directory
    refused("its user may not start it", "qubes-guid cannot start: [Errno 13] Permission denied: "
            f"'{closed}/qubes-guid'", path=closed)
    base.Qube("a", windows=True).ends("no label", 1, "needs a label, the colour of the border: red")
    plain = base.Qube("plain", windows=False, label="red")  # as the runner advises
    check("without \"windows\" no qubes-guid starts", wait_for(lambda: runs(plain)) and not guids())
    stop(plain)

    def window(name):
        for found in root.query_tree().children:
            title = found.get_full_property(screen.intern_atom("WM_NAME"), X.AnyPropertyType)
            if title and title.value in (f"[{name}] hello", f"[{name}] hello".encode()):
                return found
        return None

    def right(name, border, inside):
        """Whether the window of this qube has only this border and these pixels inside."""
        if not (found := window(name)):
            return False
        place = found.get_geometry()
        data = root.get_image(place.x, place.y, place.width, place.height, X.ZPixmap,
                              0xffffffff).data
        pixels = [value & 0xffffff for (value,) in struct.iter_unpack("<I", data)]
        rows = [pixels[at:at + place.width] for at in range(0, len(pixels), place.width)]
        edge = {*rows[0], *rows[-1], *(row[0] for row in rows), *(row[-1] for row in rows)}
        # The border is 4 pixels wide, so do not look at the first 8.
        return edge == {border} and {p for row in rows[8:-8] for p in row[8:-8]} == inside

    # Not every computer has zenity. Only this test sees this one.
    os.mkdir("/run/extra")
    shutil.copy("/usr/bin/true", "/run/extra/zenity")
    subprocess.run(["mount", "-t", "overlay", "-o", "lowerdir=/run/extra:/usr/bin", "overlay",
                    "/usr/bin"], check=True)
    os.environ["SECRET_OF_ROOT"] = "invented"
    look = base.replaced("qubes-guid", """(exec 9<>/proc/self/fd/$ANYQUBE_WINDOWS) && echo writable
echo "the window memory:" $(grep flags /proc/self/fdinfo/$ANYQUBE_WINDOWS)
exec REAL "$@"
""")
    a = base.Qube("a", path=look, windows=True, label="red")
    b = base.Qube("b", windows=True, label="blue", window_memory=64)
    check("both windows have the border of their qube and its name",
          wait_for(lambda: right("a", 0xcc0000, {PICTURE}) and right("b", 0x3465a4, {PICTURE}), 30))
    pids = guids()
    check(f"each qube has its own qubes-guid: {pids}", pids.keys() == {"a", "b"})
    cids = {}
    for name, pid in pids.items():
        status = dict(line.split(":", 1) for line in pathlib.Path(
            f"/proc/{pid}/status").read_text().splitlines())
        user = int(status["Uid"].split()[0])
        cids[name] = user - lockdown.FIRST_GUID
        found = [status[key].split() for key in ("Uid", "Gid", "Groups", "CapPrm", "CapEff",
                                                 "NoNewPrivs")]
        check(f"it has a user of its own and no root rights: {found}", found == [
            [str(user)] * 4, [str(user)] * 4, [], ["0" * 16], ["0" * 16], ["1"]])
        check(f"  and a CID that it accepts: {cids[name]}", 3 <= cids[name] <= 32751)
        folder = pathlib.Path(f"/proc/{pid}/root/run/qubes")
        files = sorted(path.name for path in folder.iterdir())
        check(f"  and a directory with only its own files: {files}", files == [
            "appviewer.lock", "cookie", f"guid-running.{cids[name]}"])
        cookie = (folder / "cookie").stat()
        check("  and the cookie of this screen only, for itself only",
              (cookie.st_uid, cookie.st_mode & 0o777) == (user, 0o400)
              and (folder / "cookie").read_bytes() == own)
        check("  and no zenity, which could ask something", os.path.isfile("/usr/bin/zenity")
              and pathlib.Path(f"/proc/{pid}/root/usr/bin/zenity").is_char_device())
        check("  and no other process sees that directory", places(cids[name]) == [str(pid)])
    check("the cookie is not in the directory that all share",
          not os.path.exists("/run/qubes/cookie"))
    names = {line.split("=")[0] for line in pathlib.Path(
        f"/proc/{pids['b']}/environ").read_text().split("\0") if line}
    check(f"qubes-guid gets only what it needs from the environment of root: {names}", names == {
        "PATH", "DISPLAY", "XAUTHORITY", "ANYQUBE_WINDOWS", "LD_LIBRARY_PATH"})
    said = a.log.read_text(errors="replace")
    check("qubes-guid gets the window memory read-only, and cannot change that",
          re.search("the window memory: flags: 0[0-7]*0\r?\n", said) and "writable" not in said
          and "Permission denied" in said)
    memory = [str(link) for pid, link in base.holders()
              if link.name != "maps" and pid in base.processes("-nodefaults")]
    paths = [*memory, *(f"/proc/{pid}/root/run/qubes/cookie" for pid in pids.values())]

    def opened(user):
        return subprocess.check_output([sys.executable, "-c", OPEN, *paths], text=True, user=user,
                                       group=user, extra_groups=[]).split()
    check(f"root can open these: {paths}", opened(0) == paths and len(paths) >= 4)
    for name, cid in cids.items():
        check(f"  and the user of qubes-guid of {name} only its own cookie", opened(
            lockdown.FIRST_GUID + cid) == [f"/proc/{pids[name]}/root/run/qubes/cookie"])

    window("a").configure(width=300, height=200)
    check("what is not drawn yet is grey", wait_for(
        lambda: right("a", 0xcc0000, {PICTURE, GREY}), 10))

    # What qubes-guid would send to the qube if pasting worked.
    clipboard = pathlib.Path(f"/proc/{pids['a']}/root/run/qubes/qubes-clipboard.bin")
    clipboard.write_text("of the host")
    clipboard.chmod(0o666)
    window("a").set_input_focus(X.RevertToParent, X.CurrentTime)
    keys = [screen.keysym_to_keycode(key) for key in (XK.XK_Control_L, XK.XK_Shift_L, XK.XK_c,
                                                      XK.XK_v)]
    for kind, key in ((X.KeyPress, 0), (X.KeyPress, 1), (X.KeyPress, 2), (X.KeyRelease, 2),
                      (X.KeyPress, 3), (X.KeyRelease, 3), (X.KeyRelease, 1), (X.KeyRelease, 0)):
        xtest.fake_input(screen, kind, keys[key])
    screen.sync()
    check("the keys to copy and paste are normal keys", wait_for(
        lambda: a.log.read_bytes().decode(errors="replace").count(KEY) == 8, 10))
    time.sleep(0.5)
    said = a.log.read_bytes().decode(errors="replace")
    check("  and the qube is not asked for its clipboard and gets none",
          COPY not in said and PASTE not in said)
    check("  and what it sends without being asked goes nowhere",
          "received clipboard data when not requested" in said
          and clipboard.read_text() == "of the host"
          and screen.get_selection_owner(screen.intern_atom("CLIPBOARD")) == X.NONE)

    device = os.stat(f"/proc/{pids['a']}/root/run/qubes").st_dev
    check("the runner looks into the private directory", holds(a, device))
    os.kill(pids["a"], signal.SIGKILL)
    check("the runner says that the windows are gone", wait_for(lambda: GONE in a.said(), 10))
    time.sleep(2)
    check(f"  and says it once, in one line: {a.said()!r}", a.said().count("\n") == 1)
    check("  and the qube runs on", runs(a) and not window("a"))
    check("  and the cookie is gone", not places(cids["a"]) and not holds(a, device))
    check("  and the other qube keeps its window", right("b", 0x3465a4, {PICTURE}))
    stop(a)
    a = base.Qube("a", windows=True, label="black")
    check("a new start brings the window back", wait_for(lambda: right("a", 0, {PICTURE}), 30))
    subprocess.run(["qubesdb-cmd", "-c", "write", "-d", "b", "/stop", "off"], check=True)
    b.ends("the VM shuts down", 0, "")
    check("after that qubes-guid and the cookie are gone, which is no news",
          guids().keys() == {"a"} and not places(cids["b"]) and "windows" not in b.said())
    b = base.Qube("b", windows=True, label="yellow")
    check("b starts again", wait_for(lambda: right("b", 0xedd400, {PICTURE}), 30))
    cid = os.stat(f"/proc/{guids()['b']}").st_uid - lockdown.FIRST_GUID
    stop(b)
    check("after SIGTERM too", guids().keys() == {"a"} and not places(cid)
          and "windows" not in b.said())
    cid = os.stat(f"/proc/{guids()['a']}").st_uid - lockdown.FIRST_GUID
    check("the other one is still there", places(cid))
    waits = base.Qube("silent", windows=True, label="green")
    check("a qubes-guid waits for its qube", wait_for(
        lambda: runs(waits) and guids().keys() == {"a", "silent"}, 30))
    # The end of the VM ends the other one, but this one has only its death signal.
    for qube in a, waits:
        qube.runner.kill()
    check("after the runner is killed too, connected or not", wait_for(
        lambda: not guids() and not places(cid) and not base.processes(), 10))

    def changed(name, code):
        path = base.RUN / f"{name}.py"
        path.write_text("#!/usr/bin/env python3\nimport runpy, sys\n"
                        "sys.path.insert(0, '/mnt/runner')\nimport guid, lockdown\n"
                        f"{code}\nrunpy.run_path('/mnt/runner/run.py', run_name='__main__')\n")
        path.chmod(0o755)
        return path

    for what, code in (("mount", "lockdown.PRIVATE = '/nonexistent'"),
                       ("user", "lockdown.FIRST_GUID = 0x60000000")):
        refused(f"the {what} cannot be set", "qubes-guid cannot start: Exception occurred in preexec_fn",
                program=changed(what, code))
    (base.RUN / "private.conf").touch(0o600)
    refused("its user may not read its settings", "the user of qubes-guid cannot read /run/private",
            program=changed("private", "guid.CONFIG = '/run/private.conf'"))
    brief = base.Qube("brief", windows=True, label="green")
    check("the qube also runs on if qubes-guid ends just after it connected", wait_for(
        lambda: GONE in brief.said() or brief.runner.poll() is not None, 30) and runs(brief))
    stop(brief)
    base.Qube("dark", windows=True, label="red", path=base.replaced(
        "qubes-guid", "exit 127\n")).ends("qubes-guid misses a library", 1, "ended with code 127 "
        "before it connected to the qube; its own messages are in the log of --console", 30)
    quick = changed("quick", "guid.WAIT = 5")
    never = "its windows do not work: no window program in it answered within 5 seconds"
    silent = base.Qube("silent", program=quick, windows=True, label="green")
    silent.ends("nothing answers", 1, f"the VM was killed because {never}", 30)
    template = base.DISKS / "template"
    template.write_bytes(bytes(1 << 20))
    private = base.new_private("silent")
    silent = base.Qube("silent", program=quick, windows=True, label="green", private=private,
                       template=template, modules=shutil.copy(template, base.DISKS / "modules"))
    check("the VM runs", wait_for(lambda: runs(silent), 30))
    # The time for the windows starts only when the disk is ready.
    subprocess.run(["qubesdb-cmd", "-c", "write", "-d", "silent", "/ready", "say so"], check=True)
    subprocess.run(["qubesdb-cmd", "-c", "write", "-d", "silent", "/disk", "use it"], check=True)
    check("  and uses its private disk", wait_for(lambda: base.needs_recovery(private), 10))
    silent.ends("nothing answers", 1, f"the VM was stopped cleanly because {never}", 30)
    check("  and the runner says how to go on", advised(silent))
    check("  and the disk was stopped cleanly", not base.needs_recovery(private))
    check("  and qubes-guid is gone", not guids())
    private = base.new_private("slow")
    slow = base.Qube("slow", windows=True, label="green", private=private, template=template,
                     modules=base.DISKS / "modules")
    check("a qube with a private disk has a window", wait_for(
        lambda: right("slow", 0x73d216, {PICTURE}), 30))
    subprocess.run(["qubesdb-cmd", "-c", "write", "-d", "slow", "/disk", "use it"], check=True)
    check("  and uses its disk", wait_for(lambda: base.needs_recovery(private), 10))
    pid = guids()["slow"]
    device = os.stat(f"/proc/{pid}/root/run/qubes").st_dev
    frozen = base.processes("-nodefaults")
    for qemu in frozen:  # so that the stop lasts
        os.kill(qemu, signal.SIGSTOP)
    slow.runner.terminate()
    check("  and stops slowly", frozen and wait_for(lambda: "stopping the VM" in slow.said(), 10))
    os.kill(pid, signal.SIGKILL)
    time.sleep(2.5)  # the runner waits a second before it tells such news
    check("  and the end of qubes-guid is no news then", slow.runner.poll() is None
          and not guids() and "windows" not in slow.said())
    check("  and the cookie is gone at once", not holds(slow, device))
    for qemu in frozen:
        os.kill(qemu, signal.SIGCONT)
    slow.ends("SIGTERM", 0, "")
    check("  and that was no news until the end", "windows" not in slow.said())
    (base.RUN / "cookies-9").write_bytes(entry(guid.LOCAL, b"9", bytes(16)))
    with mock.patch.dict(os.environ, DISPLAY=":9", XAUTHORITY="/run/cookies-9"):
        base.Qube("dark", windows=True, label="red").ends(
            "a screen that is not there", 1, "the VM was killed because its windows do not work: "
            "qubes-guid for the screen :9 ended with code 1 before", 30)
