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

| | Milestone | Done when | State |
| --- | --- | --- | --- |
| 1 | Channel | A VM and its host exchange data through our vchan library | Done |
| 2 | Boot | A rebuilt Fedora template starts with a fake private disk, and `/home` survives a rebuild | Issue #3 |
| 3 | Settings | The qube takes its hostname and time zone from the host | Issue #4 |
| 4 | Commands | The host runs a program in the qube, and requests without a rule are refused | Issue #5 |
| 5 | Network | The qube reaches the internet, and the host enforces its firewall rules | No issue yet |
| 6 | Windows | A program in the qube shows a usable window on the desktop, with clipboard | No issue yet |
| 7 | Sound | Video plays with sound, and the microphone works when allowed | No issue yet |
| 8 | Real use | A copy of a real qube from a backup is used for a normal working day | No issue yet |
| 9 | Devices | A USB device, then optionally a GPU, works in the qube | No issue yet |

Milestone 8 is done by the maintainer on his own computer, never in CI.

## How to judge an idea

1. Does it bring the next milestone closer?
2. Does the qube still behave the same?
3. Can the private disk be harmed? Then no.
4. Can it be tested without real qube data?
5. Is there a smaller version that already helps?
