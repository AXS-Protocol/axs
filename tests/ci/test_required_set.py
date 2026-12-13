"""The required-set check passes the real workflow and fails each planted change to it."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml
from tests.ci.support import REPO, tool

WORKFLOW = REPO / ".github" / "workflows" / "ci.yml"
REQUIRED = REPO / ".github" / "required-checks.json"


class RequiredSet(unittest.TestCase):
    def setUp(self) -> None:
        self.scratch = tempfile.TemporaryDirectory()
        root = Path(self.scratch.name)
        self.checker = root / "tools" / "ci" / "required_set.py"
        self.checker.parent.mkdir(parents=True)
        shutil.copy(REPO / "tools" / "ci" / "required_set.py", self.checker)
        self.workflow = root / ".github" / "workflows" / "ci.yml"
        self.workflow.parent.mkdir(parents=True)
        self.macos = self.workflow.with_name("macos.yml")
        shutil.copy(WORKFLOW.with_name("macos.yml"), self.macos)
        self.required = root / ".github" / "required-checks.json"
        shutil.copy(WORKFLOW, self.workflow)
        shutil.copy(REQUIRED, self.required)

    def tearDown(self) -> None:
        self.scratch.cleanup()

    def replace(self, old: str, new: str) -> None:
        text = self.workflow.read_text("utf-8")
        self.assertEqual(text.count(old), 1, f"the plant's anchor {old!r} is not unique")
        self.workflow.write_text(text.replace(old, new), encoding="utf-8")

    def check(self, *args: str) -> tuple[int, str]:
        done = subprocess.run(
            [sys.executable, "-I", "-B", str(self.checker), *args],
            capture_output=True,
            text=True,
            check=False,
            timeout=120,
        )
        return done.returncode, done.stdout + done.stderr

    def test_refuses_every_argument_even_when_the_files_are_valid(self) -> None:
        for args in [(str(WORKFLOW),), (str(WORKFLOW), str(REQUIRED)), ("--help",)]:
            with self.subTest(args=args):
                status, out = self.check(*args)
                self.assertEqual(status, 2, out)
                self.assertIn("takes no arguments", out)

    def test_baseline_the_repository_files_agree(self) -> None:
        done = tool("required_set")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def test_baseline_the_copies_agree(self) -> None:
        status, out = self.check()
        self.assertEqual(status, 0, out)

    def axes(self, linux_include: str) -> None:
        self.replace(
            "        include:\n"
            '          - { system: linux, runner: ubuntu-24.04, python: "3.11" }\n'
            '          - { system: linux, runner: ubuntu-24.04, python: "3.12" }\n'
            '          - { system: linux, runner: ubuntu-24.04, python: "3.13" }\n'
            '          - { system: linux, runner: ubuntu-24.04, python: "3.14" }\n',
            "        system: [linux]\n"
            '        python: ["3.11", "3.12", "3.13", "3.14"]\n'
            "        include:\n"
            f"          - {linux_include}\n",
        )

    def test_baseline_include_entries_merge_into_matching_axis_cells(self) -> None:
        self.axes("{ system: linux, runner: ubuntu-24.04 }")
        status, out = self.check()
        self.assertEqual(status, 0, out)

    def test_plant_include_entry_matching_no_axis_cell_adds_a_cell(self) -> None:
        self.axes('{ system: linux, runner: ubuntu-24.04, python: "3.10" }')
        status, out = self.check()
        self.assertEqual(status, 1, out)
        self.assertIn("'tests (linux, 3.10)', which is not in the required list", out)

    def test_plant_workflow_that_is_not_a_mapping_is_unreadable_input(self) -> None:
        self.workflow.write_text("- a\n- b\n", encoding="utf-8")
        status, out = self.check()
        self.assertEqual(status, 2, out)
        self.assertIn("must each be a mapping", out)

    def test_plant_renamed_job_fails(self) -> None:
        self.replace("    name: package\n", "    name: packaging\n")
        status, out = self.check()
        self.assertEqual(status, 1, out)
        self.assertIn("'packaging', which is not in the required list", out)
        self.assertIn("required check 'package' is reported by no job", out)

    def test_plant_changed_matrix_value_fails(self) -> None:
        self.replace('runner: ubuntu-24.04, python: "3.11"', 'runner: ubuntu-24.04, python: "3.10"')
        status, out = self.check()
        self.assertEqual(status, 1, out)
        self.assertIn("required check 'tests (linux, 3.11)' is reported by no job", out)

    def test_macos_is_separate_from_the_six_required_checks(self) -> None:
        listed = json.loads(self.required.read_text("utf-8"))
        self.assertEqual(listed["main_push"], ["tests (macos, 3.11)", "tests (macos, 3.14)"])
        self.assertEqual(len(listed["required"]), 6)
        self.assertNotIn("macos", self.workflow.read_text("utf-8"))

    def test_macos_keeps_the_same_test_steps_and_action_pins(self) -> None:
        linux = yaml.safe_load(self.workflow.read_text("utf-8"))["jobs"]["tests"]
        macos = yaml.safe_load(self.macos.read_text("utf-8"))["jobs"]["macos"]
        for key in ("env", "steps"):
            self.assertEqual(macos[key], linux[key])

    def test_plant_macos_trigger_or_job_drift_fails(self) -> None:
        original = self.macos.read_text("utf-8")
        for old, new in (
            ("  workflow_dispatch:", "  pull_request:"),
            ("  workflow_dispatch:", "  workflow_dispatch:\n  pull_request:"),
            ("[main]", "[main, release]"),
            ("    runs-on:", "    if: false\n    runs-on:"),
            ('"3.11", "3.14"', '"3.14"'),
            ("macos-15", "ubuntu-24.04"),
            ("contents: read", "contents: write"),
            ("tests (macos,", "tests (linux,"),
        ):
            with self.subTest(new=new):
                self.macos.write_text(original.replace(old, new), encoding="utf-8")
                status, out = self.check()
                self.assertEqual(status, 1, out)
                self.assertIn("macos.yml", out)

    def test_plant_missing_macos_workflow_fails(self) -> None:
        self.macos.unlink()
        status, out = self.check()
        self.assertEqual(status, 1, out)
        self.assertIn("macos.yml", out)

    def test_plant_package_waiting_on_macos_fails(self) -> None:
        self.replace("name: package\n    needs: hygiene", "name: package\n    needs: macos")
        status, out = self.check()
        self.assertEqual(status, 1, out)
        self.assertIn("job 'package' needs 'macos', which is not a job", out)

    def test_plant_job_level_if_fails(self) -> None:
        self.replace("    name: package\n", "    name: package\n    if: false\n")
        status, out = self.check()
        self.assertEqual(status, 1, out)
        self.assertIn("job-level if:", out)

    def test_plant_required_job_needs_a_missing_job_fails(self) -> None:
        self.replace(
            "    name: package\n    needs: hygiene\n",
            "    name: package\n    needs: [hygiene, gate]\n",
        )
        status, out = self.check()
        self.assertEqual(status, 1, out)
        self.assertIn("job 'package' needs 'gate', which is not a job", out)

    def test_plant_path_filter_fails(self) -> None:
        self.replace("  pull_request:\n", "  pull_request:\n    paths: [src/**]\n")
        status, out = self.check()
        self.assertEqual(status, 1, out)
        self.assertIn("on.pull_request has a 'paths' key, outside the accepted shape", out)

    def test_plant_trigger_keys_outside_the_accepted_shape_fail(self) -> None:
        push = "    branches: [main]\n"
        for old, new, expected in (
            ("  pull_request:\n", "  pull_request:\n    branches: [release]\n", "'branches'"),
            ("  pull_request:\n", "  pull_request:\n    types: [labeled]\n", "'types'"),
            (
                "  pull_request:\n",
                "  pull_request:\n    branches-ignore: [main]\n",
                "'branches-ignore'",
            ),
            (
                push,
                push + "    branches-ignore: [release]\n",
                "on.push has a 'branches-ignore' key",
            ),
            (push, push + "    paths: [src/**]\n", "on.push has a 'paths' key"),
            (push, push + "    paths-ignore: [docs/**]\n", "on.push has a 'paths-ignore' key"),
            (push, push + "    tags: [v1]\n", "on.push has a 'tags' key"),
            (
                "  pull_request:\n",
                "  pull_request:\n    paths-ignore: [docs/**]\n",
                "on.pull_request has a 'paths-ignore' key",
            ),
            (
                "  pull_request:\n",
                "  pull_request:\n    tags: [v1]\n",
                "on.pull_request has a 'tags' key",
            ),
            (
                "  pull_request:\n",
                "  pull_request:\n    invented-key: x\n",
                "on.pull_request has a 'invented-key' key",
            ),
            (push, push + "    invented-key: x\n", "on.push has a 'invented-key' key"),
        ):
            with self.subTest(new=new):
                shutil.copy(WORKFLOW, self.workflow)
                self.replace(old, new)
                status, out = self.check()
                self.assertEqual(status, 1, out)
                self.assertIn(expected, out)

    def test_plant_push_branches_other_than_plain_names_fail(self) -> None:
        for branches, expected in (
            ("[main, '!main']", "on.push.branches has '!main', which is not a plain branch name"),
            ("['*']", "on.push.branches has '*', which is not a plain branch name"),
            ("['m*']", "on.push.branches has 'm*', which is not a plain branch name"),
            ("[main, 'release/**']", "on.push.branches has 'release/**'"),
            ("[release]", "the workflow does not run on push to main"),
        ):
            with self.subTest(branches=branches):
                shutil.copy(WORKFLOW, self.workflow)
                self.replace("    branches: [main]\n", f"    branches: {branches}\n")
                status, out = self.check()
                self.assertEqual(status, 1, out)
                self.assertIn(expected, out)

    def test_baseline_plain_branch_names_with_main_pass(self) -> None:
        for branches in ("[main]", "[main, release/1.0]"):
            with self.subTest(branches=branches):
                shutil.copy(WORKFLOW, self.workflow)
                self.replace("    branches: [main]\n", f"    branches: {branches}\n")
                status, out = self.check()
                self.assertEqual(status, 0, out)

    def other(self, job_name: str) -> None:
        (self.workflow.parent / "other.yml").write_text(
            "name: other\non: [pull_request]\npermissions: {}\njobs:\n"
            f"  extra:\n    name: {job_name}\n    runs-on: ubuntu-24.04\n"
            "    steps:\n      - run: true\n",
            encoding="utf-8",
        )

    def test_plant_an_unreadable_workflow_is_unreadable_input(self) -> None:
        for name, text in (
            ("other.yml", "jobs: [unclosed\n"),
            ("other.yml", "- a\n- b\n"),
            ("other.yml", "name: other\njobs:\n  - extra\n"),
            ("ci.yml", "name: ci\non: [pull_request]\njobs:\n  - hygiene\n"),
        ):
            with self.subTest(name=name, text=text):
                shutil.copy(WORKFLOW, self.workflow)
                (self.workflow.parent / "other.yml").unlink(missing_ok=True)
                (self.workflow.parent / name).write_text(text, encoding="utf-8")
                status, out = self.check()
                self.assertEqual(status, 2, out)
                self.assertIn("cannot read", out)

    def test_plant_a_misshapen_value_in_another_workflow_is_unreadable_input(self) -> None:
        for jobs, expected in (
            ("jobs: []", "other.yml: jobs is not a mapping"),
            ("jobs: false", "other.yml: jobs is not a mapping"),
            ("jobs:", "other.yml: jobs is not a mapping"),
            ("jobs: {extra: null}", "job 'extra' is not a mapping"),
            ("jobs: {1: {name: x}}", "job '1' has an id that is not a string"),
            ("jobs: {extra: {name: [x]}}", "job 'extra': its name is not a string"),
            ("jobs: {extra: {strategy: [x]}}", "job 'extra': its strategy is not a mapping"),
            ("jobs: {extra: {needs: 5}}", "job 'extra': its needs is not a list of strings"),
            ("jobs: {extra: {needs: [[a]]}}", "job 'extra': its needs is not a list of strings"),
        ):
            with self.subTest(jobs=jobs):
                (self.workflow.parent / "other.yml").write_text(
                    f"name: other\non: [pull_request]\n{jobs}\n", encoding="utf-8"
                )
                status, out = self.check()
                self.assertEqual(status, 2, out)
                self.assertIn("cannot read", out)
                self.assertIn(expected, out)

    def test_plant_a_misshapen_value_in_the_workflow_is_unreadable_input(self) -> None:
        for old, new, expected in (
            ("  push:\n    branches: [main]\n", "  push: [main]\n", "on.push is not a mapping"),
            ("  pull_request:\n", "  pull_request: yes\n", "on.pull_request is not a mapping"),
            ("    branches: [main]\n", "    branches: main\n", "on.push.branches is not a list"),
            ("    name: hygiene\n", "    name: [hygiene]\n", "its name is not a string"),
            (
                "    name: package\n    needs: hygiene\n",
                "    name: package\n    needs: {hygiene: 1}\n",
                "its needs is not a list",
            ),
        ):
            with self.subTest(new=new):
                shutil.copy(WORKFLOW, self.workflow)
                self.replace(old, new)
                status, out = self.check()
                self.assertEqual(status, 2, out)
                self.assertIn("cannot read", out)
                self.assertIn(expected, out)

    def test_plant_a_matrix_or_include_of_another_shape_fails(self) -> None:
        for old, new, expected in (
            ("        include:\n", "        include: false\n        unused:\n", "a matrix include"),
            ("        include:\n", "        include:\n        unused:\n", "a matrix include"),
            ("      matrix:\n", "      matrix:\n      unused:\n", "a matrix computed at run time"),
            (
                "    name: package\n    needs: hygiene\n",
                '    name: package\n    needs: ""\n',
                "job 'package' needs '', which is not a job",
            ),
        ):
            with self.subTest(new=new):
                shutil.copy(WORKFLOW, self.workflow)
                self.replace(old, new)
                status, out = self.check()
                self.assertEqual(status, 1, out)
                self.assertIn(expected, out)

    def test_plant_a_misshapen_required_list_is_unreadable_input(self) -> None:
        listed = json.loads(REQUIRED.read_text("utf-8"))
        for key, value in (("required", "hygiene"), ("main_push", 1), ("reserved", [["judge"]])):
            with self.subTest(key=key):
                self.required.write_text(json.dumps({**listed, key: value}), encoding="utf-8")
                status, out = self.check()
                self.assertEqual(status, 2, out)
                self.assertIn(f"cannot read the required list's '{key}'", out)

    def test_baseline_another_workflow_with_its_own_names_passes(self) -> None:
        self.other("scratch")
        status, out = self.check()
        self.assertEqual(status, 0, out)

    def test_plant_another_workflow_reporting_a_required_or_reserved_name_fails(self) -> None:
        for name in ("hygiene", "tests (linux, 3.11)", "tests (macos, 3.11)", "judge"):
            with self.subTest(name=name):
                self.other(name)
                status, out = self.check()
                self.assertEqual(status, 1, out)
                self.assertIn(f"other.yml: job 'extra' reports '{name}'", out)

    def matrix_other(self, job_id: str) -> None:
        (self.workflow.parent / "other.yml").write_text(
            "name: other\non: [pull_request]\npermissions: {}\njobs:\n"
            f"  {job_id}:\n    runs-on: ubuntu-24.04\n"
            "    strategy:\n      matrix:\n        system: [linux]\n        python: ['3.11']\n"
            "    steps:\n      - run: 'true'\n",
            encoding="utf-8",
        )

    def test_baseline_another_workflow_with_an_unnamed_matrix_of_its_own_passes(self) -> None:
        self.matrix_other("scratch")
        status, out = self.check()
        self.assertEqual(status, 0, out)

    def test_plant_another_workflow_whose_matrix_names_a_required_check_fails(self) -> None:
        self.matrix_other("tests")
        status, out = self.check()
        self.assertEqual(status, 1, out)
        self.assertIn(
            "other.yml: job 'tests' reports 'tests (…)', which may be 'tests (linux, 3.11)'", out
        )

    def test_plant_matrix_job_whose_name_does_not_use_the_matrix_fails(self) -> None:
        self.replace("name: tests (${{ matrix.system }}, ${{ matrix.python }})", "name: tests")
        status, out = self.check()
        self.assertEqual(status, 1, out)
        self.assertIn("job 'tests': its matrix is not in its name", out)

    def test_plant_reserved_job_not_yet_required_fails(self) -> None:
        text = self.workflow.read_text("utf-8")
        job = (
            "\n  lint:\n    name: lint\n    runs-on: ubuntu-24.04\n"
            "    steps:\n      - run: 'true'\n"
        )
        self.workflow.write_text(text + job, encoding="utf-8")
        status, out = self.check()
        self.assertEqual(status, 1, out)
        self.assertIn("reserved but not yet required", out)

    def test_plant_required_name_no_job_reports_fails(self) -> None:
        listed = json.loads(self.required.read_text("utf-8"))
        listed["required"].append("tests (windows, 3.14)")
        self.required.write_text(json.dumps(listed), encoding="utf-8")
        status, out = self.check()
        self.assertEqual(status, 1, out)
        self.assertIn("'tests (windows, 3.14)' is reported by no job", out)


if __name__ == "__main__":
    unittest.main()
