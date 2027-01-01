<!-- SPDX-License-Identifier: GPL-2.0-or-later -->
# Development

How to test Anyqube, and how to run a VM by hand. What the project is stands in
[README.md](README.md), the rules for changes in [AGENTS.md](AGENTS.md).

## Run the tests

```
make test       # level 1: fast, no VM
make test-vm    # level 2: boots a tiny VM, needs Linux with KVM
make test-memory  # level 2: only the speed of memory shared with a tiny VM
make test-qubesdb  # level 1: passes settings between two QubesDB daemons, no VM
make test-qrexec   # level 1: qrexec's own socket tests with our vchan library, no VM
make test-windows  # level 3: windows of a pretended qube on a virtual screen, no VM
make test-runner-windows  # level 3: windows of the tiny VM on a virtual screen, with the runner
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

`make test-runner-windows` needs what `make test-vm` and `make test-windows` need, except `gdb`.

`make test-runner-fedora` starts the template with the runner. It needs what `make test-vm`,
`make test-template` and `make test-windows` need, and `passt`, `nftables`, `iproute2` and `tmux`: it runs
`make`, which builds the programs for windows too and names the packages that are missing. Its part
`anyqube` uses `./bin/anyqube` with the real `sudo`, which must not ask for a password there. Two checkouts can run it, or `make test-vm`, at the same time.

`make test-template` needs `qemu-system-x86`, `gcc`, `cpio`, `curl`, `rpm`, `kmod`, `e2fsprogs` and
network access. It is slow without KVM. It deletes `build/template`, downloads the packages
once and unpacks them twice.

`build/programs` holds what `make` built for your qubes. No test puts its own programs there, but
`make test-runner-fedora` runs `make`, which builds them if they are missing or old. The tests share
the template with your qubes: `make test-template` deletes and downloads it, and after `make clean` the next
`make` downloads it again.

`PACKAGES=build/packages` after `make test-template` or `make test-runner-fedora` uses the packages
in that directory. `make test-runner-fedora` also keeps there what it downloads.
`FEDORA_TESTS="windows fedora"` runs only these parts of it.

## Record the video of README.md

```
make video    # about 6 minutes, and a download of 860 MB
```

It types the commands of the guide in
[README.md](README.md) on a virtual screen and replaces
`video/try.gif` and `video/try.txt`. Commit both. Run it when `make test` says that a text of the
guide changed, or when the programs look different.

- It needs what the guide needs, and `ffmpeg`, `xdotool`, `openbox`, `xterm`, `xvfb` and
  `fonts-dejavu-core`. They are only for the recording.
- `sudo` must not ask for a password, and no qube may run on this computer.
- Two things in the video are not as on a new computer: `sudo apt install` really runs, but the packages must be
  there already, so it installs nothing; and `git clone` shows the address on GitHub, but gets the files of
  this checkout.
- What `apt` changes stays in memory. It uses the sources of Ubuntu without the mirror of this computer, because
  that can show its country.
- It works in `build/video` and shows that as `/home/you`. It uses neither your desktop nor your qubes, and shows
  no name of a user or computer. Times are in UTC.
- `PACKAGES=$PWD/build/packages make video` copies downloaded packages from there, see above. This is only a trial:
  it writes `build/video/new.gif` and keeps the video of README.md, which must show the download.
- **Every text in the video comes from README.md:** its title and the four chapter names from the headings, the
  comments and commands from the blocks below the marks `<!-- video: ... -->`, "press Ctrl-C" from the words in
  bold, and the note about waiting times from the line below the video. Change them only there, and record again.
- The marks, and which commands there are and in which order, belong to `video/record.py`. For another story,
  change that file too. The comments need no change of the code: each command has one line with `# ` above it.
- A command stands still for 3 seconds before Enter, a title for 1 second for every 2 words, at least 3.
- After more than 15 lines of output the recorder empties a terminal before the next step. It types nothing for
  that, and the qube does not notice.
- If a step fails or you stop the recording, it stops the qube and keeps the old video. It names the step that
  failed.

## Build what a VM needs

For `./bin/anyqube`, `make` is enough, and the checkout can be in your home folder. This section and
the next are for calling `runner/run.py` by hand. Only then must the checkout be in a directory that
everyone can enter. A home directory on Ubuntu is not.

Do this in a new checkout before the steps of the next section. It needs the packages that
`make test-vm`, `make test-windows` and `make test-template` need, and downloads the official
template (650 MB) and more.

```
make build/libvchan.so build/libxengnttab.so
template/fetch.sh
SYSTEMD=1 tests/qubesdb/build.sh
HOST_ONLY=1 tests/qrexec/build.sh
tests/windows/build.sh
```

Nothing is installed, so give `sudo` the paths of the programs and their libraries. In the
directory of the checkout:

```
programs=$PWD/build/qubesdb/src/daemon:$PWD/build/qubesdb/src/client:$PWD/build/qrexec/src/daemon:$PWD/build/windows
libraries=$PWD/build:$PWD/build/qubesdb/src/client:$PWD/build/qrexec/src/libqrexec:$PWD/build/windows
sudo env PATH="$programs:$PATH" LD_LIBRARY_PATH="$libraries" runner/run.py FILE
```

`runner/command.py` needs the same two settings.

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
`window_memory` sets its size in MiB: an even number from 64 to 4092. The default is 512. Such a qube
also needs a `label`, the colour of the border of its windows: `red`, `orange`, `yellow`, `green`,
`gray`, `blue`, `purple` or `black`. To show the windows, the runner needs `qubes-guid` in root's
`PATH` and the variables `DISPLAY` and `XAUTHORITY` of your desktop; `sudo` passes them on. Otherwise
the qube does not start. The runner says why, and how to start it without windows. `qubes-guid`, its
libraries and `runner/guid.conf` must be readable for everyone too. The runner stops a qube whose
windows do not work within 300 seconds after its private disk is ready. If `qubes-guid` ends after they
have worked, the qube runs on without windows, and the runner says so; a new start of the qube brings them back.

### Open a window of Fedora

Start a qube from the template with `"windows": true` and a `label`, from a terminal of your desktop.
Its first start can take a minute or more. Then `sudo runner/command.py NAME xterm`, with the `PATH` and
`LD_LIBRARY_PATH` from above, opens a terminal of Fedora in a window. The command ends when you close it.
Wait until the runner says that programs can open windows; before that, xterm can say `Can't open display`.

The qube has the keyboard layout from `/etc/default/keyboard` of this computer, with its variant and
options, as it was when the qube started. Another layout in the settings of the desktop does not
reach it. If the file has none that can be used, or Fedora does not know the layout, the runner says so
and the qube gets the American one.

`"network": true` gives a qube the internet over IPv4, and nothing else: not this computer, not the
home network, no other qube. It needs `nft` and `passt` in root's `PATH`, `passt` from Ubuntu 26.04
or newer. Without it, a qube has no network.
