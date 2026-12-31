<!-- SPDX-License-Identifier: GPL-2.0-or-later -->
# Architecture

How the parts fit together, and what we know about Qubes OS and about running a qube
without it. The aim is in [README.md](../README.md), decisions are in [design.md](design.md).
Every fact is marked:

- **tested**: we ran it
- **read**: seen in the source code or official documentation, not run by us
- **assumed**: not checked yet

Collected on 29 December 2026 from the development branches (Qubes 4.4 components).

## Overview

The host we build for is Ubuntu 26.04. CI runs every test there, with QEMU 10.2 and Linux 7.0. (tested)

The planned system. The vchan library and a small runner exist today, and the official
template boots in tests. The runner starts it with a private disk and gives it its settings.

```
 Ubuntu host                                    Qube (VM on QEMU/KVM)
 +------------------------------+               +------------------------------+
 | runner (replaces qubesd)     |  starts VM    | Qubes template, read-only    |
 |   QEMU, locked down          | ------------> |   + temporary layer          |
 |                              |               | copy of the private disk     |
 | qubesdb-daemon               |               | QubesDB client               |
 | qrexec-daemon + policy       |  vchan over   | qrexec agent                 |
 | qubes-guid                   | <--vsock----> | GUI agent                    |
 | sound program                |               | sound agent                  |
 |                              |               |                              |
 | shared memory                | <---NVDIMM--> | window pixels                |
 | network, firewall            | <--virtio---> | network card                 |
 | USB, PCI                     | -QEMU/VFIO--> | attached devices             |
 +------------------------------+               +------------------------------+
```

The line between the two boxes is the security boundary. Everything that crosses it from
right to left is hostile input.

| Component | Where | State |
| --- | --- | --- |
| vchan library | `vchan-vsock/` | Works in tests |
| VM test | `tests/vsock/` | Runs in CI |
| Template start | `template/` | Boots in tests with a fake private disk |
| QubesDB | upstream, unchanged | Runs in a tiny VM and in the template in CI; not in a real qube |
| qrexec and policy | upstream, unchanged; `runner/qrexec_policy.py` | Runs commands in the template in CI; not in a real qube |
| Runner | `runner/` | Starts and stops a tiny VM with QubesDB, and the template with a fake private disk, in CI |
| Network | `runner/network.py`, with `passt` and `nft` of Ubuntu | Gives the template a made-up internet in CI. By hand, Fedora opened a page of the real one, through the private network of the test with a relay to Ubuntu's resolver. The runner directly in the computer's own network is not tested |
| Display, sound, devices | open | No issue yet |

## Parts of a qube

- An app qube owns only its private disk. The system comes from its template. A backup of
  an app qube holds the private disk; settings are in `qubes.xml`. (read)
- Disks: `xvda` root, `xvdb` private, `xvdc` swap and temporary data, `xvdd` kernel
  modules. The template's `fstab` expects `/dev/mapper/dmroot` and `/dev/xvdb`. (read)
- Kernel, initramfs and modules normally come from the Qubes host, not from the
  template. (read)
- `qubes-sysinit` waits for `/dev/xen/xenbus` without a time limit. It also needs
  QubesDB. The template start removes the wait. (tested)

## Channels

Qubes programs talk through the vchan library. The library is the main place to replace Xen.

| Channel | vchan port | Listens | Host program |
| --- | --- | --- | --- |
| Settings (QubesDB) | 111 | host | `qubesdb-daemon` |
| Commands (qrexec) | 512 | qube | `qrexec-daemon` |
| qrexec data | 513 and up | either | `qrexec-daemon`, `qrexec-client` |
| Sound, microphone | 4713, 4714 | qube | `pacat-simple-vchan` |
| Display, input, clipboard | 6000 | qube | `qubes-guid` |

(read)

- `qrexec-daemon` takes a `--policy-program` option, so it can run without `qubesd`. (tested)
- It asks the socket `/run/qubes/policy.sock` before that program. Whoever starts the daemon
  must make sure that no such socket answers. (read)
- The runner puts a file of root in that place before any QubesDB daemon starts. A QubesDB
  daemon cannot replace or delete it, and connecting to it fails. `qrexec-daemon`
  then goes on to our program. (tested)
