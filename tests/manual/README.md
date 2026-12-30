# Try it by hand

Each script shows one thing on an ordinary Ubuntu 24.04 computer with KVM. It says what it
does and what you should see. Run it without `sudo`. It needs 8 GB of free disk space at first,
4 GB later, and 2 GB of free memory.

| Script | What it shows |
| --- | --- |
| `01-start-fedora.sh` | Fedora starts, takes its name and time zone from this computer, and keeps a file in `/home` after a restart |

The last line is PASS or FAIL and the folder with the logs. Ctrl-C stops everything at any
moment. If Fedora runs by then, it is shut down cleanly, which can take up to 90 seconds.

## Rules for every script here

1. **One topic each.**
2. **Nothing changes outside `build/manual/`.** The disks there are fake, and no option names
   another disk. The script compares the names of our files in `/run`, `/var/log` and `/var/tmp`
   before and after, as far as a normal user can read them, and says how much it could not read.
   It refuses links in `build/manual/`, which could lead elsewhere. Any exception is said before it happens. There is one: the kernel module
   `vhost_vsock` is loaded if it is not yet, and stays until the next restart. `sudo` itself
   keeps its usual records, such as its log.
3. **A reason before each `sudo`.** The script says why root is needed and what the command
   changes, shows the command, and waits for a yes. Any other answer stops the script.
4. **No start on Qubes OS.** In a qube or in dom0 our programs would replace the real sockets, so
   the first command of every script is `refuse-on-qubes.sh`.

Nothing is installed: if a package is missing, you see the `apt` command for it. The template
(about 850 MB) is downloaded once, after a question.

## The folder build/manual

`build/manual/source/` is a copy of the programs in this repository, made anew at every run.
They are built and run there. Change the originals, not the copy.

`tests/manual/01-start-fedora.sh --remove` deletes `build/manual/`, with the template and the logs.

`refuse-on-qubes.sh` and `run-private.sh` are parts of the scripts. Do not start them yourself.
