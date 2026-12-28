Deliver settings to the qube with QubesDB

Depends on 02 and 03.

## Goal
`qubesdb-daemon` runs on the host, unchanged where possible, and the qube reads its
settings through the vsock vchan library.

## Pass test
The qube takes its hostname and time zone from the host's settings.

## Out of scope
Commands (qrexec), network and display.
