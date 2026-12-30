<!-- SPDX-License-Identifier: GPL-2.0-or-later -->
# vchan-vsock

The functions of Qubes' `libvchan.h`, including `libvchan_set_blocking`, over vsock.
The addresses are in `docs/design.md`.

`init.c`, `io.c`, `ring.c`, `ring.h`, `socket.c`, `libvchan.h` and `libvchan_private.h`
derive from [QubesOS/qubes-core-vchan-socket](https://github.com/QubesOS/qubes-core-vchan-socket)
at commit `e1da6dacf19056bfd4be4ecc43521bcba14e206d`. Their upstream copyright and licence
notices are kept in each file.

Where it differs from a Xen vchan: one peer per vchan, and a server that sees a connection
from the wrong CID closes it and keeps waiting. A qube only talks to domain 0 (the host).
`libvchan_close` tries for 5 seconds to send what is queued, then drops it.
A program in a qube gives up connecting to the host after about 10 seconds.
