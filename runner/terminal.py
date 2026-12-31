# SPDX-License-Identifier: GPL-2.0-or-later
"""A terminal in a qube. command.py calls run(), which starts tmux in the terminal of the host.
In tmux this file runs once more, as a program, and connects tmux with a shell in the qube.
Both run as the user of the qube's qrexec-daemon. See docs/design.md."""
import os
import secrets
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import termios
import tty

BROKEN = 255  # like qrexec-client
SETTINGS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "terminal.conf")
# Runs in the qube. The link lets a later command find this terminal and change its size.
IN_QUBE = """
import os, pty, sys, termios, threading
rows, columns, link = int(sys.argv[1]), int(sys.argv[2]), sys.argv[3]
shell, terminal = pty.fork()
if not shell:
    termios.tcsetwinsize(0, (rows, columns))
    os.symlink(os.ttyname(0), link)
    os.environ["TERM"] = "screen-256color"
    os.execv("/bin/bash", ["-bash"])

def copy(source, target):
    try:
        while data := os.read(source, 65536):
            while data:
                data = data[os.write(target, data):]
    except OSError:
        pass

def typed():
    copy(0, terminal)
    os.kill(shell, 1)  # the session on the host has ended

threading.Thread(target=typed, daemon=True).start()
output = threading.Thread(target=copy, args=(terminal, 1), daemon=True)
output.start()
code = os.waitstatus_to_exitcode(os.waitpid(shell, 0)[1]) % 256
output.join(1)  # a program in the background can hold the terminal open
if os.path.lexists(link):
    os.unlink(link)
sys.exit(code)
"""


# tmux needs a description of the terminal with these two. It would only say so on the screen.
KNOWN = """import curses, sys
curses.setupterm()
sys.exit(not (curses.tigetstr("clear") and curses.tigetstr("cup")))"""


def letters():
    """Settings for tmux: a letter typed while scrolled back leads back and is not lost."""
    for letter in map(chr, [*range(0x21, 0x7f), *range(0xc0, 0x180)]):  # ASCII and Latin
        quote = '"' if letter == "'" else "'"
        yield (f"bind-key -T copy-mode {quote}{letter}{quote} "
               f"'send-keys -X cancel ; send-keys -H {letter.encode().hex(' ')}'\n")


def run(client, folder, name, user, environment):
    """Returns the exit code of the shell in the qube. The caller has given up root."""
    environment = {**environment, "TERM": os.environ.get("TERM", ""), "LANG": "C.UTF-8"}
    if subprocess.run([sys.executable, "-I", "-c", KNOWN], env=environment, check=False,
                      stderr=subprocess.DEVNULL).returncode:
        raise ValueError(f"tmux cannot use this terminal, TERM={environment['TERM']!r}. "
                         "TERM=xterm-256color works with most terminals")
    for file in __file__, SETTINGS:
        with open(file, "rb"):  # tmux would start without its settings
            pass
    before = termios.tcgetattr(0)
    place = tempfile.mkdtemp(prefix="terminal-", dir=folder)
    tmux = None

    def stop(*_):
        if tmux:
            tmux.terminate()  # and the session ends with it
    for number in signal.SIGHUP, signal.SIGTERM, signal.SIGINT:
        signal.signal(number, stop)
    try:
        with open(f"{place}/letters", "w", encoding="utf-8") as file:  # too long for arguments
            file.writelines(letters())
        # tmux would run "#(...)" in status-left, but check_name does not allow such a name.
        tmux = subprocess.Popen(
            ["tmux", "-S", f"{place}/socket", "-f", SETTINGS, "-f", f"{place}/letters",
             "new-session",
             sys.executable, "-I", os.path.abspath(__file__), client, folder, name, user,
             f"{place}/code", ";", "set", "status-left", f" qube {name} "],
            env=environment, cwd="/")
        tmux.wait()
        try:  # tmux itself does not tell how its program ended
            with open(f"{place}/code", encoding="ascii") as file:
                code = int(file.read())
        except (OSError, ValueError):
            code = BROKEN
    finally:
        try:
            termios.tcsetattr(0, termios.TCSAFLUSH, before)
        except termios.error:  # it was closed
            pass
        shutil.rmtree(place, ignore_errors=True)
    if code == BROKEN:
        print(f"command.py: the connection to {name} broke", file=sys.stderr)
    return code


def inside(client, folder, name, user, result):
    """Runs in tmux. qrexec does not pass on the size, so another command sets it."""
    def qube(command, **options):
        return subprocess.Popen([client, f"--socket-dir={folder}", "-d", name,
                                 f"{user}:{command}"], **options)
    link = f"/tmp/.anyqube-terminal-{secrets.token_hex(16)}"
    tty.setraw(0)  # every key goes to the qube
    size = os.get_terminal_size(0)
    shell = qube("exec " + shlex.join(
        ["python3", "-I", "-c", IN_QUBE, str(size.lines), str(size.columns), link]))
    while True:
        try:
            code = shell.wait(0.3)
            break
        except subprocess.TimeoutExpired:
            now = os.get_terminal_size(0)
        if now != size:  # fails while the shell is still starting, and is then repeated
            change = qube(f"stty -F {link} rows {now.lines} cols {now.columns}",
                          stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL)
            try:
                size = size if change.wait(10) else now
            except subprocess.TimeoutExpired:
                change.kill()
                change.wait()
    try:
        with open(result, "w", encoding="ascii") as file:
            file.write(str(code % 256))
    except FileNotFoundError:  # the qube has ended, and the runner has removed its directory
        pass


if __name__ == "__main__":
    inside(*sys.argv[1:])
