# SPDX-License-Identifier: GPL-2.0-or-later
"""./bin/anyqube starts and uses two Fedora qubes, as a person who calls the real sudo. The checkout
is in a home folder that only this person can open. Called by check_disks.py."""
import contextlib
import os
import pathlib
import shutil
import subprocess
import termios

import check_guid
import check_xterm

HOME = pathlib.Path("/mnt/build/anyqube-home")
TOP = HOME / "checkout"
USB = pathlib.Path("/run/usb")


def keep_logs(t):
    """In this copy the runner writes the console to /run/NAME.log, and the journal reaches it as in
    the other tests. check() keeps those files if a test fails. The rest stays what "make" built."""
    runner, before = TOP / "runner/run.py", "open(options.console,"
    text = runner.read_text(encoding="utf-8")
    t.check("the test can tell the runner where to write the console", text.count(before) == 1)
    runner.write_text(text.replace(before, 'open(f"/run/{name}.log",'), encoding="utf-8")
    files, units = pathlib.Path("tests/runner/fedora-files/etc"), "etc/systemd/system"
    extra = t.RUN / "journal/files"
    wants = extra / units / "multi-user.target.d/50_test.conf"
    wants.parent.mkdir(parents=True)
    wants.write_text("[Unit]\nWants=anyqube-journal.service\n", encoding="utf-8")
    shutil.copy(files / "anyqube-journal.sh", extra / "etc")
    shutil.copy(files / "systemd/system/anyqube-journal.service", extra / units)
    archive = subprocess.run("find files | cpio --create --format newc --quiet", shell=True,
                             cwd=extra.parent, stdout=subprocess.PIPE, check=True).stdout
    initrd = TOP / "build/programs/initrd"
    data = initrd.read_bytes()
    initrd.unlink()  # a link to the one that "make" built, which must not change
    initrd.write_bytes(data + archive)  # Linux unpacks both archives
    initrd.chmod(0o644)
    os.chown(initrd, os.stat(TOP).st_uid, os.stat(TOP).st_gid)


def edge(windows, name, atom, picture, gone):
    """The colour at the edge of the window with this name, or None. picture(window) gives one pixel
    of it. A window that was closed since windows was read, which gives an error of gone, is none."""
    for found in windows:
        try:
            if check_xterm.name_of(found, atom, gone) == name:
                return int.from_bytes(picture(found)[:3], "little")
        except gone:
            continue
    return None


def check_windows(t, person, anyqube):
    """The qube one has windows, as every qube without --no-windows."""
    from Xlib import X, display, error  # pylint: disable=import-outside-toplevel
    screen = display.Display(check_guid.DISPLAY)
    root = screen.screen().root

    def picture(window):
        place = window.get_geometry()
        return root.get_image(place.x + 1, place.y + 1, 1, 1, X.ZPixmap, 0xffffffff).data

    def corner():
        return edge(root.query_tree().children, "[one] hello", screen.intern_atom("WM_NAME"),
                    picture, (error.BadWindow, error.BadDrawable))
    # Not a shell: that of Fedora gives the window another title.
    client = subprocess.Popen([TOP / "bin/anyqube", "run", "one", "xterm", "-T", "hello",
                               "-e", "sleep", "1000"], **person)
    t.check("a window of Fedora opens with a red border", t.wait_for(
        lambda: corner() == 0xcc0000, 60))
    t.check("  and closes", anyqube("run", "one", "sh", "-c", "kill $(grep -lx xterm "
                                    "/proc/[0-9]*/comm | cut -d/ -f3)")[0] == 0
            and t.wait_for(lambda: corner() is None, 20))
    client.wait(20)
    found = anyqube("run", "one", "sudo", "-n", "id", "-u")
    t.check(f"sudo in the qube asks for no password: {found}", found[:2] == (0, b"0\n"))
    found = anyqube("run", "one", "sudo", "-n", "visudo", "-c")
    t.check(f"  and its rules are in order: {found}", found[0] == 0)
    found = anyqube("run", "one", "sudo", "-n", "runuser", "-u", "nobody", "--", "sh", "-c",
                    "id -un; sudo -n true; echo $?")
    t.check(f"  and refuse another user than ours: {found}", found[:2] == (0, b"nobody\n1\n"))
    # What dnf runs after each installation. There is no internet here to install something.
    actions = "/etc/dnf/libdnf5-plugins/actions.d/qubes-post-update.actions"
    found = anyqube("run", "one", "sudo", "-n", "sh", "-c",
                    f"grep '^post_transaction' {actions} | cut -d: -f5- | sh -x 2>&1")
    t.check(f"an installation shows no error of Qubes OS: {found}", b"PostInstall" in found[1]
            and not any(text in found[1] for text in (
                b"refused", b"FeaturesRequest", b"Failed to read")))


