#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Runs a command in a running qube, as its normal user. Only root may use this.

Input, output and exit code are those of the command. 125 means that it could not start,
255 that the connection broke before it ended."""
import argparse
import os
import shutil
import sys
import time

import lockdown
import run

WAIT = 60  # seconds for Fedora to start


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name", metavar="NAME", help="name of the qube")
    parser.add_argument("command", metavar="COMMAND", help="one argument, for the shell there")
    parser.add_argument("--root", action="store_true", help="run it as root in the qube")
    options = parser.parse_args()
    try:
        if os.geteuid() != 0:
            raise run.Refused("only root may do this")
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
    except (ValueError, OSError) as error:
        print(f"command.py: {error}", file=sys.stderr)
        return 125
    # A terminal obeys control characters, and the qube chooses them.
    clean = [flag for flag, output in (("-t", 1), ("-T", 2)) if os.isatty(output)]
    os.execve(client, [client, *clean, f"--socket-dir={folder}", "-d", options.name,
                       f"{'root' if options.root else 'user'}:{options.command}"],
              run.qrexec_environment())


if __name__ == "__main__":
    sys.exit(main())
