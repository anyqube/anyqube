#!/usr/bin/python3 -I
# SPDX-License-Identifier: GPL-2.0-or-later
"""Decides whether a qube may call a service on the host. See docs/design.md.

qrexec-daemon starts this for every call (--policy-program), with the arguments
"-- QUBE TARGET SERVICE". Whoever starts the daemon sets ANYQUBE_QREXEC_RULES to a file
with one rule per line, "QUBE SERVICE" or "QUBE SERVICE+ARGUMENT". There are no wildcards.
qrexec refuses the call if this program fails, but not if it hangs."""
import os
import re
import signal
import stat
import sys

TIME_LIMIT = 3  # seconds; then the kernel kills this program
HOST = "dom0", "@adminvm"
RULE = re.compile(r"[A-Za-z0-9_.-]+ [A-Za-z0-9_.-]+(\+[A-Za-z0-9_.+-]*)?")


def full(service):
    """qrexec treats a service without an argument like one with an empty argument."""
    return service if "+" in service else service + "+"


def read_rules():
    path = os.environ.get("ANYQUBE_QREXEC_RULES")
    if not path:
        raise ValueError("ANYQUBE_QREXEC_RULES is not set")
    rules = set()
    # Without O_NONBLOCK, opening a named pipe waits for a writer.
    with open(path, encoding="ascii", opener=lambda p, f: os.open(p, f | os.O_NONBLOCK)) as file:
        if not stat.S_ISREG(os.fstat(file.fileno()).st_mode):
            raise ValueError("not a regular file")
        for number, line in enumerate(file.read().split("\n"), 1):
            if not line or line.startswith("#"):
                continue
            if not RULE.fullmatch(line):
                raise ValueError(f"line {number} of the rules is malformed")
            qube, service = line.split(" ")
            rules.add((qube, full(service)))
    return rules


def why_refused(qube, target, service):
    """The reason, or None if the call is allowed."""
    if target not in HOST:
        return "the target is not the host"
    try:
        if (qube, full(service)) in read_rules():
            return None
    except (OSError, ValueError) as error:
        return f"no usable rules: {error}"
    return "no rule"


def clean(name):
    """The qube chose this name: keep it from faking or flooding the log."""
    return re.sub(r"[^A-Za-z0-9_.+@:-]", "_", name[:100])


def main():
    signal.alarm(TIME_LIMIT)
    _, qube, target, service = sys.argv[1:]
    reason = why_refused(qube, target, service)
    if reason is None:
        # The daemon wants a user, but runs a service on the host as its own user.
        print(f"user=DEFAULT\nresult=allow\ntarget=@adminvm\nautostart=False\n"
              f"requested_target={target}")
    else:
        print(f"qrexec-policy: refused {clean(service)} from {clean(qube)} "
              f"to {clean(target) or '(empty)'}: {reason}", file=sys.stderr)
        print("result=deny")


if __name__ == "__main__":
    main()
