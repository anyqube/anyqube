# Anyqube

Let your qubes run anywhere.

> An independent project, not affiliated with or endorsed by the Qubes OS Project.

Anyqube aims to run app qubes from Qubes OS on an ordinary Ubuntu desktop, using
QEMU/KVM instead of Xen. A qube keeps its private disk. The template around it is
rebuilt from a script.

**Status: early.** The only working code is a test that checks whether a VM and its
host can talk over vsock, the channel everything else will be built on.

## Run the tests

```
make            # shows the list of targets (the default; it does not run tests)
make test       # level 1: fast, no VM
make test-vm    # level 2: boots a tiny VM, needs Linux with KVM
```

`make test-vm` needs `qemu-system-x86`, `gcc`, `cpio`, `zstd` and `sudo`.

## Where to look

- [docs/design.md](docs/design.md): how it works and why
- [docs/setup.md](docs/setup.md): putting this on GitHub and starting agents
- [AGENTS.md](AGENTS.md): rules for people and agents who change the code
- [issues/](issues): the first tasks

## Security

This is not a replacement for Qubes OS. The Ubuntu host handles the desktop, USB and
network itself, so isolation is weaker. Never put a real private disk in this
repository, in CI or in a bug report.

## Licence

GPL-2.0-or-later. See [LICENSE](LICENSE).
