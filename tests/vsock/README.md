<!-- SPDX-License-Identifier: GPL-2.0-or-later -->
# The VM test

`make test-vm` boots a tiny VM and checks that it can talk to the host over vsock.

The **host** is the machine that runs the test. The **guest** is the VM, which stands
in for a qube.

## What happens

`run.sh` starts two programs on the host, then boots the guest, which runs one program.

```
host                                              guest (CID 4242)

host.py      port (4242 << 16) | 111  <--------  init: 1. hello
vchan_host   port (4242 << 16) | 112  <--------  init: 2. bulk transfer
```

1. `vchan_host` connects to its own port from the host. The host's CID is not the
   guest's, so the vchan library must close this connection and keep waiting.
2. The guest says hello to `host.py`. The reply names the guest's CID.
3. The guest sends 100 MiB to `vchan_host` with a CRC-32, then receives 100 MiB
   with a CRC-32 back.
4. The guest powers off.

The test passes only if the guest and both host programs report success.

## Files

| File | Runs on | What it is |
| --- | --- | --- |
| `run.sh` | host | Builds the guest's initramfs, starts everything, checks the results |
| `init.c` | guest | The only program in the VM: loads drivers, then does the two exchanges |
| `host.py` | host | The hello exchange. Plain sockets, no vchan library |
| `vchan_host.c` | host | The wrong-CID check and the bulk transfer, using `vchan-vsock/` |
| `hello.h` | guest | The guest's half of the hello exchange |
| `bulk.h` | both | The bulk transfer. Guest and host use the same send and receive code |

Both ends of the bulk transfer use `vchan-vsock/`. The hello exchange does not.

## What you need

- `/dev/kvm` and `/dev/vhost-vsock`
- the `vsock_loopback` kernel module, for the wrong-CID check
- `qemu-system-x86_64`, `cpio`, a static C library, and `zstd` or `xz` if your kernel
  modules are compressed that way
- root or `sudo`

`run.sh` uses your running kernel for the guest. These variables change the defaults:

| Variable | Default |
| --- | --- |
| `ANYQUBE_CID` | `4242` |
| `GUEST_KVER` | `uname -r` |
| `GUEST_KERNEL` | `/boot/vmlinuz-$GUEST_KVER` |

## When it fails

Look in `build/`: `guest.log` (the VM's console), `host.log` (`host.py`) and
`vchan_host.log`. CI keeps these logs as the `vm-logs` artifact.

## Not covered

- The guest connects and the host listens. Nothing tests the other direction, where
  the host connects to the guest.
- `libvchan_client_init_async` is not run over real vsock.
- The unit tests in `tests/unit/` cover the rest of the library without a VM. There,
  local sockets stand in for vsock.
