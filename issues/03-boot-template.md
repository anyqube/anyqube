Boot a minimal Fedora template with a fake private disk

## Goal
A script in `template/` builds a small Fedora image, kernel and initramfs. The VM
boots them with a read-only root, a temporary layer and a private disk.

## Pass test
- Deleting the output and rebuilding gives a working image.
- A file in `/home` survives a restart and a template rebuild.
- A change in `/etc` is gone after a restart.
- It fits on a 14 GB CI runner.

## Out of scope
Qubes agents and any graphical program.
