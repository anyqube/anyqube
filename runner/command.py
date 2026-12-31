#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Runs a command in a running qube, as its normal user, or opens a terminal there. Only root
may use this.

Input, output and exit code are those of the command. 125 means that it could not start,
255 that the connection broke before it ended."""
import argparse
import os
import shutil
import sys
import time

import lockdown
import run
import terminal

WAIT = 60  # seconds for Fedora to start


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name", metavar="NAME", help="name of the qube")
    parser.add_argument("command", metavar="COMMAND", nargs="?",
                        help="one argument, for the shell there")
    parser.add_argument("--root", action="store_true", help="run it as root in the qube")
    parser.add_argument("--terminal", action="store_true", help="open a terminal; needs tmux. "
                        "It is a session of tmux, a program that draws the terminal in your "
                        "window; its keys are switched off. You cannot scroll back to earlier "
                        "output. For long output use COMMAND | more, which only goes forwards, or "
                        "COMMAND > FILE and then nano FILE. In a window like those of GNOME the "
                        "mouse wheel sends arrow keys, so at a prompt it brings up earlier "
                        "commands, not earlier output")
    options = parser.parse_args()
    if options.terminal == (options.command is not None):
        parser.error("give either COMMAND or --terminal")
    account = "root" if options.root else "user"
    try:
        if os.geteuid() != 0:
            raise run.Refused("only root may do this")
        if options.terminal and not (os.isatty(0) and os.isatty(1)):
            raise run.Refused("input and output must be a terminal")
        # In one row tmux does not show the name of the qube, and the qube could draw a false one.
        if options.terminal and os.get_terminal_size(0).lines < 2:
            raise run.Refused("the terminal must have at least 2 rows")
        if options.terminal and not shutil.which("tmux"):
            raise run.Refused("tmux is not in PATH")
        folder = f"{lockdown.QREXEC}/{run.check_name(options.name)}"
        client = shutil.which("qrexec-client")
        if not client:
            raise run.Refused("qrexec-client is not in PATH")
        end = time.monotonic() + WAIT
        while True:  # the socket appears when the agent in the qube has answered
            try:
                user = os.lstat(folder).st_uid
            except FileNotFoundError:
                raise run.Refused(f"{options.name} is not running") from None
            if os.path.exists(f"{folder}/qrexec.{options.name}"):
                break
            if time.monotonic() > end:
                raise run.Refused(f"{options.name} does not answer")
            time.sleep(0.1)
        # From here on this process has only the rights of the qube's own qrexec-daemon.
        lockdown.become_qrexec(user)
        if options.terminal:
            return terminal.run(client, folder, options.name, account, run.qrexec_environment())
    except (ValueError, OSError) as error:
        print(f"command.py: {error}", file=sys.stderr)
        return 125
    # A terminal obeys control characters, and the qube chooses them.
    clean = [flag for flag, output in (("-t", 1), ("-T", 2)) if os.isatty(output)]
    os.execve(client, [client, *clean, f"--socket-dir={folder}", "-d", options.name,
                       f"{account}:{options.command}"],
              run.qrexec_environment())


if __name__ == "__main__":
    sys.exit(main())
