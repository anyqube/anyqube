# SPDX-License-Identifier: GPL-2.0-or-later
"""Checks that the template check loses no test: its jobs together run every test that needs
Fedora, "make test-vm" and "make test-runner-windows" run the others, and the required check needs
all jobs."""
import os
import pathlib
import re
import subprocess
import tempfile
import unittest

TOP = pathlib.Path(__file__).parents[2]
WORKFLOW = (TOP / ".github/workflows/template.yml").read_text(encoding="utf-8")
CI = (TOP / ".github/workflows/ci.yml").read_text(encoding="utf-8")
MODES = re.search(r"^# Usage: run.sh \[(.+)\]$", (TOP / "tests/runner/run.sh").read_text(
    encoding="utf-8"), re.MULTILINE)[1].split("|")


def commands(*arguments):
    """What make would run, in one line each."""
    return subprocess.run(["make", "-n", *arguments], cwd=TOP, capture_output=True, text=True,
                          check=True).stdout.splitlines()


class TemplateCheck(unittest.TestCase):
    def test_every_test_of_the_runner_runs_once(self):
        loops = [line for line in commands("test-runner-fedora") if line.startswith("for test in")]
        self.assertEqual(len(loops), 1)
        fedora = re.search("in (.*); do tests/runner/run.sh", loops[0])[1].split()
        tiny = [line.split()[1] for line in commands("test-vm") + commands("test-runner-windows")
                if re.match("tests/runner/run.sh .", line)]
        self.assertEqual(sorted(fedora + tiny), sorted(MODES))
        jobs = re.findall(r'run: make test-runner-fedora FEDORA_TESTS="(.+)"', WORKFLOW)
        self.assertEqual(sorted(" ".join(jobs).split()), sorted(fedora))
        self.assertIn("run: make test-template\n", WORKFLOW)
        self.assertIn("      - run: make test-runner-windows\n", CI)
        self.assertIn("tests/disks/run.sh", commands("test-vm"))

    def test_the_required_check_needs_every_job(self):
        jobs, last = WORKFLOW.split("\njobs:\n")[1].split("\n  template:\n")
        self.assertEqual(re.findall(r"^  (\w+):$", jobs, re.MULTILINE), ["part"])
        self.assertIn("    needs: part\n    if: always()", last)
        script = re.search(r"run: \|\n((?: {10}.*\n)+)", last)[1]
        for result in "success", "failure", "cancelled", "skipped", "":
            with self.subTest(result):
                done = subprocess.run(["bash", "-ec", script], env={"RESULT": result},
                                      stdout=subprocess.DEVNULL, check=False)
                self.assertEqual(done.returncode == 0, result == "success")

    def check_failures_count(self, workflow):
        """The step with the tests is exactly this one, and nothing hides that it failed."""
        self.assertNotIn("continue-on-error", workflow)
        self.assertRegex(workflow, r"\n      - name: Test\n        run: \$\{\{ matrix\.run \}\}\n"
                         r"      [-#]")
        self.assertEqual(workflow.count("matrix.run"), 1)
        runs = re.findall(r"^            run: (.*)$", workflow, re.MULTILINE)
        self.assertEqual(len(runs), 3)
        for run in runs:
            self.assertRegex(run, r'^make test-(template|runner-fedora FEDORA_TESTS="[a-z ]+")$')

    def test_a_failed_part_cannot_count_as_passed(self):
        self.check_failures_count(WORKFLOW)
        step, make = "        run: ${{ matrix.run }}\n", "            run: make test-template\n"
        job = "    runs-on: ubuntu-26.04\n"
        for old, new in ((step, step + "        continue-on-error: true\n"),
                         (job, job + "    continue-on-error: true\n"),
                         (step, step.replace("\n", " || true\n")),
                         (step, "        if: false\n" + step),
                         (make, make.replace("\n", " || true\n"))):
            with self.subTest(new):
                self.assertIn(old, WORKFLOW)
                with self.assertRaises(AssertionError):
                    self.check_failures_count(WORKFLOW.replace(old, new, 1))

    def test_a_failed_part_ends_the_run(self):
        with tempfile.TemporaryDirectory() as folder:
            top = pathlib.Path(folder)
            (top / "Makefile").write_bytes((TOP / "Makefile").read_bytes())
            for name, text in (
                    ("tests/runner/run.sh", 'echo "$1" >> ran; [ "$1" != network ]'),
                    *((name, "") for name in ("template/fetch.sh", "tests/qubesdb/build.sh",
                                              "tests/qrexec/build.sh"))):
                (top / name).parent.mkdir(parents=True, exist_ok=True)
                (top / name).write_text(f"#!/bin/bash\n{text}\n", encoding="utf-8")
                (top / name).chmod(0o755)
            old = [option for name in ("template_init", "libvchan.so", "libxengnttab.so")
                   for option in ("-o", f"build/{name}")]
            done = subprocess.run(["make", *old, "test-runner-fedora"], cwd=top, check=False,
                                  capture_output=True, env={"PATH": os.environ["PATH"]})
            self.assertNotEqual(done.returncode, 0)
            self.assertEqual((top / "ran").read_text(encoding="utf-8"), "terminal\nnetwork\n")


if __name__ == "__main__":
    unittest.main()
