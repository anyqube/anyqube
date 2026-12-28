# SPDX-License-Identifier: GPL-2.0-or-later
"""Runs scripts/agent-task.sh against a fake gh command."""
import json
import os
import pathlib
import subprocess
import tempfile
import unittest

SCRIPT = pathlib.Path(__file__).resolve().parents[2] / "scripts" / "agent-task.sh"
FAKE_GH = '#!/bin/bash\nf="$FAKE/$(echo "${@: -1}" | tr "/?&=:" _)"\n[ -f "$f" ] && cat "$f"\n'


class AgentTaskTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = pathlib.Path(tmp.name)
        (self.dir / ".git/info").mkdir(parents=True)
        (self.dir / "gh").write_text(FAKE_GH)
        (self.dir / "gh").chmod(0o755)

    def api(self, path, data):
        (self.dir / f"repos_me_proj_{path}").write_text(json.dumps(data))

    def run_script(self, number="", head_branch=""):
        env = dict(os.environ, PATH=f"{self.dir}:{os.environ['PATH']}", FAKE=self.dir,
                   NUMBER=number, HEAD_BRANCH=head_branch, OWNER="me", GITHUB_REPOSITORY="me/proj",
                   GITHUB_OUTPUT=str(self.dir / "out"), GITHUB_RUN_ID="99")
        return subprocess.run([SCRIPT], cwd=self.dir, env=env, capture_output=True, text=True)

    def issue(self, **extra):
        self.api("issues_2", {"number": 2, "state": "open", "title": "T", "body": "B",
                              "user": {"login": "Me"}, **extra})

    def pull(self, ref="agent/issue-2-99", repo="me/proj"):
        self.api("issues_5", {"number": 5, "state": "open", "user": {"login": "claude[bot]"},
                              "pull_request": {}})
        self.api("pulls_5", {"head": {"ref": ref, "repo": {"full_name": repo}}})

    def test_owner_issue(self):
        self.issue()
        result = self.run_script("2")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("# Issue #2: T", (self.dir / ".agent/task.md").read_text())
        self.assertIn("branch=agent/issue-2-99", (self.dir / "out").read_text())

    def test_refuses_strangers_closed_issues_and_bad_numbers(self):
        self.issue(user={"login": "stranger"})
        self.assertNotEqual(self.run_script("2").returncode, 0)
        self.issue(state="closed")
        self.assertNotEqual(self.run_script("2").returncode, 0)
        for bad in ("0", "2; id", "../2", "2\nx"):
            self.assertNotEqual(self.run_script(bad).returncode, 0)

    def review(self, state, when, body="", login="Me", number=7):
        return {"id": number, "state": state, "submitted_at": when, "body": body,
                "user": {"login": login}}

    def test_rejection_uses_only_the_owners_latest_review(self):
        self.pull()
        self.api("pulls_state_open_head_me_agent_issue-2-99", [{"number": 5}])
        self.api("pulls_5_reviews", [
            self.review("CHANGES_REQUESTED", "2026-01-01", "old point", number=6),
            self.review("CHANGES_REQUESTED", "2026-01-02", "fix this"),
            self.review("COMMENTED", "2026-01-03", "just a thought", number=8),
            self.review("CHANGES_REQUESTED", "2026-01-04", "evil", "stranger", 9)])
        self.api("pulls_5_reviews_7_comments", [
            {"user": {"login": "stranger"}, "path": "a", "line": 1, "body": "evil"},
            {"user": {"login": "me"}, "path": "b.c", "line": 7, "body": "check length"}])
        for args in ({"number": "5"}, {"head_branch": "agent/issue-2-99"}):
            result = self.run_script(**args)
            self.assertEqual(result.returncode, 0, result.stderr)
            task = (self.dir / ".agent/task.md").read_text()
            self.assertIn("fix this", task)
            self.assertIn("b.c, line 7", task)
            for absent in ("evil", "old point", "just a thought"):
                self.assertNotIn(absent, task)
            self.assertIn("number=5", (self.dir / "out").read_text())

    def test_refuses_without_a_standing_rejection(self):
        self.pull()
        self.api("pulls_5_reviews_7_comments", [])
        rejected = self.review("CHANGES_REQUESTED", "2026-01-01", "x")
        for reviews in ([], [self.review("COMMENTED", "2026-01-01", "x")],
                        [rejected, self.review("APPROVED", "2026-01-02")],
                        [self.review("CHANGES_REQUESTED", "2026-01-01", "x", "stranger")]):
            self.api("pulls_5_reviews", reviews)
            result = self.run_script("5")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("has not requested changes", result.stderr)

    def test_refuses_forks_and_other_branches(self):
        self.api("pulls_5_reviews", [self.review("CHANGES_REQUESTED", "2026-01-01", "x")])
        self.api("pulls_5_reviews_7_comments", [])
        for args, why in (({"repo": "x/proj"}, "fork"), ({"ref": "main"}, "agent branch")):
            self.pull(**args)
            result = self.run_script("5")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(why, result.stderr)
        for bad in ("main", "agent/issue-2-99&state=all", ""):
            self.assertNotEqual(self.run_script(head_branch=bad).returncode, 0)


if __name__ == "__main__":
    unittest.main()
