# Design

What we know is in [architecture.md](architecture.md).

## What "as before" means

The qube behaves the same. We replace what is around it, not how it works inside.

A Fedora qube in normal use needs:

- its own files, settings and programs in `/home`
- its windows on the Ubuntu desktop, with keyboard and mouse
- an ordinary internet connection
- video playback, and sound in both directions
- copy and paste between the qube and the host
- copying files to and from the qube
- USB devices handed to the qube

A dedicated NVIDIA GPU, or another PCI device, is optional.

## Fixed decisions

- **No Xen on the host.** Ubuntu with KVM comes first.
- **The private disk is kept** and never harmed. We always run a copy.
- **The template may be replaced,** as long as a script can rebuild it at any time.
- **Open source,** built in small pull requests that the maintainer reviews. Agents may
  write the code, but only he starts work and merges it.

Only the maintainer uses a real qube, on their own computer and never in CI.

## Not now

- macOS and Windows. Both are wanted later, so say so when a choice rules them out.
- Running system qubes such as `sys-net`, `sys-usb` or `dom0`.
- Windows qubes.

## What is kept and what is replaced

| Part | Treatment |
| --- | --- |
| Private disk of the qube | Kept; always run a copy, see below |
| Template | An official Qubes template, pinned by checksum and signature, never modified. Our changes are copied into the temporary layer at each start |
| Kernel | A pinned Fedora kernel with all its modules, and our own small initramfs, kept outside the template |
| Xen vchan | Replaced by a vchan library that uses vsock |
| Xen shared memory for window pixels | Replaced by a virtual memory module that the qube and the host share |
| QubesDB (settings) | Kept, unchanged where possible |
| `qubesd` | Replaced by a small runner |

The original qube in Qubes OS is never changed. Its private disk is copied once, when the
qube is brought to Ubuntu. Changes made on Ubuntu stay in that copy between starts.

## Template start

With the runner, Fedora gets its settings through QubesDB, see below. `template/boot.sh` is only
a tool for tests and has no QubesDB. Its kernel option `anyqube.no-settings` switches off the
check of the settings, and one of our files lets the boot go on without the random seed. The
runner never sets that option.

SELinux is on but permissive, as the template sets it: it logs problems and blocks nothing.
The template asks for a relabel, which would replace the normal boot, so the kernel option
`systemd.unit=multi-user.target` selects the normal one.

`tests/template/expected-report.txt` lists what does not work in the test boot, without QubesDB:

| Units | Why |
| --- | --- |
| `qubes-db` | Fails: there is no daemon on the host |
| `qubes-qrexec-agent` | Fails: this VM has no vsock device |
| `qubes-sysinit`, `qubes-relabel-root`, `qubes-relabel-rw` | Not started: they need `qubes-db` |

## Root in the qube

The normal templates of Qubes OS let the user of a qube become root without a password. Our small
template lacks that, so `template/files/etc/sudoers.d/anyqube` adds the rule of Qubes OS
(`passwordless-root/qubes.sudoers` of its `qubes-core-agent-linux`) in the temporary layer. It holds
for the group `qubes` of the qube, whose only member is `user`.

- **It is about root inside the qube only.** Nothing in the qube gets rights on Ubuntu by it. What the
  host does for a qube never depends on who asks inside it.
- **A password would protect little.** Everything of value in a qube belongs to `user`: the files in `/home`
  and what is typed. A program that runs as `user` can read all that without root. The system files are
  fresh at each start.
- **What it costs:** a hostile program can become root at once. It can then attack the kernel of the qube and
  the devices of its VM more directly, and leave something in `/rw`, which stays until the qube is
  deleted. The border around a qube is its VM, not its users.
- We leave out the rules of Qubes OS for `su` and for `polkit`: nothing needs them yet.

## After dnf installs a program

After each installation Fedora runs the scripts in `/etc/qubes/post-install.d`. The one of Qubes OS sends dom0
the list of features that the qube supports. Our host has no use for it, and the policy refuses the call
`qubes.FeaturesRequest`, so the user would see an error in the middle of a good installation. An empty script
of ours takes its place. Known limit: `sudo dnf upgrade qubes-core-agent` in a running qube brings the old one back.
QA saw `Request refused` again after the upgrade from 4.3.46 to 4.3.48, until the qube stopped.

## Network programs

The small template lacks the network scripts of Qubes OS and the programs they use. So
`template/fetch.sh` takes the needed files, listed in `template/unpacked.sha256`, from six signed
packages, and they are copied into the temporary layer with our own files. Our udev rule starts
the firewall of Qubes OS and then its service that sets the address, only if there is a virtio
network card. When the template changes,
`qubes-core-agent-networking` must get the version of its `qubes-core-agent`.

Left out, although the packages name them:

