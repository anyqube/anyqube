<!-- SPDX-License-Identifier: GPL-2.0-or-later -->
# The VM test

`make test-vm` boots a tiny VM and checks that it can talk to the host over vsock.

The **host** is the machine that runs the test. The **guest** is the VM, which stands
in for a qube.

## What happens

`run.sh` starts two programs on the host, then boots the guest, which runs one program.
The guest gets a random CID, its number on vsock, so that two tests can run side by side.

```
host                                              guest (random CID)

host.py      port (CID << 16) | 111   <--------  init: 1. hello
vchan_host   port (CID << 16) | 112   <--------  init: 2. bulk transfer
vchan_host   ----------------------->  port 65536 + 113  init: 3. bulk transfer,
                                                         the guest listens
```

1. `vchan_host` connects to its own port from the host. The host's CID is not the
   guest's, so the vchan library must close this connection and keep waiting.
2. `vchan_host` also starts connecting to the guest's port 65536 + 113, before the VM
   boots. It keeps retrying until the guest listens.
3. The guest says hello to `host.py`. The reply names the guest's CID.
4. The guest sends 100 MiB to `vchan_host` with a CRC-32, then receives 100 MiB
   with a CRC-32 back.
5. The guest listens on port 65536 + 113. The host's connection succeeds, and the
   guest sends 100 MiB, then receives 100 MiB, in the same way. The guest then closes
   the vchan, and the host must see the disconnect within 5 seconds.
6. The guest powers off.

A program in the guest gives up connecting to the host after about 10 seconds, so the host
programs must listen by then. The host keeps trying to reach the guest without a limit.

The test passes only if the guest and both host programs report success.

## Files

| File | Runs on | What it is |
| --- | --- | --- |
| `run.sh` | host | Builds the guest's initramfs, starts everything, checks the results |
| `init.c` | guest | The only program in the VM: loads drivers, then does the hello and both bulk transfers |
| `host.py` | host | The hello exchange. Plain sockets, no vchan library |
| `vchan_host.c` | host | The wrong-CID check and both bulk transfers (host listens, host connects), using `vchan-vsock/` |
| `hello.h` | guest | The guest's half of the hello exchange |
| `bulk.h` | both | The bulk transfer. Guest and host use the same send and receive code |

Both ends of the bulk transfers use `vchan-vsock/`. The hello exchange does not.

## What you need

- `/dev/kvm` and `/dev/vhost-vsock`
- the `vsock_loopback` kernel module, for the wrong-CID check
- `qemu-system-x86_64`, `cpio`, a static C library, and `zstd` or `xz` if your kernel
  modules are compressed that way
- root or `sudo`

`run.sh` uses your running kernel for the guest. These variables change the defaults:

| Variable | Default |
| --- | --- |
| `ANYQUBE_CID` | random, from 3 to 65535 |
| `GUEST_KVER` | `uname -r` |
| `GUEST_KERNEL` | `/boot/vmlinuz-$GUEST_KVER` |

## When it fails

Look in `build/`: `guest.log` (the VM's console), `host.log` (`host.py`) and
`vchan_host.log`. CI keeps these logs as the `vm-logs` artifact.

## Not covered

- The unit tests in `tests/unit/` cover the rest of the library without a VM. There,
  local sockets stand in for vsock.
