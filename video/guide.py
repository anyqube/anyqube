# SPDX-License-Identifier: GPL-2.0-or-later
"""The commands of the guide in README.md that the video shows, and those that it showed."""
import hashlib
import pathlib
import re

TOP = pathlib.Path(__file__).resolve().parents[1]
VIDEO, SHOWN = TOP / "video/try.gif", TOP / "video/try.txt"
LARGEST = 5_000_000  # bytes
PLACES = ["first terminal", "second terminal", "window of Fedora", "first terminal, after Ctrl-C"]
NOTE = "# What video/try.gif shows, and its SHA-256. \"make video\" writes both files.\n"


def commands(text):
    """What to type in each of PLACES: the marked blocks of README.md, without comments."""
    blocks = re.findall(r"^<!-- video: (.+?) -->\n```\n(.*?)^```$", text, re.M | re.S)
    if [place for place, _ in blocks] != PLACES:
        raise ValueError(f"README.md must have one marked block for each of these: {PLACES}")
    return [[re.sub(r"\s+#.*", "", line) for line in block.splitlines()] for _, block in blocks]


def shown(blocks, video):
    """The text of try.txt for this video."""
    lines = [f"{place}: {line}\n" for place, block in zip(PLACES, blocks) for line in block]
    return NOTE + "".join(lines) + f"{hashlib.sha256(video).hexdigest()}\n"
