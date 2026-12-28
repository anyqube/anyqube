Run commands in the qube with qrexec

Depends on 04.

## Goal
`qrexec-daemon` runs on the host with a small policy program that defaults to deny.

## Pass test
- The host runs a command in the qube and gets its output and exit code.
- A request from the qube that no rule allows is refused and logged.

## Out of scope
File copy and opening links.
