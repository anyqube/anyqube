<!-- SPDX-License-Identifier: GPL-2.0-or-later -->
# Goal

Take an app qube from a Qubes OS backup, start it on an ordinary Ubuntu desktop, and use
it as before.

The maintainer owns this file. Change it only when he decides so. How we get there is in
[design.md](design.md), what we know is in [architecture.md](architecture.md).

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

## Not now

- macOS and Windows. Both are wanted later, so say so when a choice rules them out.
- Replacing Qubes OS. The Ubuntu host handles the desktop, USB and network itself, so
  isolation is weaker.
- Running system qubes such as `sys-net`, `sys-usb` or `dom0`.
- Windows qubes.

## Milestones

Each one is useful to test alone, and builds on those before it.

The channel, boot, settings and commands already work with the official Fedora template
and a fake private disk.

| Version | Done when |
| --- | --- |
| [0.1 Fedora with network and windows](https://github.com/anyqube/anyqube/milestone/1) | A Fedora program shows its window on the desktop and reaches the internet |
| [0.2 Daily use](https://github.com/anyqube/anyqube/milestone/2) | The maintainer can work in a test qube all day. With copy and paste, copying files, and sound |
| [0.3 Ready for real data](https://github.com/anyqube/anyqube/milestone/3) | Everything that must be safe before a real qube is finished. With firewall rules per qube |

Not planned in a version yet: moving qubes from Qubes OS, USB devices and a GPU. The
maintainer looks at them again after 0.1.

Only the maintainer uses a real qube, on their own computer and never in CI.

## How to judge an idea

1. Does it bring the next milestone closer?
2. Does the qube still behave the same?
3. Can the private disk be harmed? Then no.
4. Can it be tested without real qube data?
5. Is there a smaller version that already helps?
