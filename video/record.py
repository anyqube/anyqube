#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Records video/try.gif: types the commands of the guide in README.md on a virtual screen, in a
fresh copy of this checkout, and never touches your desktop or your qubes. If a step fails, it names
that step, stops the qube and keeps the old video. See DEVELOPMENT.md."""
import contextlib
import json
import os
import pathlib
import shutil
import signal
import struct
import subprocess
import sys
import textwrap
import time

import guide

TOP, WORK = guide.TOP, guide.TOP / "build/video"
QUBE, HOME = "test-qube", pathlib.Path("/home/you")
DISPLAY, WIDTH, HEIGHT, RATE = ":77", 960, 600, 10
STRIP, LINE, LINES = 104, 56, 2  # height of the subtitles, and how much text fits
BLUE, YELLOW = "0x1f4e9c", "0xffd75f"
NEEDED = {"ffmpeg": "ffmpeg", "xdotool": "xdotool", "openbox": "openbox", "xterm": "xterm",
          "xvfb": "Xvfb"}
DNF = "grep -lxE 'dnf5?' /proc/[0-9]*/comm 2> /dev/null"  # the template has no pgrep
SHORT = 1.5  # seconds that are left of a waiting time
REST = 2  # seconds to look at a result
ENVIRONMENT = {"HOME": str(HOME), "PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "LANG": "C.UTF-8",
               "DISPLAY": DISPLAY, "XAUTHORITY": "/tmp/cookies"}
# The ~/.bashrc of the recording. One line for each prompt, with the exit code of the command before it.
SHELL = r"""PS1='you@ubuntu:\w$ ' PROMPT_COMMAND='echo $? >> "$STATE"'""" + "\n"
# Not the sources of this computer: they can show its country. And no hooks that change something else.
SOURCES = "".join("""Types: deb
URIs: http://{host}.ubuntu.com/ubuntu/
Suites: {suites}
Components: main restricted universe multiverse
Signed-By: /usr/share/keyrings/ubuntu-archive-keyring.gpg

