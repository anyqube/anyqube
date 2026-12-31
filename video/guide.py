# SPDX-License-Identifier: GPL-2.0-or-later
"""What the video takes from the guide in README.md, which is every text in it, and what the last
video showed."""
import hashlib
import pathlib
import re

TOP = pathlib.Path(__file__).resolve().parents[1]
VIDEO, SHOWN = TOP / "video/try.gif", TOP / "video/try.txt"
LARGEST = 5_000_000  # bytes
PLACES = ["packages", "download", "PATH", "build", "create and start", "second terminal",
          "window of Fedora", "tidy up"]
NOTE = "# What video/try.gif shows, and its SHA-256. \"make video\" writes both files.\n"


def steps(text):
    """What to type at each of PLACES: pairs of a comment and its command, from the marked blocks of
    README.md. A comment that no command follows has None."""
    blocks = re.findall(r"^<!-- video: (.+?) -->\n```\n(.*?)^```$", text, re.M | re.S)
    if [place for place, _ in blocks] != PLACES:
        raise ValueError(f"README.md must have one marked block for each of these: {PLACES}")
    found = {}
    for place, block in blocks:
        found[place], comment = [], None
        for line in re.sub(r"\s*\\\n\s*", " ", block).splitlines():
            if not line.startswith("# "):
                if comment is None:
                    raise ValueError(f"README.md must explain this in a comment above it: {line}")
                found[place].append((comment, line))
                comment = None
                continue
            if comment:
                found[place].append((comment, None))
            comment = line
        if comment:
            found[place].append((comment, None))
    return found


def stop(text):
    """How the guide says that the qube is stopped, as a comment: no command does that."""
    found = re.search(r"\*\*([^*\n]*Ctrl-C[^*\n]*)\*\*", text)
    if not found:
        raise ValueError("README.md must say in bold, in one line, where the reader presses Ctrl-C")
    return f"# {found[1]}"


def skipped(text):
    """What the video says while a waiting time is shortened."""
    found = re.search(r'Where it says "([^"\n]+)"', text)
    if not found:
        raise ValueError('README.md must say below the video: Where it says "..."')
    return found[1]


def titles(text):
    """The title of the guide, and those of its four chapters."""
    before, _, after = text.partition("<!-- video: ")
    title = re.findall(r"^## (.+)$", before, re.M)[-1]
    guide = before[before.rindex(f"## {title}"):] + re.split(r"^## ", after, maxsplit=1, flags=re.M)[0]
    chapters = re.findall(r"^### (.+)$", guide, re.M)
    if len(chapters) != 4:
        raise ValueError(f"the guide in README.md must have four chapters with ###, not {chapters}")
    return [title, *chapters]


def pause(text):
    """Seconds for a slow reader: one for every two words, and never less than three."""
    return max(3, len(text.split()) / 2)


def shown(text, video):
    """The text of try.txt for this guide and this video."""
    lines = [f"title: {title}\n" for title in titles(text)]
    lines += [f"{place}: {line}\n" for place, block in steps(text).items()
              for step in block for line in step if line]
    lines += [f"to stop: {stop(text)}\n", f"while it waits: {skipped(text)}\n"]
    return NOTE + "".join(lines) + f"{hashlib.sha256(video).hexdigest()}\n"
