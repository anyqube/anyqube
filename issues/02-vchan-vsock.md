Write the vchan library over vsock

## Goal
`vchan-vsock/` offers the same functions as Qubes' `libvchan.h`, including
`libvchan_set_blocking`, using the address scheme in `docs/design.md`.
Start from QubesOS/qubes-core-vchan-socket. That code is GPL version 2 only, so
keep its licence on files that derive from it.

## Pass test
- Unit tests cover connect, reconnect, full buffers, and a peer that disappears.
- A VM test sends 100 MB each way and compares checksums.
- A connection from the wrong CID is refused.

## Out of scope
Changing any Qubes program.
