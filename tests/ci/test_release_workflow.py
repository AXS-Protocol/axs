"""Only an explicit dispatch on a matching version tag can reach the index."""

from __future__ import annotations

import copy
import unittest

import yaml
from tests.ci.support import REPO

WORKFLOW = REPO / ".github/workflows/release.yml"


class ReleaseWorkflow(unittest.TestCase):
    def check(self, flow):
        self.assertEqual(flow["on"], {"workflow_dispatch": ""})
        self.assertEqual(flow["permissions"], {})
        self.assertEqual(set(flow["jobs"]), {"build", "pypi"})
        build = flow["jobs"]["build"]
        self.assertEqual(build["permissions"], {"contents": "read"})
        self.assertEqual(
            build["if"], "github.repository == 'AXS-Protocol/axs' && github.ref_type == 'tag'"
        )
        steps = build["steps"]
        self.assertEqual(
            [s["uses"].split("@")[0] for s in steps if "uses" in s],
            ["actions/checkout", "actions/setup-python", "actions/upload-artifact"],
        )
        self.assertEqual(steps[0]["with"], {"persist-credentials": "false"})
        self.assertIn(
            'os.environ["GITHUB_REF"] != "refs/tags/v" + project["version"]', steps[2]["run"]
        )
        self.assertIn("raise SystemExit", steps[2]["run"])
        self.assertEqual(set(steps[2]), {"name", "run"})
        self.assertNotIn("continue-on-error", build)
        self.assertEqual(steps[-1]["with"]["name"], "dist")
        publish = flow["jobs"]["pypi"]
        self.assertEqual(publish["needs"], "build")
        self.assertEqual(publish["if"], "github.event_name == 'workflow_dispatch'")
        self.assertEqual(publish["environment"]["name"], "pypi")
        self.assertEqual(publish["permissions"], {"id-token": "write"})
        download, upload = publish["steps"]
        self.assertEqual(set(download), {"uses", "with"})
        self.assertRegex(download["uses"], r"^actions/download-artifact@[a-f0-9]{40}$")
        self.assertEqual(download["with"], {"name": "dist", "path": "dist/"})
        self.assertEqual(set(upload), {"uses"})
        self.assertRegex(upload["uses"], r"^pypa/gh-action-pypi-publish@[a-f0-9]{40}$")

    def test_manual_publication_only(self):
        flow = yaml.load(WORKFLOW.read_text("utf-8"), Loader=yaml.BaseLoader)
        self.check(flow)
        for path, value in (
            (("on", "release"), {"types": ["published"]}),
            (("jobs", "build", "permissions", "contents"), "write"),
            (("jobs", "build", "steps", 2, "continue-on-error"), "true"),
            (("jobs", "build", "steps", 2, "if"), "false"),
            (("jobs", "pypi", "environment", "name"), "other"),
            (("jobs", "pypi", "steps", 0, "uses"), "actions/checkout@" + "a" * 40),
            (("jobs", "pypi", "steps", 1, "with"), {"repository-url": "other"}),
        ):
            with self.subTest(path=path):
                changed = copy.deepcopy(flow)
                parent = changed
                for key in path[:-1]:
                    parent = parent[key]
                parent[path[-1]] = value
                with self.assertRaises(AssertionError):
                    self.check(changed)
