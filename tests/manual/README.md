# Try it by hand

Each script shows one thing on an ordinary Ubuntu 24.04 computer with KVM. It says what it
does and what you should see. Run it without `sudo`: it asks for that itself, and shows each
command that needs it.

| Script | What it shows |
| --- | --- |
| `01-start-fedora.sh` | Fedora starts, takes its name and time zone from this computer, and keeps a file in `/home` after a restart |

The last line is PASS or FAIL and the folder with the logs. Ctrl-C stops everything at any
moment. If Fedora runs by then, it is shut down cleanly, which can take up to 90 seconds.

- **Not on Qubes OS.** In a qube or in dom0 the scripts refuse to start, because our programs
  would replace the real sockets there.
- **No real disk.** The scripts use only image files that they make in `build/manual/`. There is
  no option to name another disk.
- **Nothing is installed.** If a package is missing, you see the `apt` command for it. The
  template (about 850 MB) is downloaded once, after a question.
- **Nothing outside `build/manual/` changes**, with one exception: the kernel module
  `vhost_vsock` is loaded if it is not yet, and stays until the next restart. The script says so
  first. It also compares the names of our files in `/run`, `/var/log` and `/var/tmp` before and
  after. `sudo` itself keeps its usual records, such as its log.

`build/manual/source/` is a copy of the programs in this repository, made anew at every run.
They are built and run there. Change the originals, not the copy.

`tests/manual/01-start-fedora.sh --remove` deletes `build/manual/`, with the template and the logs.

`refuse-on-qubes.sh` and `run-private.sh` are parts of the scripts. Do not start them yourself.
