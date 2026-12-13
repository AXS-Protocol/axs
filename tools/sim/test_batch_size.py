from __future__ import annotations

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from tools.sim.replay import read_rows, replay_plan, schedule_from_rows
from tools.sim.schedule import generate
from tools.sim.test_cut_group import capture


def sized(width=2, *, planned=2, footer=True):
    rows = capture(width, footer=footer)
    for row in rows:
        if row.get("batch") is not None:
            row["batch_size"] = 2 if row["batch"] == 4 else planned
    return rows


class GroupWidths(unittest.TestCase):
    def refused(self, rows):
        for exact in (True, False):
            with self.subTest(exact=exact), self.assertRaisesRegex(ValueError, "batch_size"):
                replay_plan(rows, exact=exact)

    def test_mixed_presence(self):
        rows = sized()
        del rows[-2]["batch_size"]
        self.refused(rows)

    def test_boolean_is_not_a_count(self):
        self.refused(sized(planned=True))

    def test_counts_one_and_seventeen_are_out_of_bounds(self):
        for count in (1, 17, 2.0, None):
            with self.subTest(count=count):
                self.refused(sized(planned=count))

    def test_disagreeing_members(self):
        rows = sized()
        rows[-2]["batch_size"] = 3
        self.refused(rows)

    def test_duplicate_width_in_one_row(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "fixture.jsonl"
            path.write_text('{"batch_size":16,"batch_size":10}\n', encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "duplicate"):
                read_rows(path)

    def test_serial_step_has_no_width(self):
        rows = sized()
        rows[1]["batch_size"] = 2
        self.refused(rows)

    def test_short_group_before_the_end_is_malformed(self):
        rows = sized()
        rows[2]["batch_size"] = rows[3]["batch_size"] = 3
        self.refused(rows)

    def test_more_rows_than_declared_is_malformed(self):
        self.refused(sized(3))

    def test_short_final_group_in_a_completed_capture_is_malformed(self):
        rows = sized(planned=3)
        rows[-1].update(censored=False, result="pass")
        self.refused(rows)

    def check_cut(self, footer):
        for width in (1, 10, 15):
            rows = sized(width, planned=16, footer=footer)
            with self.subTest(width=width), self.assertRaisesRegex(ValueError, "batch 6"):
                schedule_from_rows(rows)
            schedule, notice = replay_plan(rows, exact=False)
            self.assertEqual([op.batch for op in schedule[2]], [None, 4, 4])
            self.assertEqual(notice["retained_members"], width)
            self.assertEqual(notice["omitted_batch"], 6)

    def test_cut_final_group_with_censored_footer(self):
        self.check_cut(True)

    def test_cut_final_group_without_footer(self):
        self.check_cut(False)

    def test_whole_final_group_only_establishes_a_prefix(self):
        for footer in (True, False):
            rows = sized(16, planned=16, footer=footer)
            with self.assertRaisesRegex(ValueError, "incomplete"):
                schedule_from_rows(rows)
            schedule, notice = replay_plan(rows, exact=False)
            self.assertEqual(len(schedule[2]), 19)
            self.assertEqual(notice["replayed_commands"], 19)
            self.assertNotIn("omitted_batch", notice)

    def test_ignoring_width_cannot_promote_a_censored_capture(self):
        rows = sized()
        for row in rows:
            row.pop("batch_size", None)
        with self.assertRaisesRegex(ValueError, "incomplete"):
            schedule_from_rows(rows)
        self.assertEqual(replay_plan(rows, exact=False)[1]["omitted_batch"], 6)


def generated(seed=1):
    rows = [
        {
            "type": "header",
            "format": "axs-history-1",
            "seed": seed,
            "participants": ["peer-0", "peer-1", "peer-2"],
            "generator": "tools.sim.schedule.generate",
            "limits": {"max_commands": 60},
        }
    ]
    for index, op in enumerate(generate(seed, 3, 60)):
        row = {"type": "step", "index": index, **op.document()}
        if op.fault:
            row["fault"] = {"kind": op.fault, "env": f"AXS_FAULT={op.fault}"}
        if op.batch is not None:
            row["batch_size"] = 2
        rows.append(row)
    rows.append({"type": "footer", "result": "pass", "censored": False})
    return rows


class GeneratedWidths(unittest.TestCase):
    def test_wrong_group_identity(self):
        rows = generated()
        for row in rows:
            if row.get("batch") is not None:
                row["batch"] = 7
        with self.assertRaisesRegex(ValueError, "generated operation"):
            schedule_from_rows(rows)

    def test_generator_proves_width_when_members_are_absent(self):
        rows = generated()
        last = max(i for i, row in enumerate(rows) if row.get("batch") is not None)
        for row in rows:
            row.pop("batch_size", None)
        self.assertEqual(replay_plan(rows[: last + 1], exact=False)[1]["replayed_commands"], last)
        self.assertEqual(replay_plan(rows[:last], exact=False)[1]["replayed_commands"], last - 2)

    def test_changed_command_under_a_known_generator(self):
        rows = generated()
        rows[-2]["command"] = ["version"]
        with self.assertRaisesRegex(ValueError, "generated.*59"):
            schedule_from_rows(rows)

    def test_changed_generator_value(self):
        rows = generated()
        rows[0]["generator"] = "other"
        with self.assertRaisesRegex(ValueError, "generator"):
            schedule_from_rows(rows)

    def test_missing_step_under_a_passing_footer(self):
        rows = generated()
        del rows[-2]
        with self.assertRaisesRegex(ValueError, "generated"):
            schedule_from_rows(rows)

    def test_invalid_generation_budget(self):
        for count in (True, 0, 10**12, 60.0):
            rows = generated()
            rows[0]["limits"]["max_commands"] = count
            with self.subTest(count=count), self.assertRaisesRegex(ValueError, "generated"):
                schedule_from_rows(rows)

    def test_unanimous_wrong_width_in_a_censored_group(self):
        for seed in (1, 7, 42):
            rows = generated(seed)
            self.assertEqual(schedule_from_rows(rows)[2], generate(seed, 3, 60))
            last = max(i for i, row in enumerate(rows) if row.get("batch") is not None)
            rows = rows[: last + 1]
            rows[-2]["batch_size"] = rows[-1]["batch_size"] = 3
            with (
                self.subTest(seed=seed),
                self.assertRaisesRegex(ValueError, "generated.*batch_size"),
            ):
                replay_plan(rows, exact=False)

    def test_matching_unmarked_prefix_remains_custom(self):
        rows = generated()
        del rows[0]["generator"]
        last = max(i for i, row in enumerate(rows) if row.get("batch") is not None)
        rows = rows[: last + 1]
        rows[-2]["batch_size"] = rows[-1]["batch_size"] = 3
        schedule, notice = replay_plan(rows, exact=False)
        self.assertEqual(schedule[2], generate(1, 3, 60)[: last - 2])
        self.assertEqual(notice["omitted_batch"], 1)
