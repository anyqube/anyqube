# Anyqube

Let your qubes run anywhere.

> An independent project, not affiliated with or endorsed by the Qubes OS Project.

Anyqube aims to run app qubes from Qubes OS on an ordinary Ubuntu desktop, using
QEMU/KVM instead of Xen. A qube keeps its private disk. The template around it is
an official Qubes template, which is never modified.

**Status: early.** A runner starts a tiny test VM and its QubesDB settings over vsock, the
channel everything else will be built on. It also starts the official template with a private
disk, runs commands in it and stops it cleanly. No real qube starts yet.

## Make qubes

```
make                          # builds what a Fedora qube needs, and downloads the template once
./bin/anyqube create work     # a new qube with an empty private disk
./bin/anyqube list            # all qubes, and whether they run
./bin/anyqube delete work     # asks first, then deletes the qube and its files
```

`make` needs what `make test-runner-fedora` needs, see below. The download is about 860 MB. Do not
use `sudo` here. This command cannot start a qube yet.

A new qube has 2 GB of memory, the internet, and a private disk of up to 10 GB that takes only the
space it uses. `create --memory 4G --disk 20G --no-network work` changes that. The qubes are in
`~/.local/share/anyqube`, which only you can open. Deleting or moving this checkout does not harm them.

## Run the tests

```
make test       # level 1: fast, no VM
make test-vm    # level 2: boots a tiny VM, needs Linux with KVM
make test-memory  # level 2: only the speed of memory shared with a tiny VM
make test-qubesdb  # level 1: passes settings between two QubesDB daemons, no VM
make test-qrexec   # level 1: qrexec's own socket tests with our vchan library, no VM
make test-windows  # level 3: windows of a pretended qube on a virtual screen, no VM
make test-template  # level 4: downloads the official template (650 MB) and boots it
```

`make test-vm` needs `qemu-system-x86`, `gcc`, `cpio`, `zstd`, `sudo`, `gdb`, `kmod`, `e2fsprogs`, `fdisk`,
`libsystemd-dev` and what `make test-qubesdb` needs, except user namespaces.
Run nothing beside `make test-memory`: it measures.
`make test-qubesdb` needs `git`, `pkg-config`, network access and unprivileged user
namespaces. It fetches a pinned QubesDB into `build/` and installs nothing. Do not run
QubesDB from `build/` by hand on a Qubes computer: it would replace the real sockets.
`make test-qrexec` works the same way, and the same warning holds for qrexec. It also needs
the PAM headers and Python's `psutil`.

`make test-windows` needs `git`, `sudo`, network access and these packages: `gcc`, `make`, `pkg-config`,
`libc6-dev`, `libx11-dev`, `libx11-xcb-dev`, `libxext-dev`, `libxcb1-dev`, `libxcb-shm0-dev`,
`libxcb-util-dev`, `libpng-dev`, `libnotify-dev`, `libconfig-dev`,
`xvfb`, `python3` and `python3-xlib`. It fetches a pinned `qubes-guid` into `build/` and installs
nothing. The test refuses to run on a Qubes computer. After it, `tests/windows/run.sh desktop` shows
such windows on your own desktop.

`make test-runner-fedora` starts the template with the runner. It needs what `make test-vm` and
`make test-template` need, and `passt`, `nftables` and `iproute2`. Two checkouts can run it, or `make test-vm`, at the same time.

`make test-template` needs `qemu-system-x86`, `gcc`, `cpio`, `rpm`, `kmod`, `e2fsprogs` and
network access. It is slow without KVM. It deletes `build/template`, downloads the packages
once and unpacks them twice.

The tests do not touch `build/programs`, which holds what `make` built for your qubes. They do share the
template with them: `make test-template` deletes and downloads it, and after `make clean` the next
`make` downloads it again.

`PACKAGES=build/packages` after `make test-template` or `make test-runner-fedora` uses the packages
in that directory. `make test-runner-fedora` also keeps there what it downloads.
`FEDORA_TESTS="windows fedora"` runs only these parts of it.

## Run a VM

`sudo runner/run.py FILE` runs one VM until it shuts down. FILE is named after the qube and
holds JSON: `version` (1), `memory` (MiB), `kernel` and `initrd` (full paths). It needs
`qubesdb-daemon`, built with systemd support, and `qubesdb-cmd` in root's `PATH`.
The kernel, the initrd and `qubesdb-daemon` with its libraries must be readable for everyone,
because QEMU and the daemon do not run as root.

To start the template, add `template`, `modules` and `private` (full paths):
`build/template/root.img`, `build/template/modules.img` and a disk made by
`template/new-private.sh`. The kernel is then `build/template/vmlinuz`, and
`make build/template_init && template/initramfs.sh FILE` makes the initrd. Ctrl-C stops such a
qube cleanly; a second Ctrl-C kills it, and unsaved work is lost.

Such a qube also needs `qrexec-daemon` and `qrexec-client` in root's `PATH`. They, their
libraries and `runner/qrexec_policy.py` must be readable for everyone too.
`sudo runner/command.py NAME 'COMMAND'` runs a command in it as the normal user, and with
`--root` as root. `sudo runner/command.py --terminal NAME` opens a terminal in it; this needs
`tmux` on the host, and `runner/` must be readable for everyone. The last line shows the name of
the qube.

That terminal is a session of `tmux`, a program that draws the terminal in your window. The keys of
`tmux` are switched off, and you cannot scroll back to earlier output. For long output use
`COMMAND | more`, which only goes forwards, or `COMMAND > FILE` and then `nano FILE`, which goes
both ways. In a window like those of GNOME the mouse wheel sends arrow keys: at a prompt it brings
up earlier commands, not earlier output. Other windows may do something else.

The tests that start such a qube refuse to run on a Qubes computer.

`"windows": true` gives a qube memory that it shares with the host, for the pictures of its windows.
An X server in Fedora can draw there, but nothing on the host shows it yet. `window_memory` sets its
size in MiB: an even number from 64 to 4096. The default is 512.

`"network": true` gives a qube the internet over IPv4, and nothing else: not this computer, not the
home network, no other qube. It needs `nft` and `passt` in root's `PATH`, `passt` from Ubuntu 26.04
or newer. Without it, a qube has no network.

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