def run(t):  # pylint: disable=too-many-statements,too-many-locals
    """t is check_disks.py."""
    owner = os.stat("/mnt/build")
    person = {"user": owner.st_uid, "group": owner.st_gid, "extra_groups": [], "cwd": HOME,
              "env": {"HOME": str(HOME), "PATH": "/usr/bin:/bin", "TERM": "xterm-256color"}}

    def anyqube(*arguments, data=b""):
        done = subprocess.run([TOP / "bin/anyqube", *arguments], input=data, capture_output=True,
                              timeout=120, check=False, **person)
        return done.returncode, done.stdout, done.stderr

    def says(what, code, text, *arguments):
        found = anyqube(*arguments)
        t.check(f"{what}: {found}", found[0] == code and text in found[2])

    def window(*arguments, **options):
        """A terminal of the person, with this command in it."""
        screen = t.Screen()
        os.fchown(screen.theirs, owner.st_uid, -1)
        return screen, screen.start([TOP / "bin/anyqube", *arguments],
                                    **{**person, **options})

    def start(name, **options):
        screen, client = window("start", name, **options)
        screen.shows(f"start {name}", f"{name} is running with CID".encode(), 30)
        try:
            runs = t.wait_for(
                lambda: client.poll() is not None or anyqube("run", name, "true")[0] == 0, 150)
        finally:  # also if a command never returns
            screen.read()
            (t.RUN / f"{name}.err").write_bytes(screen.all)  # check() keeps it if a test fails
        t.check(f"  and Fedora in {name} runs commands", runs and client.poll() is None)
        t.check("  and its disk was clean", b"not stopped cleanly" not in screen.all)
        return screen, client

    def files():
        """Owner and rights of everything in the home folder, except what Python keeps."""
        return {path: (path.lstat().st_uid, path.lstat().st_mode)
                for path in (HOME, *HOME.rglob("*")) if "__pycache__" not in path.parts}

    subprocess.run(["mount", "-t", "devpts", "-o", "mode=620,ptmxmode=666", "devpts", "/dev/pts"],
                   check=True)  # see terminal() in check_disks.py
    check_guid.start_screen(t)
    cookies = pathlib.Path("/run/cookies-of-person")
    shutil.copy("/run/cookies", cookies)
    os.chown(cookies, owner.st_uid, owner.st_gid)
    subprocess.run(["mount", "--make-rshared", "/"], check=True)  # as on every Ubuntu
    shutil.rmtree(HOME, ignore_errors=True)  # of a test that was killed
    HOME.mkdir(mode=0o700)
    os.chown(HOME, owner.st_uid, owner.st_gid)
    subprocess.run(["mkdir", "-p", TOP / "build"], check=True, **person)
    subprocess.run(["cp", "-r", "/mnt/bin", "/mnt/runner", "/mnt/template", TOP],
                   check=True, **person)
    subprocess.run(["cp", "-al", "/mnt/build/programs", "/mnt/build/template", TOP / "build"],
                   check=True, **person)  # links, so it needs no space
    keep_logs(t)
    USB.mkdir()
    subprocess.run(["mount", "-t", "tmpfs", "-o", "mode=755", "usb-disk", USB], check=True)

    # What enter.sh makes, seen by a program that it starts. The caller has a strict umask.
    probe = TOP / "runner/probe.sh"
    probe.write_text("""#!/bin/bash
umask; cd /run/anyqube-files; stat -c '%a %U' . settings settings/one
findmnt -nro OPTIONS "$PWD"; findmnt -nro OPTIONS "$PWD/checkout"
echo "command: $ANYQUBE_COMMAND"\n""", encoding="utf-8")
    probe.chmod(0o755)
    made = subprocess.check_output(["unshare", "--mount", "bash", TOP / "runner/enter.sh", TOP,
                                    "one", "{}", "anyqube", "probe.sh"], text=True, umask=0o077).splitlines()
    probe.unlink()
    t.check(f"enter.sh sets the umask and the rights: {made}",
            made[:4] == ["0022", "755 root", "700 root", "644 root"])
    t.check("  and tells the runner how the user calls anyqube", made.pop() == "command: anyqube")
    options = [set(line.split(",")) for line in made[4:]]
    t.check("  and its mounts allow no device and no setuid, and the checkout no write",
            len(options) == 2 and all({"nosuid", "nodev"} <= found for found in options)
            and "ro" in options[1])

    for name, *options in ("one",), ("two", "--memory", "1G", "--no-network",
                                       "--no-windows"):
        done = anyqube("create", name, "--disk", "256M", *options)
        t.check(f"create {name}: {done}", done[0] == 0)
    before = files()
    says("an unknown name", 1, b"anyqube create three", "start", "three")
    says("a qube that does not run", 125, b"anyqube start one", "run", "one", "true")
    says("a start without a screen", 1, b"./bin/anyqube start --no-windows one", "start", "one")
    person["env"].update(DISPLAY=check_guid.DISPLAY, XAUTHORITY=str(cookies))
    one = start("one", cwd=USB)  # as from a folder on that disk
    # Nothing in between: xterm must work from the moment of this line.
    one[0].shows("one says when windows can open", b"can now open windows", 120)
    # As after the step "Install" of the guide, from any folder.
    found = subprocess.run(["anyqube", "run", "one", "echo", "by its name"], capture_output=True,
                           timeout=60, check=False, **{**person, "cwd": "/", "env": {
                               **person["env"], "PATH": f"{TOP}/bin:{person['env']['PATH']}"}})
    t.check(f"anyqube works through the PATH: {found}", found.stdout == b"by its name\n")
    # Without this line the runner would say the same, but only after 30 seconds.
    t.check("  because the qube said so",
            b"\nANYQUBE-INIT SESSION" in (t.RUN / "one.log").read_bytes())
    check_windows(t, person, anyqube)
    two = start("two")
    t.check("a qube without windows says nothing about them", b"windows" not in two[0].all)
    # Without these a failed test in CI would not show why Fedora takes no commands.
    t.check("the logs of both are kept", all(b"ANYQUBE-INIT READY" in (
        t.RUN / f"{name}.log").read_bytes() for name in ("one", "two")))
    found = anyqube("run", "one", "systemctl", "is-active", "anyqube-journal")
    t.check(f"  and the journal would be too: {found}", found[1] == b"active\n")
    says("a second start", 1, b"one is already running", "start", "one")
    says("  and how to end it", 1, b"sudo fuser -k -KILL /run/anyqube/one.lock", "start", "one")

    subprocess.run(["umount", USB], check=True)
    held = []
    for path in pathlib.Path("/proc").glob("[0-9]*/mountinfo"):
        with contextlib.suppress(OSError):  # it has ended
            if "usb-disk" in path.read_text(encoding="utf-8"):
                held.append(path)
    t.check(f"a disk that is unmounted while qubes run is really free: {held}", not held)

    words = ["a b", "$HOME", "it's", "*", "", "--", "-x", "ü\n;"]
    found = anyqube("run", "one", "sh", "-c", 'printf "%s\\0" "$@"; exit 7', "-", *words)
    t.check(f"the words arrive unchanged, and the exit code comes back: {found}",
            found == (7, "".join(f"{word}\0" for word in words).encode(), b""))
    found = anyqube("run", "one", "tee", "a b", data=b"\0\xff\r\n")
    t.check(f"input arrives: {found}", found == (0, b"\0\xff\r\n", b""))
    found = anyqube("run", "one", "ls", "-l", "a b")
    t.check(f"ls -l \"a b\": {found}", found[0] == 0 and b" 4 " in found[1]
            and found[1].endswith(b" a b\n"))
    found = anyqube("run", "one", "cat", "a b")
    t.check(f"output arrives: {found}", found == (0, b"\0\xff\r\n", b""))

    screen, client = window("terminal", "one")
    screen.shows("a terminal opens", b"$ ", 30)
    screen.type(b"echo I am $(id -un).\r")
    screen.shows("  as the normal user", b"I am user.")
    screen.type(b"exit 7\r")
    t.check(f"  and its exit code comes back: {client.wait(20)}", client.returncode == 7)
    screen.shows("  and tmux says so", b"[exited]")
    screen.restored()

    def close(screen):
        os.close(screen.ours)
        os.close(screen.theirs)

    def written(name):
        return anyqube("run", "one", "sh", "-c", f"echo kept > {name}")[0] == 0

    t.check("a file is written", written("first"))
    screen, client = one
    screen.type(b"\x03")
    t.check(f"Ctrl-C stops the qube cleanly: {client.wait(100)}", client.returncode == 0)
    screen.shows("  and says so", b"stopping the VM")
    t.check("  and the terminal has its old settings",
            termios.tcgetattr(screen.theirs) == screen.before)
    says("  and it is stopped", 125, b"one is not running", "run", "one", "true")
    t.check("  and the other one runs on", anyqube("run", "two", "echo", "on")[1] == b"on\n")

    screen, client = start("one")
    t.check("the file is still there", anyqube("run", "one", "cat", "first")[1] == b"kept\n")
    t.check("a second file is written", written("second"))
    close(screen)
    t.check("the terminal is closed, and the qube stops", t.wait_for(
        lambda: not t.alive("one") and t.lock_free("one"), 100))
    client.wait(20)
    t.check("  and the other one runs on", anyqube("run", "two", "echo", "on")[1] == b"on\n")
    screen, client = start("one")
    found = anyqube("run", "one", "cat", "second")
    t.check(f"the second file is still there: {found}", found[1] == b"kept\n")

    screen.type(b"\x03")
    two[0].type(b"\x03")
    t.check(f"both stop: {client.wait(100)} {two[1].wait(100)}",
            client.returncode == two[1].returncode == 0)
    after = files()
    changed = {str(path) for path in before.keys() | after.keys()
               if before.get(path) != after.get(path)}
    t.check(f"no rights or owners changed, and no file came: {changed}", not changed)
    roots = [str(path) for path in HOME.rglob("*") if path.lstat().st_uid != owner.st_uid]
    t.check(f"no file belongs to root: {roots}", not roots)
    left = list(pathlib.Path("/run/anyqube-files").iterdir())
    t.check(f"only an empty folder stays in /run: {left}", not left)
    shutil.rmtree(HOME)