""".format(host=host, suites=suites) for host, suites in (
    ("archive", "resolute resolute-updates"), ("security", "resolute-security")))


class Failed(Exception):
    """A step of the guide did not work. The text says which one, and why."""


# Outside, as the user ---------------------------------------------------------------------------

def refuse():
    """Why this computer cannot record, or None."""
    missing = [name for name, program in NEEDED.items() if not shutil.which(program)]
    if missing:
        return f"these packages are missing: sudo apt install {' '.join(missing)}"
    if os.geteuid() == 0:
        return "run this without sudo"
    if not os.path.exists("/dev/kvm"):
        return "this computer has no KVM"
    if subprocess.run([TOP / "tests/runner/guard.sh"], check=False).returncode:
        return "it needs an Ubuntu without a running qube"
    if subprocess.run(["sudo", "-n", "true"], check=False, stderr=subprocess.DEVNULL).returncode:
        return "sudo must not ask for a password here, because nobody could type it"
    return None


def prepare(address):
    """A home folder, and in it a repository with the files of this checkout, also of those that are
    not committed yet. git finds it where the guide names the address on GitHub."""
    if WORK.exists():
        shutil.rmtree(WORK)  # of an earlier recording
    copy = WORK / "home/.source"
    copy.mkdir(parents=True)
    names = subprocess.run(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
                           cwd=TOP, check=True, capture_output=True, text=True).stdout
    for name in filter(None, names.split("\0")):
        if (TOP / name).is_file():
            (copy / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(TOP / name, copy / name)
    git = ["git", "-c", "init.defaultBranch=main", "-c", "user.name=you", "-c",
           "user.email=you@example.org", "-c", "commit.gpgSign=false"]
    for words in ["init", "-q"], ["add", "--all", "--force"], ["commit", "-q", "-m", "Anyqube"]:
        subprocess.run([*git, *words], cwd=copy, check=True)
    (WORK / "home/.gitconfig").write_text(
        f'[url "file://{HOME}/.source"]\n\tinsteadOf = {address}\n', encoding="utf-8")
    (WORK / "home/.bashrc").write_text(SHELL, encoding="utf-8")
    if packages := os.environ.get("PACKAGES"):
        shutil.copytree(packages, WORK / "home/packages")


def picture(number, kind, text):
    """The filters that write the text of a part: a subtitle below the screen, or a title over all."""
    drawn = f"pad={WIDTH}:{HEIGHT + STRIP}:0:0:{BLUE}"
    if kind == "card":
        lines = textwrap.wrap(text, 28)
        top = (HEIGHT + STRIP - 64 * len(lines)) // 2
        words = [(line, 48, "white", f"x=(w-text_w)/2:y={top + 64 * row}")
                 for row, line in enumerate(lines)]
        drawn += f",drawbox=color={BLUE}:t=fill"
    else:
        words = [(line, 26, "white", f"x=20:y={HEIGHT + 10 + 36 * row}")
                 for row, line in enumerate(textwrap.wrap(text, LINE))]
    if kind == "waiting":
        words.append(("waiting time, shortened", 16, YELLOW,
                      f"x=w-text_w-12:y={HEIGHT + STRIP - 24}"))
    for row, (line, size, colour, place) in enumerate(words):
        path = WORK / f"text{number}-{row}"  # ffmpeg shows a line break as a box, so one line each
        path.write_text(line, encoding="utf-8")
        drawn += (f",drawtext=font=DejaVu Sans:fontsize={size}:fontcolor={colour}:{place}:"
                  f"y_align=font:expansion=none:textfile={path}")
    return drawn


def encode(text):
    """Shortens the waiting times and makes the picture. Replaces the old one only at the end."""
    parts, filters = json.loads((WORK / "home/parts.json").read_text(encoding="utf-8")), []
    length = float(subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0",
         WORK / "home/raw.mkv"], check=True, capture_output=True, text=True).stdout)
    # ffmpeg does not say when it began, but it ended with the last part.
    late = max(0, length - parts[-1][1])
    parts = [(start + late, end + late, kind, words) for start, end, kind, words in parts]
    seconds = 0
    for number, (start, end, kind, words) in enumerate(parts):
        faster = max(1, (end - start) / SHORT) if kind == "waiting" else 1
        seconds += (end - start) / faster
        filters.append(
            f"[0:v]trim={start:.2f}:{end:.2f},setpts=(PTS-STARTPTS)/{faster:.3f},fps={RATE},"
            f"{picture(number, kind if faster > 1 or kind == 'card' else '', words)}[p{number}]")
    whole = "".join(f"[p{number}]" for number in range(len(parts)))
    filters += [f"{whole}concat=n={len(parts)},split[a][b]", "[a]palettegen=max_colors=64[colors]",
                "[b][colors]paletteuse=dither=none:diff_mode=rectangle"]
    new = WORK / "new.gif"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-i", WORK / "home/raw.mkv",
                    "-filter_complex", ";".join(filters), new], check=True,
                   stdin=subprocess.DEVNULL)  # else it stops when it runs in the background
    data = new.read_bytes()
    if len(data) > guide.LARGEST:
        raise Failed(f"the video has {len(data)} bytes, more than {guide.LARGEST}: {new}")
    if "PACKAGES" in os.environ:
        print(f"Only a trial, because of PACKAGES: {new}, {len(data)} bytes, {seconds:.0f} seconds")
        return
    note = WORK / "new.txt"
    note.write_text(guide.shown(text, data), encoding="utf-8")
    new.replace(guide.VIDEO)
    note.replace(guide.SHOWN)
    print(f"{guide.VIDEO}: {len(data)} bytes, {seconds:.0f} seconds")


def main():
    if reason := refuse():
        return f"no video was recorded: {reason}"
    try:
        text = (TOP / "README.md").read_text(encoding="utf-8")
        prepare(guide.commands(text)["download"][0].split()[-1])
        # All that starts in there ends with it, and its mounts stay in there.
        done = subprocess.run(
            ["sudo", "-n", "unshare", "--mount", "--propagation", "private", "--pid", "--fork",
             "--kill-child", "--mount-proc", sys.executable, "-B", __file__, "--inside",
             str(os.getuid()), str(os.getgid())], check=False).returncode
        if done:
            return "the old video was kept"
        encode(text)
    except (Failed, ValueError, OSError, subprocess.SubprocessError) as error:
        return f"the old video was kept: {error}"
    except KeyboardInterrupt:
        return "the old video was kept"
    return 0


# Inside, as root, in namespaces of our own ------------------------------------------------------

class Recorder:
    """The virtual screen, and what is typed on it."""

    def __init__(self, user, group):
        self.person = {"user": user, "group": group, "extra_groups": [], "cwd": HOME,
                       "env": ENVIRONMENT}
        self.children, self.parts, self.windows = [], [], {}
        self.text, self.began, self.step = "", None, "the virtual screen"

    def spawn(self, *command, env=None, **options):
        child = subprocess.Popen(command, **{**self.person, "env": {**ENVIRONMENT, **(env or {})},
                                             "stdin": subprocess.DEVNULL, **options})
        self.children.append(child)
        return child

    def call(self, *command):
        """The exit code and the output of a program that the video does not show."""
        done = subprocess.run(command, **self.person, stdin=subprocess.DEVNULL, check=False,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                              errors="replace", timeout=90)
        return done.returncode, done.stdout.strip()

    def in_qube(self, script):
        return self.call("anyqube/bin/anyqube", "run", QUBE, "sh", "-c", script)

    def xdotool(self, *words):
        return self.call("xdotool", *map(str, words))[1].split()

    def until(self, what, test, seconds):
        end = time.monotonic() + seconds
        while not (found := test()):
            if time.monotonic() > end:
                raise Failed(f"{what}: not after {seconds} seconds")
            time.sleep(0.2)
        return found

    def part(self, kind=""):
        """The next part of the video begins now."""
        now = time.monotonic() - self.began
        if self.parts:
            self.parts[-1][1] = now
        self.parts.append([now, now, kind, self.text])

    @contextlib.contextmanager
    def waiting(self):
        self.part("waiting")
        yield
        self.part()

    def say(self, text, kind=""):
        """A new subtitle or title. Nothing else moves until a slow reader has read it."""
        self.text = text
        self.part(kind)
        time.sleep(guide.pause(text))

    def card(self, title):
        self.say(title, "card")

    def start(self):
        cookie = struct.pack(">H", 65535) + b"".join(
            struct.pack(">H", len(field)) + field
            for field in (b"", DISPLAY[1:].encode(), b"MIT-MAGIC-COOKIE-1", os.urandom(16)))
        path = pathlib.Path(ENVIRONMENT["XAUTHORITY"])
        path.touch(mode=0o600)
        path.write_bytes(cookie)
        os.chown(path, self.person["user"], self.person["group"])
        self.spawn("Xvfb", DISPLAY, "-screen", "0", f"{WIDTH}x{HEIGHT}x24", "-s", "0", "-noreset",
                   "-nolisten", "tcp", "-extension", "GLX", "-auth", path, stderr=subprocess.DEVNULL)
        self.until("the virtual screen starts",
                   lambda: self.call("xdotool", "getmouselocation")[0] == 0, 20)
        self.spawn("openbox", "--sm-disable", stderr=subprocess.DEVNULL)
        self.xdotool("mousemove", WIDTH - 60, HEIGHT - 60)
        self.terminal("first terminal", 0, 0, 14)
        raw = HOME / "raw.mkv"
        self.spawn("ffmpeg", "-loglevel", "error", "-f", "x11grab", "-framerate", str(RATE),
                   "-video_size", f"{WIDTH}x{HEIGHT}", "-i", DISPLAY, "-c:v", "libx264", "-qp", "0",
                   "-preset", "ultrafast", raw, stdin=subprocess.PIPE)
        self.until("the recording starts", lambda: raw.exists() and raw.stat().st_size, 20)
        self.began = time.monotonic()

    # Windows of Ubuntu

    def state(self, name):
        """The exit codes so far, one for each prompt."""
        with contextlib.suppress(FileNotFoundError):
            return pathlib.Path(f"/tmp/{name}.state").read_text(encoding="utf-8").split()
        return []

    def said(self, name):
        with contextlib.suppress(FileNotFoundError):
            return pathlib.Path(f"/tmp/{name}.log").read_bytes().decode(errors="replace")
        return ""

    def terminal(self, name, x, y, rows):
        """The programs in it see a real terminal, and script keeps what they write."""
        self.spawn("xterm", "-T", f"Ubuntu: {name}", "-fa", "DejaVu Sans Mono", "-fs", "10",
                   "-bg", "#300a24", "-fg", "white", "-geometry", f"88x{rows}", "-e", "script",
                   "-qfc", "bash", f"/tmp/{name}.log",
                   env={"STATE": f"/tmp/{name}.state"})
        self.until(f"the {name} opens", lambda: self.state(name), 20)
        self.window(name, f"^Ubuntu: {name}$", x, y)

    def window(self, name, title, x, y):
        """Finds a window, moves it and remembers it."""
        found = self.until(f"the window {name} opens", lambda: self.xdotool(
            "search", "--onlyvisible", "--name", title), 60)
        self.windows[name] = found[-1]
        time.sleep(0.5)  # a window of a qube has its size now
        self.xdotool("windowmove", found[-1], x, y)

    def place(self, name):
        """Its left, top, width and height."""
        lines = self.xdotool("getwindowgeometry", "--shell", self.windows[name])
        values = dict(line.split("=") for line in lines if "=" in line)
        return [int(values[key]) for key in ("X", "Y", "WIDTH", "HEIGHT")]

    def move(self, x, y, seconds=0.6):
        """The mouse, so that one can follow it."""
        at = dict(word.split(":") for word in self.xdotool("getmouselocation") if ":" in word)
        steps = max(1, int(seconds * RATE))
        for step in range(1, steps + 1):
            self.xdotool("mousemove", *(int(old + (new - old) * step / steps) for old, new in (
                (int(at["x"]), x), (int(at["y"]), y))))
            time.sleep(1 / RATE)

    def click(self, name):
        x, y, width, height = self.place(name)
        self.move(x + width * 3 // 4, y + height * 3 // 4)
        self.xdotool("click", 1)

    def type(self, text):
        self.xdotool("type", "--delay", min(35, 3000 // len(text)), "--", text)
        time.sleep(0.4)
        self.xdotool("key", "Return")

    def run(self, name, command, seconds, meanwhile=lambda: None, rest=REST):
        """Types a command into a terminal of Ubuntu and waits for its good end."""
        self.step = command
        count = len(self.state(name))
        self.type(command)
        meanwhile()
        time.sleep(0.5)
        if len(self.state(name)) == count:
            with self.waiting():
                self.until(command, lambda: len(self.state(name)) > count, seconds)
        if self.state(name)[count] != "0":
            raise Failed(f"it ended with code {self.state(name)[count]}")
        time.sleep(rest)

    # The steps of the guide

    def install(self, blocks):
        for place, text in (
                ("packages", "Your Ubuntu asks for the password and downloads packages"),
                ("download", "Download Anyqube"),
                ("PATH", "Add the command anyqube"),
                ("build", "Build it. This downloads Fedora once")):
            self.say(text)
            for command in blocks[place]:
                silent = place == "PATH" or command.startswith("cd ")
                self.run("first terminal", command, 1800, rest=0.5 if silent else REST)

    def create_and_start(self, commands):
        create, start = commands
        self.say("Create a qube")
        self.run("first terminal", create, 60)
        self.say("Start it. Ubuntu may ask for your password")
        self.step = start
        count = len(self.state("first terminal"))
        self.type(start)
        time.sleep(1)
        with self.waiting():
            self.until("windows can open", lambda: "can now open windows" in self.said(
                "first terminal") or len(self.state("first terminal")) > count, 300)
        if len(self.state("first terminal")) > count:
            raise Failed("the qube has ended")
        time.sleep(REST)

    def open_window(self, commands):
        [self.step] = commands
        self.say("Second terminal: open a Fedora window")
        self.terminal("second terminal", 0, 330, 8)
        self.click("second terminal")
        self.type(self.step)
        with self.waiting():
            self.window("Fedora", rf"^\[{QUBE}\] ", 440, 130)
        time.sleep(1)
        self.say("Border and name show its qube")
        x, y, width, _ = self.place("Fedora")
        self.move(x + 60, y - 10)
        self.move(x + width - 60, y - 10, 1)
        time.sleep(0.5)

    def use_fedora(self, commands):
        install, eyes = commands
        self.say("Install xeyes in the Fedora window")
        self.step = install
        self.click("Fedora")
        self.type(install)
        with self.waiting():  # until dnf reads the answer; system call 0 is read, of file 0 here
            self.until("dnf asks", lambda: self.in_qube(
                f"for one in $({DNF}); do sudo grep -q '^0 0x0 ' ${{one%comm}}syscall && exit; done; "
                "exit 1")[0] == 0, 300)
        time.sleep(REST)
        self.type("y")
        with self.waiting():
            self.until("dnf ends", lambda: self.in_qube(
                f"[ -z \"$({DNF})\" ] && command -v xeyes")[0] == 0, 300)
        time.sleep(REST)
        self.say("Run it: the eyes follow the mouse")
        self.step = eyes
        self.type(eyes)
        self.window("eyes", rf"^\[{QUBE}\] .*eyes", 720, 60)
        x, y, width, height = self.place("eyes")
        for across, down in (0.1, 0.9), (0.5, 0.1), (0.9, 0.9), (0.5, 0.5):
            self.move(x + int(width * across), y + int(height * down))
        x, y, width, height = self.place("Fedora")
        self.move(x + width // 3, y + height // 2)
        self.move(x + width // 3, y + height - 20)
        time.sleep(0.5)

    def close_and_stop(self):
        self.say("Close the windows. Ctrl-C stops the qube")
        for name in "eyes", "Fedora":
            self.step = f"close the window {name}"
            self.xdotool("windowactivate", "--sync", self.windows[name])
            time.sleep(0.5)
            self.xdotool("key", "alt+F4")
            self.until("it closes", lambda name=name: self.windows[name] not in self.xdotool(
                "search", "--onlyvisible", "--name", rf"^\[{QUBE}\] "), 20)
            time.sleep(0.5)
        self.step = "Ctrl-C"
        self.click("first terminal")
        count = len(self.state("first terminal"))
        self.xdotool("key", "ctrl+c")
        time.sleep(1)
        with self.waiting():
            self.until("the qube stops", lambda: len(self.state("first terminal")) > count, 100)
        if self.state("first terminal")[count] != "0":
            raise Failed("the qube did not stop cleanly")
        time.sleep(REST)

    def delete(self, commands):
        show, delete = commands
        self.say("xeyes is gone. Delete the qube too")
        self.run("first terminal", show, 20)

        def answer():
            self.until("it asks", lambda: "Type yes to delete" in self.said("first terminal"), 20)
            time.sleep(REST)
            self.type("yes")
        self.run("first terminal", delete, 20, answer)
        if list(HOME.glob(".local/share/anyqube/*")):
            raise Failed("files of the qube are left")
        self.say("Remove Anyqube: its folder, and its .bashrc line")

    def story(self, text):
        """The whole guide, as its text in README.md has it."""
        blocks = guide.commands(text)
        title, install, start, program, tidy = guide.titles(text)
        self.card(title)
        self.card(install)
        self.install(blocks)
        self.card(start)
        self.create_and_start(blocks["create and start"])
        self.card(program)
        self.open_window(blocks["second terminal"])
        self.use_fedora(blocks["window of Fedora"])
        self.card(tidy)
        self.close_and_stop()
        self.delete(blocks["tidy up"])

    def finish(self):
        self.part()
        self.parts.pop()
        ffmpeg = self.children[-1] if self.children[-1].args[0] == "ffmpeg" else next(
            child for child in self.children if child.args[0] == "ffmpeg")
        ffmpeg.communicate(b"q", timeout=60)
        if ffmpeg.returncode:
            raise Failed(f"ffmpeg ended with code {ffmpeg.returncode}")
        (HOME / "parts.json").write_text(json.dumps(self.parts), encoding="utf-8")

    def end(self):
        """Stops a qube that still runs, as at a failed step. The shell in its terminal would not
        pass on that the terminal closes, so the runner itself is asked. What is left after that
        ends with our process namespace."""
        for pid in runners():
            os.kill(pid, signal.SIGTERM)
        try:
            self.until("the qube stops", lambda: not runners(), 150)
        except Failed as error:
            print(f"The qube was killed: {error}. If tests then refuse to start, see /run/qubes")
        for child in self.children[::-1]:
            child.kill()


def runners():
    """Each runner of a qube in our process namespace, so only ours. A dead one has no arguments."""
    found = []
    for path in pathlib.Path("/proc").glob("[0-9]*/cmdline"):
        with contextlib.suppress(OSError):  # it has ended
            if any(word.endswith(b"/runner/run.py") for word in path.read_bytes().split(b"\0")):
                found.append(int(path.parent.name))
    return found


def hide():
    """The recording must not show the name of a real user, and not see their files. What apt does in
    it stays in memory, so this computer does not change."""
    for command in (["mount", "--bind", WORK / "home", "/mnt"],
                    ["mount", "-t", "tmpfs", "-o", "mode=755", "tmpfs", "/home"],
                    ["mkdir", HOME], ["mount", "--move", "/mnt", HOME],
                    ["mount", "-t", "tmpfs", "-o", "mode=1777", "tmpfs", "/tmp"],
                    ["mkdir", "-m", "1777", "/tmp/.X11-unix"]):
        subprocess.run(command, check=True)
    for name in "lib", "cache":
        layer = pathlib.Path("/tmp/var") / name
        for folder in "upper", "work":
            (layer / folder).mkdir(parents=True)
        subprocess.run(["mount", "-t", "overlay", "-o", f"lowerdir=/var/{name},upperdir={layer}/upper,"
                        f"workdir={layer}/work", "overlay", f"/var/{name}"], check=True)
    for name in "apt.conf.d", "sources.list.d":
        subprocess.run(["mount", "-t", "tmpfs", "-o", "mode=755", "tmpfs", f"/etc/apt/{name}"],
                       check=True)
    if os.path.exists("/etc/apt/sources.list"):
        subprocess.run(["mount", "--bind", "/dev/null", "/etc/apt/sources.list"], check=True)
    pathlib.Path("/etc/apt/sources.list.d/ubuntu.sources").write_text(SOURCES, encoding="utf-8")


def check_packages(commands):
    """Stops if apt would install or upgrade something: the recording must not change the computer."""
    [install] = [command for command in commands if " install " in command]
    subprocess.run(["apt-get", "-qq", "update"], check=True)
    plan = subprocess.run(["apt-get", "--simulate", "install", *install.split(" install ")[1].split()],
                          check=True, capture_output=True, text=True).stdout
    if changed := [line.split()[1] for line in plan.splitlines() if line.startswith(("Inst", "Remv"))]:
        raise Failed(f"apt would change {', '.join(changed)}. Run the apt commands of the guide first")


def inside(user, group):
    text = (TOP / "README.md").read_text(encoding="utf-8")
    for number in signal.SIGTERM, signal.SIGHUP:
        signal.signal(number, signal.default_int_handler)
    os.umask(0o022)
    hide()
    os.chdir(HOME)
    if (HOME / "packages").exists():
        ENVIRONMENT["PACKAGES"] = str(HOME / "packages")
    recorder = Recorder(user, group)
    try:
        recorder.step = "the packages of the guide"
        check_packages(guide.commands(text)["packages"])
        recorder.step = "the virtual screen"
        recorder.start()
        recorder.story(text)
        recorder.step = "the end of the recording"
        recorder.finish()
    except (Failed, OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        for name in "first terminal", "second terminal":
            print(f"--- {name}:\n{recorder.said(name)[-1500:]}")
        return f"FAIL: the step \"{recorder.step}\" did not work: {error}"
    except KeyboardInterrupt:
        return "stopped"
    finally:
        recorder.end()
    return 0


if __name__ == "__main__":
    sys.exit(inside(*map(int, sys.argv[2:])) if sys.argv[1:2] == ["--inside"] else main())