- It refuses a call if the program is missing, fails or is killed, but waits for one that
  hangs. (tested; the waiting is read)
- Software updates in a template use a proxy at `127.0.0.1:8082`. (read)

## Our vchan library

- Works over vsock in both directions between a real VM and its host, 100 MiB each way
  with checksums, also on a GitHub runner. (tested)
- Refuses a peer with the wrong CID. (tested in unit tests, with simulated CIDs)
- `libvchan_close` tries to send what is queued for about 5 seconds, then drops it, so a
  qube can't hang the host. (tested)
- A disconnect is signalled once. Programs must check `libvchan_is_open`. (tested)
- Non-blocking `send` and `recv` return 0 when they would have to wait, like Xen. (tested)
- A blocking connect waits forever for a qube that never starts. (read)
- A program in a qube gives up connecting to the host after about 10 seconds. (tested)
- Two threads must not wait on the same connection: after a disconnect one of them can wait
  forever. Check this again before the display and sound programs are added. (read)
- QubesDB runs with it unchanged, between a tiny VM and its host. (tested)
- qrexec runs with it unchanged and passes its own socket tests, over local sockets in
  place of vsock. It also runs commands in the template over vsock. (tested)
- A forked child does not keep a connection open. A fork while another thread is still
  connecting can. (tested; the exception is read)
- It derives from `qubes-core-vchan-socket`, which is GPL 2 or later.
  `qubes-core-vchan-xen` is GPL 2 only. (read)

## Display

- Window messages use port 6000. The pixels do not: the qube shares its memory pages with
  the host through Xen, and sends only the references. (read)
- With `"windows": true` the runner gives the qube such memory, as a virtual memory module
  (NVDIMM). Fedora loads the drivers by itself and has it as `/dev/dax0.0`. (tested)
- Plan: this memory for the pixels, a change in the qube's X driver
  (`xf86-video-dummy` in `qubes-gui-agent-linux`), and a change in `qubes-guid`. (assumed)
- We do not use QEMU's `ivshmem` device. Reading its memory in the qube depends on the processor
  and on how Linux maps it. On GitHub's runners, through write-combining, as an X server maps it:
  less than 400 MB/s on AMD, where a cached mapping reached 7900 to 18900. On Intel every mapping reached more than 6000, also the
  uncached one. So the memory was really cached there, and Intel is not shown to be fast at
  write-combining. `make test-memory` measures it; these are the middle speeds of the first
  35 measurements. (tested in VMs inside a VM, not on a real computer)
- As a virtual memory module (NVDIMM, `/dev/dax0.0`) the same memory is read fast on both: in
  every run more than 10000 MB/s on AMD and more than 6000 on Intel. (tested in the same way)
- `qubes-guid` is an X11 program. On Ubuntu it needs XWayland. (assumed to work)

## Network

- The minimal template does not contain the network scripts of Qubes OS; they come from the
  package `qubes-core-agent-networking`. (read)
- Its udev rule expects a Xen network card. The scripts take the address from QubesDB, and expect
  the gateway at MAC `fe:ff:ff:ff:ff:ff`. DNS is 10.139.1.1 and 10.139.1.2. (read)
- Qubes enforces firewall rules in the network qube, not in the qube itself. Without
  Qubes, the host must do it. (read)

## Devices

- USB: QEMU's own passthrough needs no Qubes software. The host sees the device first, so
  this isolates less than `sys-usb`. (read)
- PCI and NVIDIA GPUs: VFIO on Linux. Needs an IOMMU and another GPU for the host. (read)

## Testing

- Free GitHub runners start KVM and vsock. GitHub calls nested VMs unsupported, so this
  can stop working. (tested)
- They have 14 GB of disk. (read)

## Open questions

Settle these with a small test before building on top of them.

1. Do the Qubes programs work unchanged with our vchan library?
2. How does the qube start without `/dev/xen/xenbus`: a patch, or a stand-in?
3. Is the shared memory fast enough for video, with a real X server on it?
4. Does `qubes-guid` behave well under XWayland?
5. Settled: QEMU makes the network card, and the runner sets the rule. See [design.md](design.md#network).
