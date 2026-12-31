#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-or-later
# Runs in the VM. The window program answers the host some time before Fedora has started the
# session of the user. A program in between would say "Can't open display". This socket is made
# by the session, so then its screen can be used.
until [ -S /run/qubes/qrexec-server.user.sock ]; do sleep 0.2; done
dmesg --console-off # a kernel message could split the line
printf '\n%s\n' "ANYQUBE-INIT SESSION" > /dev/console
dmesg --console-on
