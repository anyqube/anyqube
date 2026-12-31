# Anyqube

Let your qubes run anywhere.

> An independent project, not affiliated with or endorsed by the Qubes OS Project.

[Qubes OS](https://www.qubes-os.org/) keeps the parts of your digital life apart, each in a virtual
machine of its own, called a qube. Anyqube aims to run such a qube on an ordinary Ubuntu desktop:
with its own files, settings and programs, and with its windows next to those of Ubuntu.

It is for people who use Qubes OS and want to use a qube on a computer without it. Today it is
only useful to those who want to help build or test it.

**Early, and for test data only.** Do not use it for a real qube or for anything private.
**Isolation is weaker than on Qubes OS**, see [Security](#security).

## What works today

Automated tests cover each of these, with made-up data and the official minimal Fedora template of
Qubes OS. A template is the system that qubes share.

- Fedora starts in a virtual machine (QEMU/KVM, without Xen). The template is never modified, and
  several qubes can use it at once.
- Each qube has a private disk of its own. Files in `/home` are still there after a restart.
- You can run commands in a qube and open a terminal in it.
- Ctrl-C stops a qube cleanly.
- A qube has no network unless you switch it on. Then it reaches the internet over IPv4, but not
  your computer or home network. The tests use a made-up internet; with a computer's own
  connection this is not tested yet.

There is no simple way to do this yet: you build the parts and write a settings file by hand, as
[DEVELOPMENT.md](DEVELOPMENT.md) describes.

## What does not work yet

- Windows of a qube on the Ubuntu desktop. The parts are being built, but no Fedora program shows
  its window yet.
- Copy and paste, copying files, and sound.
- USB devices and graphics cards.
- Your own qubes from Qubes OS. No real qube has been started, and nothing imports one.

## Where it is heading

The aim is to take a qube from a Qubes OS backup, start it on Ubuntu, and use it as before.
The next steps:

1. [Fedora with network and windows](https://github.com/anyqube/anyqube/milestone/1)
2. [Daily use](https://github.com/anyqube/anyqube/milestone/2), with copy and paste, copying files
   and sound
3. [Ready for real data](https://github.com/anyqube/anyqube/milestone/3)

The direction is not fully settled. Moving qubes from Qubes OS, USB devices and graphics cards, for
example, are not planned in a version yet. Anyqube is not meant to replace Qubes OS.
[docs/goal.md](docs/goal.md) says what is decided and what is not.

## Where to look

- [DEVELOPMENT.md](DEVELOPMENT.md): running the tests, and running a VM by hand
- [docs/goal.md](docs/goal.md): the aim and the milestones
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