| Left out | Why |
| --- | --- |
| `tinyproxy`, `qubes-updates-proxy.service` and its files | A proxy for other qubes, which opens port 8082 |
| `conntrack-tools`, the `vif-*` scripts for Xen | Only for a qube that gives network to others |
| `psmisc`, `nftables-services` | `ip`, `ss` and `nft` do not use them |

## Disks

**Disks are recognised by their serial, never by their order.** The kernel names, such as
`/dev/vdb`, depend on the order. Our udev rules make the names that the template expects:

| Serial | Name in the template | Content |
| --- | --- | --- |
| `anyqube-root` | `/dev/mapper/dmroot`, with the layer | The template, read-only |
| `anyqube-layer` | | Changes to the template; new at each start |
| `anyqube-swap` | `/dev/xvdc1` | Swap; new at each start |
| `anyqube-private` | `/dev/xvdb` | `/home`, `/usr/local` and `/rw` of the qube; kept |
| `anyqube-modules` | `/usr/lib/modules` | All modules of our kernel, read-only; shared by all qubes |

`template/fetch.sh` makes the modules disk from Fedora's signed packages. The same tools give
the same file, but other versions of them may not, so its checksum is stored next to it and not
in this repository. `fetch.sh` refuses a damaged or outdated one. The runner does not check
the checksum at each start. With damage inside a file, Fedora starts and a driver may be missing.
Ten files from the packages keep rare, risky network protocols from
loading by themselves; `template/init.c` copies them to `/etc/modprobe.d` in the layer.

The Qubes scripts format `/dev/xvdb` if its start is empty, and repair it at every boot. A
wrong disk there could lose its data. So `template/init.c` checks the disks first, and only
reads them. It says why and turns the VM off when:

- a serial is missing, unknown or there twice;
- the modules disk cannot be mounted or has no modules for the running kernel;
- the private disk has no ext4 file system with the label `anyqube-private`, has a damaged
  superblock, or is smaller than its file system;
- the layer is not empty or the swap disk is not a new one. The VM would overwrite another
  disk with their serial.

Then it runs a full `fsck.ext4 -f -p` on the private disk at every start. This can remove
damaged files, so `template/boot.sh` and the runner show on the host what a finished repair did, also the
normal one after a VM was killed. If errors remain, the VM stops. Before anyone can log in,
`anyqube-private.service` checks that `/rw` and `/home` are on the private disk and
writable, and stops the VM if not, or if the check itself cannot run. `/usr/local` is not
part of this check. So the VM does not go on with a temporary `/home`, where work would be
lost. `template/boot.sh` ends with an error after each stop, and after a crash or reset of
the VM: every stop is a reset, never a normal power-off. It prints the reason of a stop, with
one exception. If the check before login cannot run, it prints only "The VM crashed or
restarted", and the cause is in the console output.

Known limits:

