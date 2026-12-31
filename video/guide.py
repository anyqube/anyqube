# SPDX-License-Identifier: GPL-2.0-or-later
"""What the video takes from the guide in README.md, and what the last video showed."""
import hashlib
import pathlib
import re

TOP = pathlib.Path(__file__).resolve().parents[1]
VIDEO, SHOWN = TOP / "video/try.gif", TOP / "video/try.txt"
LARGEST = 5_000_000  # bytes
PLACES = ["packages", "download", "PATH", "build", "create and start", "second terminal",
          "window of Fedora", "tidy up"]
NOTE = "# What video/try.gif shows, and its SHA-256. \"make video\" writes both files.\n"


def commands(text):
    """What to type at each of PLACES: the marked blocks of README.md, without comments."""
    blocks = re.findall(r"^<!-- video: (.+?) -->\n```\n(.*?)^```$", text, re.M | re.S)
    if [place for place, _ in blocks] != PLACES:
        raise ValueError(f"README.md must have one marked block for each of these: {PLACES}")
    return {place: [re.sub(r"\s+#.*", "", line)
                    for line in re.sub(r"\s*\\\n\s*", " ", block).splitlines()]
            for place, block in blocks}


def titles(text):
    """The title of the guide, and those of its chapters."""
    title, chapters = re.search(r"^## (Try [^\n]+)\n(.*?)^## ", text, re.M | re.S).groups()
    return [title, *re.findall(r"^### (.+)$", chapters, re.M)]


def pause(text):
    """Seconds for a slow reader: one for every two words, and never less than three."""
    return max(3, len(text.split()) / 2)


def shown(text, video):
    """The text of try.txt for this guide and this video."""
    lines = [f"title: {title}\n" for title in titles(text)]
    lines += [f"{place}: {line}\n" for place, block in commands(text).items() for line in block]
    return NOTE + "".join(lines) + f"{hashlib.sha256(video).hexdigest()}\n"
