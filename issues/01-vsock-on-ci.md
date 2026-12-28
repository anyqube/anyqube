Prove that the vsock VM test runs reliably on GitHub

## Goal
The `vm` job boots a VM on a free GitHub runner and exchanges a message over vsock.

## Pass test
The `vm` job passes 10 times in a row. The issue records how long it takes. If it
can't pass, the issue explains why and lists the alternatives.

## Out of scope
Anything that uses Qubes code.
