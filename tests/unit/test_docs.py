# SPDX-License-Identifier: GPL-2.0-or-later
"""The links in our guides and in docs/ lead to files and headings that exist."""
import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).parents[2]


def text(path):
    """The file without its blocks of code, where a # is no heading."""
    return re.sub(r"^```.*?^```", "", path.read_text(encoding="utf-8"), flags=re.M | re.S)


def anchors(path):
    """The names that GitHub gives to the headings."""
    return {re.sub(r"[^\w\- ]", "", heading.lower()).replace(" ", "-")
            for heading in re.findall(r"^#+ (.+?) *$", text(path), re.M)}


def links(name):
    return re.findall(r"\]\(([^)\s]+)\)", text(ROOT / name))


class Links(unittest.TestCase):
    def test_lead_somewhere(self):
        docs = sorted(f"docs/{path.name}" for path in (ROOT / "docs").glob("*.md"))
        self.assertIn("docs/design.md", docs)
        for name in "README.md", "DEVELOPMENT.md", "AGENTS.md", *docs:
            for link in links(name):
                if link.startswith("https://"):
                    continue  # a test without network cannot check it
                with self.subTest(file=name, link=link):
                    path, _, anchor = link.partition("#")
                    target = (ROOT / name).parent / path if path else ROOT / name
                    self.assertTrue(target.exists())
                    if anchor:
                        self.assertIn(anchor, anchors(target))

    def test_readme_names_the_development_guide(self):
        self.assertIn("DEVELOPMENT.md", links("README.md"))


if __name__ == "__main__":
    unittest.main()