- If the VM is killed while a repair is being written, files can be removed and neither that
  start nor the next one tells the host. This must be fixed before the first real qube:
  [issue #34](https://github.com/anyqube/anyqube/issues/34).
- Unknown disks of other types (NVMe, virtio-scsi, USB) are not refused. The kernel loads
  their drivers only after our check, so the check does not see them. Fedora does see them, but
  our udev rules name only virtio disks, so none of them can become `/home`.

Only `template/new-private.sh`, on the host, makes a private disk. It never replaces a file.
A copy of an older private disk needs the label once. Set it on the copy, a regular file, and
never on the original: `e2label COPY.img anyqube-private`.

## The folder of a qube

`./bin/anyqube create NAME` makes `~/.local/share/anyqube/NAME`, which only the user can open.

- `private.img` is the private disk. Its size is fixed when it is made.
- `settings.json` holds a format version and only what the user chose. A missing setting means our
  default, which is added at every start: 2048 MiB of `memory`, `network` and `windows` on, the `label`
  `red`, and the paths of the kernel, the initrd and the template. So new defaults reach old qubes, and a moved checkout breaks
  nothing. `runner/run.py` itself has no such defaults: it cannot read this file as it is.

The lock on the private disk shows whether a qube runs. `list`, `start`, `run` and `terminal` take a
shared lock for a moment, and a start in just that moment waits for it. `delete` holds the lock of the
runner from before its question until the files are gone, and `list` calls the qube running for that time.

## How ./bin/anyqube uses sudo

`start`, `run` and `terminal` check what they can as the user. Then `sudo` takes the place of the
process, so Ctrl-C and the end of the terminal reach the runner through it.

- **`runner/enter.sh` is the first program of ours that runs as root.** It gets the path of the checkout, the name
  and the settings as arguments, and starts `run.py` or `command.py`. Both check what they get again.
- **It has a mount namespace of its own**, where it shows the checkout read-only in `/run/anyqube-files`.
  There the users of the daemons can read their programs, and the rights of the home folder stay as
  they are. Root cannot leave a file in the checkout. The full settings file is there too, only for
  root. All of it is gone when the program ends, and an empty folder stays.
- **It starts in `/`**, because the folder of the user may be on a USB disk.
- **When Ubuntu unmounts a disk, it is unmounted there too** (`--propagation slave`). Otherwise a USB
  disk would stay in use until the qube stops.
- **What it can check, it checks before `sudo` asks for a password:** a screen for the windows, the
  packages of Ubuntu (`runner/packages.py`) and KVM. The runner checks the screen again.
- **`ANYQUBE_COMMAND` tells the runner how the user calls `./bin/anyqube`**, so that its advice names commands
  that work: `anyqube` if the `PATH` leads to this very file, else `./bin/anyqube`. `enter.sh` gets it as an
  argument and accepts only these two. It changes only texts.
- **Other users must be able to read `runner/` and `build/programs`.** With a strict umask they
  cannot. `./bin/anyqube` then shows the command that allows it, and does not run it.

Known limits:

- Root runs programs from a checkout that the user can change. So a program that can write there
  can become root at the next start. The same holds for `sudo runner/run.py`.
- While a qube starts, `run` can say only that it is not running, without the way on.

## vsock addresses

The host is always CID 2. Each qube has its own CID, from 3 up to 65535.

- **Host listens, qube connects** (settings, vchan port 111): the host port is
  `(qube CID << 16) | vchan port`. Two qubes can then never share a host port.
- **Qube listens, host connects** (qrexec 512, sound 4713 and 4714, display 6000):
  the qube port is `65536 + vchan port`. This avoids ports below 1024, which need
  extra privileges.

Each side must check the peer's CID. The host accepts only the qube a port belongs
to. A qube accepts only CID 2.

The CID check does not tell host processes apart. A qube trusts every process on the host
that may open a vsock socket.

## QubesDB

The runner starts one QubesDB daemon per qube start. When the VM process has ended, it
stops the daemon and waits for it to exit before it reuses the qube name or CID. The
vchan library does not report a dead qube. If the host daemon restarts without a setting
it had before, a running qube keeps the old value.

In Fedora, our vchan library lies in the temporary layer in place of the Xen one, and the
template's own QubesDB program uses it. `anyqube-sysinit.sh` runs a copy of `qubes-sysinit`
without its wait for a Xen device. It fails if that wait is not there exactly once. If it has not
ended after 60 seconds, perhaps because of another wait, it counts as failed and the VM stops.

The runner writes these before the VM runs. The settings file cannot change them:

| Setting | Value |
| --- | --- |
| `/name` | The name of the qube |
| `/qubes-timezone` | The zone that `/etc/localtime` of the host links to. If it is not a known zone, the runner refuses to start |
| `/qubes-vm-type` | `AppVM` |
| `/qubes-vm-persistence` | `rw-only`. With `full`, Fedora would relabel itself and power off |
| `/qubes-vm-updateable` | `False`, as Qubes OS sets it for a qube with a template. Without it, `dnf` shows an error |
| `/qubes-service/meminfo-writer` | `0`, because it needs Xen |
| `/qubes-service/qubes-update-check` | `0`. Fedora would look for updates 5 minutes after the start and tell dom0, which does not exist here |
| `/qubes-gui-enabled` | `True` with `"windows": true`, else `False`. Our `30_anyqube.conf` starts the window program of Fedora only with `True` |
| `/default-user` | `user`, only with windows |
| `/qubes-gui-domain-xid` | `0`, only with windows: the window program takes its host from this |
| `/keyboard-layout` | Only with windows: layout, variant and options from `/etc/default/keyboard` of the host, with `+` between them |
| `/qubes-random-seed` | New at each start |

**Without those that every qube has, Fedora does not start.** `anyqube-settings.service` checks them, the zone
and `qubes-sysinit` before the private disk is mounted. It stops the VM and gives the reason,
and also stops it if the check itself cannot run. It does not use `FailureAction` on `qubes-db`:
that program also ends when the host's daemon has been gone for about 10 seconds, and Fedora
must then still stop cleanly.

Known limits:

- The repair of the private disk (see Disks) runs before this check. The disk is not mounted
  then, but a repair can change it.
- Other users of the host can briefly see the random seed in the arguments of `qubesdb-cmd`. It
  only adds to the randomness from virtio-rng.
- A qube can change its own settings in QubesDB. Nothing on the host may trust them.

Do not rely on a second daemon for the same CID being refused. The library refuses it
only while the first one waits for the qube. Once the qube has connected, the port is
free, a second daemon starts, and the qube moves to it when the first one stops.

## qrexec

- **Our own small program, `runner/qrexec_policy.py`, decides each call of a qube.**
  It allows only what a rule names, logs every call it refuses, and never waits. If it is
  missing or fails, the call is refused.
- **A rule names one qube and one service, with its argument.** There are no wildcards. If
  the rule file is not set, missing, malformed or not a regular file, every call is refused.
- **Calls between two qubes are not supported.** vsock connects a qube only with the host.
  An empty target and `@default` are refused too.
- **We ship no rules, so every call is refused.** The runner gives `qrexec-daemon` no rule file
  and passes on no variable that could name one. Fedora would ask for the time
  10 seconds after the start and every 6 hours. `template/kernel-options` switches off the timer for that,
  `qubes-sync-time.timer`, so nobody asks. The clock of the qube comes from the computer.
- **The runner starts one `qrexec-daemon` for each qube with disks**, as the user
  0x70020000 + CID without extra rights. A service that a qube may call would run as this user.
- **Its socket is in `/run/anyqube-qrexec/NAME`, which only this user can enter.** qrexec opens
  the socket to everyone, so in `/var/run/qubes` every other daemon could use it. A killed runner
  leaves the directory. Its CID is then not used, or a command could reach another qube.
- **If the daemon ends, the qube is stopped.** A running agent does not accept a second daemon.
- **The daemon waits for Fedora without a time limit**, because a long disk repair is not an
  error.
- **A qube that takes no commands is stopped.** If the agent does not answer within 60 seconds after
  the qube is ready, see Runner, the runner says so, stops it cleanly and ends with an error. Time in
  which the qube is paused does not count.
- **`runner/command.py` runs a command.** Only root may use it. It becomes the user of the daemon
  before it reads anything from the qube. On a terminal it replaces control characters.
- **`command.py --terminal` puts `tmux` between the qube and the terminal of the host.** tmux draws
  the screen itself, so window titles, clipboard, links and unknown sequences of the qube end there.
  Its last line shows the name of the qube, so the qube has one row less than the host. tmux and
  `runner/terminal.py` run as the user of the daemon, and end with the session.
- **The keys of that `tmux` are switched off**, so every key goes to the qube.
- **A second qrexec command sets the size of the terminal**, because qrexec does not pass it on. It
  finds the terminal through a link with a random name in `/tmp` of the qube.
- In Fedora, one of our files removes the start of a Xen module from the unit of the agent.

Known limits:

- A hostile qube can call again and again, and so fill the log.
- If the host cannot store the output of a command, for example on a full disk, the output is cut
  off, but the command still ends with 0. Only a message of `qrexec-client` shows it.
- A command that is cut off because Fedora stops normally ends with 129, not 0. This depends on the
  order in which Fedora ends its processes, so it is not guaranteed.
- The terminal is a `tmux` session, and earlier output cannot be scrolled back: tmux fills the
  screen, so the window of the host has no earlier lines. The template has `more`, which only goes
  forwards when it reads from a pipe, and `nano`, which goes both ways in a file.
- In that terminal the mouse wheel does not show earlier output. Seen with a qube, tmux 3.6 and a
  window of VTE 0.84, the library of GNOME's terminals: the window turns each step of the wheel into
  three arrow keys. At a prompt they bring up earlier commands, also in place of a half typed one.
  `more` ignores them, and `nano` moves its cursor. Other windows were not tried.
- After `kill -9` of `command.py --terminal` the terminal keeps the screen of tmux until `reset`, and
  an empty directory stays until the qube ends. After `kill -9` of `sudo` it also stays raw.
- Each refusal also logs "connection to socket failed". That is `policy.sock`, see Runner, and
  harmless.
- A hijacked daemon of one qube could perhaps run commands in another qube while that one
  starts: it can connect to the port of the agent before the right daemon does.
- `tmux` has the same user as the `qrexec-daemon` of its qube. The qube cannot change the last line,
  but a hijacked daemon could. With only one row, tmux does not show that line. `command.py` refuses
  such a terminal, but the owner can make it that small later.
- Once a rule exists: if the runner is killed, a host service that is running then lives on.

## Runner

- **The settings file of a qube holds only what the owner chose.** The runner never writes
  to it. The CID, for example, is chosen at each start and is not in the file.
- **There is no permanent service of ours.** One runner process runs per qube and ends
  with it. The VM and the daemons stay its children, and the kernel kills them if the
  runner dies, even by `SIGKILL`. A QubesDB daemon built without systemd support would
  leave the runner, so the runner refuses it.
- **QEMU and the daemons never run as root, and each running qube has its own user numbers:**
  0x70000000 + CID for QEMU, 0x70010000 + CID for QubesDB, 0x70020000 + CID for qrexec,
  0x70030000 + CID for passt and 0x70040000 + CID for `qubes-guid`.
  The runner does not take a CID while any process still has one of them. QEMU's user must be able to read the
  kernel and the initramfs, and the users of the daemons their programs and libraries.
- **Only root and the QubesDB daemons can enter /var/run/qubes.** It belongs to root and
  to the group 0x70010000, which they share, with mode 1770. The sticky bit keeps a daemon from
  removing the files of others. The socket that accepts changes has mode 0600. The runner
  removes what a killed daemon of the same qube left. The last runner that ends removes the
  directory, unless a killed daemon left files there. It refuses to start if something else
  uses the directory, as on a Qubes computer.
- **The runner opens /dev/vhost-vsock and the console file.** It passes the device to QEMU, and the
  file only for a VM without disks. With disks, QEMU writes into a pipe and the runner copies that to
  the file. `qubes-guid` always gets the file, for its messages. QEMU opens /dev/kvm itself, through the group `kvm`.
- **QEMU may not create sockets.** Every host process has CID 2, so a QEMU that was broken
  into could otherwise pose as the host to another qube. A seccomp filter of ours refuses
  it, and QEMU's own sandbox refuses new processes.
- **The kernel does not merge the memory of a VM with that of others** (`mem-merge=off`). Ubuntu's
  QEMU package turns such merging (KSM) on. A qube could measure it and learn what another one holds.
- **Every limit is required.** If one cannot be set, the VM does not start. A control message
  from QEMU that is malformed or longer than 64 KiB ends the qube.

- **A qube with disks is stopped, not killed.** The first Ctrl-C, SIGTERM or SIGHUP presses
  the power button of the VM every 3 seconds, and so does the end of one of its daemons. After
  90 seconds, or on a second signal more than a second after the first, the runner kills the
  VM and ends with an error. A VM without disks has nothing to lose and is killed at once.
- **Until its private disk is ready, only the user can kill a qube.** `anyqube-private.sh` prints
  `ANYQUBE-INIT READY` when the disk is checked, labelled and mounted. That line can get lost, so an
  answer of the agent counts too. Before that, Fedora may not notice the power button, and a kill
  could cut off a repair. So no time limit runs, and only a second Ctrl-C kills. Other signals and
  the end of a daemon ask for a stop, which can take until Fedora is ready. While a qube stops, the
  runner says what the next Ctrl-C does, and again when that changes: after the end of a daemon, and
  before the qube is ready also after another signal, the first Ctrl-C does not kill yet. The limits for a stop, for
  commands and for windows start then. The runner says every 60 seconds that the qube is still
  starting. The qube can fake the line, but only gets itself stopped.
  Known limit: a Fedora that hangs before it is ready is not stopped by itself. A second start
  of the qube says how to end it.
- **One qube per private disk.** The runner locks the file itself, so a link to it is refused
  too. It refuses a disk without ext4 or without the label `anyqube-private`, and changes
  nothing. It makes no copy. Qubes share the template, which QEMU can only read.
- **The layer and the swap disk are files without a name in `/var/tmp`.** They are gone when
  QEMU ends, whatever the cause. The runner needs 2 GiB free there to start.
- **When the host's disk is full, the qube pauses.** QEMU keeps the write that
  failed. The runner names the full disk, and lets the qube continue every 3 seconds and at the
  start of a stop. QEMU pauses it again at once while there is still no space. The runner says when
  the qube runs again. This holds for the private disk, and for the layer and the swap disk in
  `/var/tmp`. A pause for any other reason is not ended.
- **While a qube starts, the runner shows why that takes long**: the progress of the disk check every
  10 seconds, repairs and refusals, and steps of Fedora that fail or take over about 25 seconds, at
  most one slow step every 10 seconds. The disk check and the repairs end when the private disk is ready, Fedora's
  steps when the qube takes commands or stops. When it takes commands, the runner says that it is ready. Refusals
  always show.
- **The qube can write all of this itself**, and it reaches the terminal of the owner. So only these
  lines pass, as printable ASCII, cut to 200 characters. Each row starts with the name of the qube
  and `|`, also where a long line is split: a row that the terminal begins by itself could look
  like a message of the runner. At most 500 rows are shown per start. Progress stops at 300, repairs
  at 400 and failed steps at 470, so that errors have room left. Known limits: a terminal that is
  made narrower later splits old rows again, one of under 44 columns can be too narrow for a long
  name, and if the messages go through a pipe, as with `2>&1 | tee FILE`, the runner does not know the
  width and splits nothing.
- **The runner never waits for the terminal while a VM runs.** After Ctrl-S, or when the connection to it
  is lost, a terminal takes no text. The runner must still watch the firewall rule, the signals and
  the VM. So one thread only writes, and up to 1000 messages wait for it. They appear after Ctrl-Q.
  If there are more, the oldest are lost. At the end the runner waits 5 seconds for the terminal,
  then the last messages can be lost; its exit code still tells how the qube ended. Before the VM
  starts there is nothing to watch, and the runner does wait. The lines of `qrexec-daemon`
  and QubesDB take the same way, but the runner reads no more of them while over 500 messages wait. Known
  limit: such a daemon can then wait, and commands wait too. What it still has to say at the end is then lost,
  and the runner says so.
- **Four lines are held back** (`runner/held_lines.py`): "vchan closed", "reconnecting" and "terminating" of
  QubesDB, and "qrexec-agent has disconnected" of qrexec. Both also write them when all is well, because the
  qube ends first. They are shown if the qube ends with an error, its start fails or its private disk was
  not stopped cleanly. If one program writes more than 20, all are shown at once, and no more are held.
  Only a whole line counts, and every other line is shown at once. A qube cannot write such a line itself:
  its console takes another way, and `qrexec_policy.py` removes spaces and line ends from the names it
  sends. It can only cause the real ones, by closing its connections. Known limits: if a program of the qube
  does that while the qube runs on and later ends well, nobody sees it, and if the runner itself is killed,
  the held lines are lost.
  If the program for commands in the qube stops for good, nothing is shown while the qube runs.
- **The text of the qube decides little.** A refusal can turn success into an error, and nothing else
  depends on this text. The runner itself reads from the disk whether it was stopped cleanly.
- **With `"windows": true` a qube shares memory with the host, for the pictures of its windows.**
  `window_memory` is its size in MiB: even, from 64 to 4092, and 512 if it
  is missing. Without `"windows": true` it is refused, because it would do nothing.
- **That memory is a file without a name, in memory.** QEMU offers it as a virtual memory module.
  It is new at every start and gone when the runner and QEMU have ended. The host needs real
  memory only for the parts that were used, and gets it back only then.
- **Nobody can change the size of that memory**, because the kernel seals it. A host program that
  reads it would otherwise crash. It belongs to root, and only the group of this qube's QEMU may
  open it too. So QEMU cannot open it to others.
- **In Fedora, a small library of ours takes the place of Xen's `libxengnttab`** in the temporary
  layer (`template/xengnttab.c`). The unchanged X driver of Qubes OS then keeps every picture in
  that memory. Only root and the group `qubes` can open it, and one program at a time can use the
  library. Pictures get the lowest free place, so that the host needs little memory.
- **When that memory is full, a new picture is refused**, and the program that wants it gets an
  error. Most programs then end. The X server and the others go on. Its log says so once, and
  again only after a quarter was free. Without the memory, the X server does not start.

The runner, QEMU and the daemons share one lock per qube name, so a name is free only when all of
them have ended. passt closes it, but ends when QEMU does. After a kill of the runner, QEMU can free the name
before the private disk, 0.3 seconds were seen. So a start waits up to 2 seconds for the name and then up to 5
for the disk, before it says that they are in use. A qube
cannot be called `ro` or `*.ro`: its daemon would delete a socket of the computer itself
or of another qube. Nor `dom0`, which means the host for qrexec.

Known limits, accepted for now:

- If the runner is killed with `SIGKILL`, the qube stops like in a power cut.
- If the runner, QEMU and the QubesDB daemon get SIGTERM at the same moment, the VM is cut off,
  and a file written just before can be lost. A shutdown of Ubuntu probably does this:
  [issue #43](https://github.com/anyqube/anyqube/issues/43).
- Nothing backs up the copy on Ubuntu yet. That is needed before a real qube is used daily.
- With a full disk on the host, a qube cannot stop cleanly. If there is no space within the 90
  seconds of a stop, the runner kills it, and what it had not written yet is lost.
- While a qube is paused, its clock stands still. Nothing corrects it afterwards.
- The runner still runs as root.
- If its standard output is closed, the runner cannot say that the qube runs, and kills the VM that
  has just started.
- **A hijacked QubesDB daemon can still reach other qubes over vsock.** It needs vsock, and
  every host process has CID 2. It can connect to the ports of another qube. It can also listen
  on another qube's settings port while that is free, and give false settings to a qube that
  connects then. While it holds that port, the other qube cannot start.
- A hijacked QubesDB daemon can read the settings of other qubes, because QubesDB opens its
  read-only sockets to everyone who can enter the directory. It can also take unused names
  there, including those of qrexec, so that another qube cannot start.
- The kernel's kill on the runner's death covers crashes, not a hostile QEMU or a hijacked
  QubesDB daemon. Either could live on, and could release the lock of its own qube.
- The group `kvm` also opens /dev/vhost-vsock and /dev/vhost-net. A hostile QEMU could take
  many free CIDs, so that new qubes cannot start. It cannot take CID 2.
- A bug in KVM or in the kernel's vsock code is not covered.

## Network

Without `"network": true` a qube has no network card, no `passt` and no firewall table. With it:

- **`passt` turns the traffic of the qube into ordinary connections of Ubuntu.** Each qube has its
  own. QEMU reaches it only through a socket pair, so nothing on the host needs a bridge, NAT or
  forwarding. It has no rights, uses IPv4 only and opens no port to others.
- **A firewall rule for the user of this `passt` lets it reach only the internet.** Refused are
  the computer itself, private, link-local and multicast addresses, and IPv6. The one exception is
  DNS by UDP to Ubuntu's own resolver, 127.0.0.53. DNS by TCP is refused.
- **The rule belongs to a running `nft`, in a table named after the CID.** So `nft flush ruleset`
  does not remove it, and it cannot be left over. It is there before `passt` starts, because what
  `passt` opens earlier would stay open.
- **If the rule cannot be set, or `passt` is missing or older than 20260120, the qube does not
  start.** An older `passt` may let UDP from outside in. If the `nft` or `passt` ends later, the
  runner stops the other one and says so, and the qube runs on without network.
- **If the runner is killed, a small watcher ends `passt`, and only then the `nft`.** The kernel
  does not end `passt` with the runner, as it does QEMU: AppArmor switches that off.
- **All qubes have the same addresses.** Each is alone with its `passt`.

Known limits:

- **A gap when the `nft` is killed.** The rule is gone at once, and `passt` until the runner has
  ended it: 7 to 39 ms in 30 trials on Ubuntu 26.04 while other VMs ran. In that time a qube can
  reach the computer and the home network.
- **That gap has no fixed limit.** Only the main loop of the runner watches the `nft`. If the runner
  hangs or is stopped and the `nft` is killed too, `passt` runs on without the rule: in a test with
  SIGSTOP still after 6 seconds. It ended when the runner continued. This needs two faults at once.
- When the runner is killed there is no such gap: in 30 trials the rule was still there when
  `passt` had ended, 4 to 9 ms after the kill. If the watcher is killed at the same moment, there
  is one.
- Very long DNS answers fail, because they need DNS by TCP. Ubuntu's resolver switches off its TCP
  port when it has very many connections, so a hostile qube could cause that. (read)
- A home or work network with public addresses is not recognised as private.
- Through DNS a qube can ask for names of the home network, although it cannot reach them.
- A hostile qube can use up free UDP ports of Ubuntu. A hijacked `passt` could reach other qubes
  over vsock, like a hijacked QubesDB daemon.

## Windows

`qubes-guid` of Qubes OS shows the windows of a qube. One test uses it alone, with a program
that plays the qube, and the runner starts it, see below. Our changes are in `patches/qubes-gui-daemon`:

- **All pictures are in the window memory of the qube** (see Runner), not in pages of a Xen
  domain. `qubes-guid` gets it as an open file; `ANYQUBE_WINDOWS` holds its number. It refuses a
  file that is not read-only or whose size can change. The X server maps it once, read-only.
- **The qube names a picture by its pages**, in the message that carried Xen's grant references.
  Page 0 is the first one after the header of 2 MiB. The pages must follow each other. `qubes-guid`
  ends if one is outside the memory. It never reads the header.
- **`qubes-guid` answers a new picture only when the X server no longer reads the old one**, so the
  qube can use those pages again.
- **Normal windows and menus have a border in the colour of the qube, 4 pixels wide.** Tray icons
  have a border of 1 pixel or none. On Qubes OS the window manager draws it around normal windows;
  Ubuntu's cannot. With the 2 pixels of Qubes OS, a hostile qube could draw a thick false border in
  another colour just inside the real one, and people would see the false colour. It can still draw
  one. The maintainer looked at the 4 pixels on a real Ubuntu 26.04 desktop on 31 December 2026:
  they are easy to see at 100, 125 and 150 %.
- **The border costs 4 pixels at each edge of the picture**, because it covers them. A window of 8
  pixels or less in width or height shows only border.
- **The title bar does not have the colour of the qube** (decision of the maintainer, 31 December
  2026). GNOME draws the title bars and knows no colour for a single window. It would need an
  extension for GNOME, and we do not want to write code for GNOME. Menus have no title bar, so
  they need the border anyway.
- **The title of every window starts with the name of the qube**, also before the qube sends one.
- **A qube can have 500 windows.** `qubes-guid` ends when it opens one more.
- **`qubes-guid` ends when the qube has gone.** The one of Qubes OS starts itself again, but it
  would not have the window memory then. Each start of a qube needs a new `qubes-guid`.

The runner starts one `qubes-guid` for each qube with `"windows": true`:

- **A qube that asks for windows does not run without them.** Without `DISPLAY`, `XAUTHORITY`, a
  cookie or the program, or if the user of `qubes-guid` may not start it or read
  `runner/guid.conf`, the qube does not start.
- **It says once when programs can open windows.** The window program answers some time before Fedora has
  started the session of the user, and a program in between would say `Can't open display`. So
  `anyqube-session.sh` prints `ANYQUBE-INIT SESSION` when the session is there. That line can get
  lost, so 30 seconds after the answer count too. The qube can fake the line, which changes only this text.
- **If the windows have never worked, the runner stops the qube** as with Ctrl-C, and ends with an
  error that says why. That is when `qubes-guid` ends before it has connected to the window program
  of the qube, as with a screen that is not there, or has not connected within 300 seconds after
  the qube was ready. Fedora needed up to 110 seconds in CI until its first command.
- **In both cases the runner says how to go on**: `"windows": false` starts the qube without windows,
  and `runner/command.py --terminal NAME` opens a terminal in it. A `label` may stay. After
  `./bin/anyqube` it names `start --no-windows NAME` and `terminal NAME`.
- **If `qubes-guid` ends after that, the qube runs on**, because stopping it could lose work. The
  runner says once that the windows are gone and does not start `qubes-guid` again.
- **Such a qube gets a CID from 3 to 32751 and at most 4092 MiB of window memory**, because
  `qubes-guid` takes no more. An offset in the X protocol has 32 bits.
- **It has its own user and its own empty `/run/qubes`**, in a private mount namespace. The copy of
  the X cookie is there, only for this screen, with mode 0400. It goes away with the process, also
  after `SIGKILL`. The runner reads the cookie file once, at the start.
- **It gets the window memory as a file opened read-only**, and its user cannot open it again.
- **There is no copy and paste.** `runner/guid.conf` switches the keys off, and the files that
  `qubes-guid` uses for it would be in its private directory. What is not drawn yet is grey.
- **`zenity` is hidden from it**, so wrong values from the qube are ignored and no dialog appears.
- **The keyboard layout is that of `/etc/default/keyboard`**, read when the qube starts. If the file
  has none that can be used, the runner says so. If Fedora does not know the layout or its variant,
  `anyqube-settings.sh` says so. The qube then starts with the American one.
- **Fedora sends no icons.** The host would refuse each call. A file of ours switches the sender off.
- **Its messages go to the console file**, because the qube can cause any number of them.

**Decision of the owner, 31 December 2026:** for test qubes it is acceptable that a hijacked
`qubes-guid` could spy on older (X11) programs on the Ubuntu desktop, or send keys to them. This is
decided again before real data.

Known limits:

- `qubes-guid` can open network and vsock connections, like passt and the daemons. If it is hijacked,
  it could pose as the host to another qube.
- If the window program of the qube ends some seconds before the VM, as when Fedora is shut down from
  inside, the runner says that the windows are gone although the qube is only stopping.
- 500 very large windows could use up the memory of the computer: Xwayland probably keeps a copy of
  each. This is not tested.
- A layout that is changed only in the settings of the desktop does not reach the qube. If AltGr is
  a normal Alt key there, but not in the qube, programs in the qube see AltGr and Alt together.
- A program that is opened while `qubes-guid` is not there gets a tiny window. Resizing repairs it.
- A command from before the runner says that programs can open windows runs at once. A program with
  windows then says `Can't open display`.
- When a qube stops in the middle of a message, `qubes-guid` waits and its windows freeze.

## Test levels

| Level | What | Where |
| --- | --- | --- |
| 1 | Build, unit tests, QubesDB and qrexec without a VM | Every pull request, and `main` |
| 2 | Tiny VM on KVM | Every pull request, and `main` |
| 3 | Windows of a pretended qube, and of the tiny VM, on a virtual screen | Every pull request, and `main` |
| 4 | The official template | Every pull request, and `main` |
| 5 | GPU, webcam, real USB | By hand, on reviewed code only |

A branch without a pull request gets no CI. Open a draft pull request to get it.

**Use the real Fedora only to test something of Fedora**: its systemd, its services, the scripts and
programs of Qubes OS in it, or its kernel. Everything else belongs in level 2, with the tiny VM. It
starts in 1 to 2 seconds, Fedora in 10 to 20. For example, `template/init.c` checks the disks before
anything of Fedora runs, so `tests/disks/run.sh` tests that with the kernel of the host.

The check of level 4 runs as three jobs at the same time, each with its own template. The required
check `template` passes only if all three passed. The downloaded packages stay in GitHub's cache.
Only a run on `main` fills it, and `template/fetch.sh` checks every package from it like a new one.
If one in the cache is damaged, the check fails until someone deletes that entry of the cache.

Do not attach a personal PC as a CI runner to a public repository.
