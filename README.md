![Anyqube: compartments in the style of Qubes OS, on any operating system. Ubuntu is under construction, other systems are undecided.](docs/anyqube-header.svg)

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

## Try a Fedora program in a qube, and throw it away

This takes you from a fresh Ubuntu 26.04 to a program of Fedora in its own window. You install a small
program in a qube, use it, and delete everything again.

![The four steps below, from the packages to the deleted qube](video/try.gif)

*The video shows the same four steps. Where it says "waiting time, shortened", it skips a part. It leaves out the
password that Ubuntu may ask for.*

You need:

- **Ubuntu 26.04 on a computer with KVM**, which nearly every PC has. If it is switched off in the
  firmware, `start` says so.
- **About 6 GB of free disk space**, and a download of about 860 MB by `make`, besides the packages of
  Ubuntu.
- **8 GB of memory** are comfortable: a running qube can use 2.5 GB.

### 1. Install

Open a terminal on Ubuntu. Lines that begin with `#` are explanations, and you need not type them. First the
packages that Anyqube needs:

<!-- video: packages -->
```
# get the list of packages (Ubuntu asks for your password)
sudo apt update
# install dependencies (Ubuntu downloads them)
sudo apt install make gcc git curl cpio rpm kmod e2fsprogs pkg-config libc6-dev libsystemd-dev \
    libx11-dev libx11-xcb-dev libxext-dev libxcb1-dev libxcb-shm0-dev libxcb-util-dev libpng-dev \
    libnotify-dev libconfig-dev qemu-system-x86 passt nftables tmux
```

Ubuntu can ask for your password, and asks before it installs. Press Enter to agree. At the end it waits for the
next command, and no line begins with `Error`.

Then download Anyqube into your home folder:

<!-- video: download -->
```
# download Anyqube
git clone https://github.com/anyqube/anyqube.git
```

It says `Cloning into 'anyqube'` and ends with `done`.

Make the command `anyqube` work in every folder and every new terminal. The first command adds one line to
`~/.bashrc`, the second one reads it in this terminal. Both print nothing:

<!-- video: PATH -->
```
# make the command anyqube work in every new terminal
echo 'export PATH="$HOME/anyqube/bin:$PATH"' >> ~/.bashrc
# and in this terminal
source ~/.bashrc
```

Build it:

<!-- video: build -->
```
# go to the folder of Anyqube
cd anyqube
# build it, which downloads Fedora once
make
```

`make` downloads Fedora once and builds what a qube needs. This takes some minutes, and many lines go by. At
the end the terminal waits for the next command, and the last lines name no error.

### 2. Create and start a qube

<!-- video: create and start -->
```
# create a qube
anyqube create test-qube
# start the qube (Ubuntu may ask for your password)
anyqube start test-qube
```

- `create` answers `created test-qube in` and the folder with the files of the qube.
- `start` can ask for your password. Then it says `test-qube is running`, and after up to a minute
  `programs of the qube can now open windows`. **Wait for that line.** Another line,
  `test-qube is ready and takes commands`, says that Fedora has started, but not yet that windows work.
- If the start takes long, lines that begin with `test-qube |` show what the qube is doing.
- This terminal stays busy as long as the qube runs.

### 3. Install a program in it (xeyes)

Open a second terminal on Ubuntu:

<!-- video: second terminal -->
```
# open a terminal of Fedora in its own window
anyqube run test-qube xterm
```

It can ask for your password too. Then a white window opens. Its red border and the name `[test-qube]` in
its title say that it belongs to this qube.

Click into this window of Fedora and type there, not in the terminal of Ubuntu:

<!-- video: window of Fedora -->
```
# the red border and the name show its qube
# install xeyes
sudo dnf install xeyes
# start xeyes: the eyes follow the mouse
xeyes
```

- `sudo` in Fedora asks for no password. It gives rights in this qube only, not on Ubuntu.
- `dnf` first loads its lists, then shows what it will install and asks `Is this ok`. Type `y` and press
  Enter. At the end it says `Complete!`.
- `xeyes` opens a second window with two eyes. They follow the mouse over the windows of this qube, and
  stop when it leaves them: a qube does not see the rest of your desktop.

### 4. Tidy up

Close both windows, the eyes first. Then **press Ctrl-C in the first terminal**. It says that the qube is
stopping. After some seconds you can type there again.

`xeyes` is gone now: programs that you install this way last until the qube stops. Files in `/home` of the
qube stay until you delete it. In the first terminal:

<!-- video: tidy up -->
```
# show your qubes
anyqube list
# delete test-qube and its files
anyqube delete test-qube
# to remove Anyqube too, delete its folders and its line in ~/.bashrc
```

- `list` shows `test-qube` and `stopped`.
- `delete` asks first. Type `yes` and press Enter. It says `deleted test-qube`, and the qube and its files are
  gone.

#### Remove Anyqube itself

Only if you do not want to use it again. `anyqube list` must show no qube that you want to keep.

1. Delete the folder `anyqube` in your home folder: `rm -rf ~/anyqube`
2. Delete the folder that held your qubes. This works only when it is empty: `rmdir ~/.local/share/anyqube`
3. Open `~/.bashrc` in a text editor and delete the line that you added, `export PATH="$HOME/anyqube/bin:$PATH"`.

The packages of Ubuntu can stay. Other programs may use them too.

## More about qubes

```
anyqube create --color blue work      # another colour for the border
anyqube create --memory 4G --disk 20G --no-network private
anyqube create --no-windows server    # a qube that never opens windows
anyqube start --no-windows work       # without windows, for this start only
anyqube run work ls -l "my file"      # one command, with its exit code
anyqube terminal work                 # a terminal in the qube, inside your terminal
```

- **Windows are on for every qube**, with a red border, also for qubes that you made with an older version.
  The colours are `red`, `orange`, `yellow`, `green`, `gray`, `blue`, `purple` and `black`.
- **A new qube has** 2 GB of memory, the internet, and a private disk of up to 10 GB that takes only the
  space it uses.
- **Do not type `sudo` before `anyqube`.** `start`, `run` and `terminal` call it themselves.
- **Your qubes are in** `~/.local/share/anyqube`, which only you can open. Deleting or moving this
  checkout does not harm them.
- **After you update the checkout**, run `make` in it again.
- **If `anyqube` is not found**, the line in `~/.bashrc` is missing. `./bin/anyqube` in the folder of the checkout
  works without it.

Known limits:

- For test data only, see [Security](#security).
- No copy and paste, and no sound yet.
- Each running qube needs one open terminal of Ubuntu, the one with `start`.
- **Stop all qubes before you log out or shut Ubuntu down.** Otherwise a file written just before can be
  lost ([#43](https://github.com/anyqube/anyqube/issues/43)). Closing the terminal of `start` also stops
  the qube cleanly.
- `sudo` runs programs from this checkout. Whoever can change its files can become root on your Ubuntu at
  the next `start`, `run` or `terminal`.

## What does not work yet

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

## ✉️ Get in touch

Did you stumble upon this project and have an idea, a question or a challenge to share? I would be happy to hear from you: contact-anyqube(at)14all.org
