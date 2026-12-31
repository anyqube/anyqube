# Anyqube

Let your qubes run anywhere.

> An independent project, not affiliated with or endorsed by the Qubes OS Project.

A qube is a virtual machine for one part of your digital life, such as work, banking or trying
things out. The idea comes from [Qubes OS](https://www.qubes-os.org/), where everything runs in
qubes. Anyqube aims to bring their benefits to an ordinary Ubuntu desktop, without a new operating
system on your computer.

Part of the goal is also to move a qube from Qubes OS to Ubuntu and keep working in it, with the same
files, settings and programs in `/home`. If that works, it shows that the two are compatible. It does
not work yet, and is not planned in a version yet.

## Why qubes

This is what the project is for. Most of it does not work yet.

- **Keep things apart.** Work, private life and experiments each get their own files and programs.
  A problem in one qube should stay there.
- **Open what you do not trust.** Potentially harmful software runs in a qube, and not on your
  main system, which it could infect.
- **Keep Ubuntu clean.** Programs and what they need are in a qube or its template, and not in
  Ubuntu. Delete the qube, and its files and programs are gone.
- **Use different systems side by side.** Each qube starts from a template, such as Fedora, and its
  windows appear next to those of Ubuntu.
- **System files that stay intact.** Qubes share a template that they cannot change. A qube keeps
  only `/home`, `/usr/local` and `/rw`. Everything else is fresh after a restart, so a program
  installed into the system of a qube, for example with `dnf`, is gone then. To stay, it must be in
  the template or in one of these three places.
- **Try things and throw them away.** A disposable qube forgets everything when it is closed.
- **Back up and restore** a whole qube.

## Between Ubuntu and Qubes OS

Qubes OS isolates better, but it replaces your operating system, and installing and maintaining it
takes effort. Anyqube aims for something in between: more separation than programs running directly
on Ubuntu, and less effort than Qubes OS. The price is that **isolation is weaker than on Qubes OS**,
see [Security](#security).

**Anyqube is at an early stage, and for test data only.** Do not use it yet for a real qube, private
data or harmful software.

## Make and use qubes

```
make                          # builds what a Fedora qube needs, and downloads the template once
./bin/anyqube create work     # a new qube with an empty private disk
./bin/anyqube start work      # runs it in this terminal; Ctrl-C stops it cleanly
./bin/anyqube list            # all qubes, and whether they run
./bin/anyqube delete work     # asks first, then deletes the qube and its files
```

`make` needs the packages that [DEVELOPMENT.md](DEVELOPMENT.md) names for `make test-runner-fedora`.
The download is about 860 MB. The checkout can be in your home folder.

While a qube runs, use it from another terminal:

```
./bin/anyqube run work ls -l "my file"   # one command, with its exit code
./bin/anyqube terminal work              # a terminal in the qube; needs tmux
```

Do not type `sudo` before any of these. `start`, `run` and `terminal` call it themselves, so they may
ask for your password. Closing the terminal of `start` also stops the qube cleanly. Before you shut
Ubuntu down, stop your qubes: otherwise a file written just before can be lost
([#43](https://github.com/anyqube/anyqube/issues/43)). Programs with windows do not work yet.

A new qube has 2 GB of memory, the internet, and a private disk of up to 10 GB that takes only the
space it uses. `create --memory 4G --disk 20G --no-network work` changes that. The qubes are in
`~/.local/share/anyqube`, which only you can open. Deleting or moving this checkout does not harm them.

## What does not work yet

Still to do for version 0.1, a Fedora qube with network and windows:

- [ ] Show the windows of Fedora programs on the Ubuntu desktop
  ([#111](https://github.com/anyqube/anyqube/issues/111),
  [#112](https://github.com/anyqube/anyqube/issues/112))
- [ ] Test a real Fedora program in its window
  ([#113](https://github.com/anyqube/anyqube/issues/113))
- [ ] A guide from a fresh Ubuntu to a Fedora window
  ([#118](https://github.com/anyqube/anyqube/issues/118))

**Fedora has no windows before [#112](https://github.com/anyqube/anyqube/issues/112), so leave
`"windows"` off in the settings of a qube until then.** Otherwise the qube does not start,
or it is stopped 300 seconds after its private disk is ready.

[All open issues of 0.1](https://github.com/anyqube/anyqube/issues?q=is%3Aopen+milestone%3A%220.1+Fedora+with+network+and+windows%22)

## Next milestones

- **0.2 Daily use:** work in a test qube all day. With copy and paste, copying files, sound, and the
  normal Fedora template instead of the minimal one.
  [Open issues of 0.2](https://github.com/anyqube/anyqube/issues?q=is%3Aopen+milestone%3A%220.2+Daily+use%22)
- **0.3 Ready for real data:** everything that must be safe before a real qube runs. With firewall
  rules for each qube, and a message about every repair of a private disk.
  [Open issues of 0.3](https://github.com/anyqube/anyqube/issues?q=is%3Aopen+milestone%3A%220.3+Ready+for+real+data%22)

The direction is not fully settled. Disposable qubes, backups, moving qubes from Qubes OS, templates
other than Fedora, USB devices and graphics cards are not planned in a version yet.

## Where to look

- [DEVELOPMENT.md](DEVELOPMENT.md): running the tests, and running a VM by hand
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
