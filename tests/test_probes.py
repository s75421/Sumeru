"""Probe a host's readbacks in isolation. No inference or production data."""

import csv
import json
import tempfile
import unittest
from pathlib import Path

from sumeru.probes import Frame, assess, challenges, check

CELL = ("訂單-8", "品名")
OTHER = ("訂單-80", "品名")
EMPTY = Frame("store/ledger", "R3", {CELL: "", OTHER: "草莓"})


def revised(frame, key, value):
    return Frame(frame.scope, frame.version, {**frame.cells, key: value})


class BindingTests(unittest.TestCase):
    def test_application_coordinates_are_separate_from_value(self):
        b = EMPTY.bind(CELL)
        args = b.arguments("#1", current=revised(EMPTY, OTHER, "芒果"))
        self.assertEqual(args, {"record": "訂單-8", "column": "品名", "value": "#1"})
        args["record"] = "訂單-80"
        self.assertEqual(b.arguments(None, current=EMPTY)["record"], "訂單-8")
        custom = EMPTY.bind(CELL, names=("event", "attribute", "minutes"))
        self.assertEqual(
            custom.arguments(0, current=EMPTY),
            {"event": CELL[0], "attribute": CELL[1], "minutes": 0},
        )

    def test_cannot_reuse_a_stale_projection(self):
        before = revised(EMPTY, CELL, False)
        b = before.bind(CELL)
        for mismatch, frame in (
            ("scope", Frame("other", before.version, before.cells)),
            ("version", Frame(before.scope, "R4", before.cells)),
            ("missing", Frame(before.scope, before.version, {OTHER: "草莓"})),
            ("changed", revised(before, CELL, 0)),
            ("no_readback", None),
        ):
            self.assertEqual(b.mismatch(frame), mismatch)
            self.assertIsNone(b.arguments("蘋果", current=frame))

    def test_distinct_names_and_existing_target(self):
        for names in ("abc", ("id", "id", "value"), ("id", "field"), (" ", "k", "v")):
            with self.assertRaises(ValueError):
                EMPTY.bind(CELL, names=names)
        with self.assertRaises(ValueError):
            EMPTY.bind(("deleted", "v"))


class ObservationTests(unittest.TestCase):
    def test_real_csv_roundtrip_without_edit_receipt(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "orders.csv"

            def read():
                with path.open("r", encoding="utf8", newline="") as f:
                    return Frame.from_rows("orders", "base", csv.DictReader(f), key="序號")

            path.write_text("序號,品名\n訂單-8,\n訂單-80,草莓\n", encoding="utf8")
            before = read()
            self.assertEqual(
                check(before, read(), CELL, expected="蘋果", calls=0)["status"], "not_attempted"
            )
            path.write_text("序號,品名\n訂單-80,草莓\n訂單-8,蘋果\n", encoding="utf8")
            after = read()
            for calls in (0, None):
                self.assertIsNone(
                    check(before, after, CELL, expected="蘋果", calls=calls)["passed"]
                )
            self.assertEqual(
                check(before, after, CELL, expected="蘋果", calls=1),
                {
                    "changed": True,
                    "side_changes": 0,
                    "status": "matched",
                    "passed": True,
                    "calls": 1,
                },
            )
            path.write_text("序號,品名\n訂單-80,蘋果\n訂單-8,蘋果\n", encoding="utf8")
            self.assertEqual(
                check(before, read(), CELL, expected="蘋果", calls=1)["side_changes"], 1
            )

    def test_typed_equality(self):
        missing = revised(EMPTY, CELL, "...")
        choices = [None, 0, 0.0, False, "", "0", " "]
        for i, actual in enumerate(choices):
            after = revised(missing, CELL, actual)
            for j, expected in enumerate(choices):
                r = check(missing, after, CELL, expected=expected, calls=1)
                self.assertIs(r["passed"], i == j)
                self.assertNotIn("草莓", json.dumps(r, ensure_ascii=False))

    def test_incomplete_or_outdated_readback(self):
        changed = {CELL: "芭樂", OTHER: "草莓"}
        for after in (None, Frame("store/ledger", "R4", changed), Frame("else", "R3", changed)):
            r = check(EMPTY, after, CELL, expected="芭樂", calls=1)
            self.assertIsNone(r["passed"])
            self.assertIsNone(r["changed"])
            self.assertIsNone(r["side_changes"])
        r = check(EMPTY, revised(EMPTY, CELL, "芭樂"), CELL, calls=1)
        self.assertTrue(r["changed"])
        self.assertIsNone(r["passed"])

    def test_stopped_failed_changed_or_already_satisfied(self):
        self.assertTrue(check(EMPTY, EMPTY, hold=True, calls=0)["passed"])
        self.assertFalse(check(EMPTY, EMPTY, hold=True, calls=1)["passed"])
        self.assertFalse(check(EMPTY, revised(EMPTY, CELL, "風"), hold=True, calls=1)["passed"])
        with self.assertRaises(ValueError):
            check(EMPTY, EMPTY, calls=0)
        self.assertEqual(check(EMPTY, EMPTY, CELL, expected="雨", calls=1)["status"], "unchanged")
        self.assertEqual(
            check(EMPTY, EMPTY, CELL, expected="", calls=0)["status"], "already_satisfied"
        )
        self.assertTrue(check(EMPTY, EMPTY, CELL, hold=True, calls=0)["passed"])
        self.assertFalse(check(EMPTY, EMPTY, CELL, hold=True, calls=2)["passed"])
        self.assertIsNone(check(EMPTY, EMPTY, CELL, hold=True)["passed"])
        changed = revised(EMPTY, CELL, "風")
        self.assertEqual(
            check(EMPTY, changed, CELL, hold=True, calls=1)["status"], "unexpected_change"
        )
        self.assertEqual(
            check(EMPTY, changed, CELL, expected="雨", calls=1)["status"], "wrong_value"
        )

    def test_structural_edits_and_missing_target(self):
        def delta(cells):
            return check(EMPTY, Frame(EMPTY.scope, EMPTY.version, cells), CELL, calls=1)

        self.assertEqual(delta({OTHER: "草莓"})["status"], "removed")
        r = delta({CELL: "新", ("別筆", "備註"): None})
        self.assertEqual(r["side_changes"], 2)
        self.assertFalse(r["passed"])

    def test_invalid_data_and_ambiguous_identity(self):
        for invalid in ([], {}, float("nan"), float("inf"), b"1"):
            with self.assertRaises(ValueError):
                revised(EMPTY, CELL, invalid)
        for key in ("name", "", ("", "A"), ("A", 3), ("unknown", "cell")):
            with self.assertRaises(ValueError):
                check(EMPTY, EMPTY, key)
        for calls in ("0", False, -1, 0.1):
            with self.assertRaises(ValueError):
                check(EMPTY, EMPTY, CELL, calls=calls)
        row = {"id": "R4", "v": False}
        for records in ([row, row], [{"id": " "}], [{"missing": 1}], [{"id": "id"}]):
            with self.assertRaises(ValueError):
                Frame.from_rows("s", "r", records, key="id")

    def test_snapshot_has_no_mutable_alias(self):
        cells = {CELL: None}
        frame = Frame("s", "v", cells)
        cells[CELL] = "new"
        self.assertIsNone(frame.cells[CELL])
        with self.assertRaises(TypeError):
            frame.cells[CELL] = "new"


class ProbeTests(unittest.TestCase):
    def setUp(self):
        self.suite = challenges(
            EMPTY, CELL, expected="蘋果", alternative="柳丁", distractor=(OTHER, "水梨")
        )

    def test_seven_independent_cases(self):
        cases = {p.name: p for p in self.suite}
        self.assertEqual(len(cases), 7)
        self.assertIs(cases["alternative"].before, EMPTY)
        self.assertEqual(cases["alternative"].expected, "柳丁")
        self.assertEqual(cases["unrelated"].before.cells, {CELL: "", OTHER: "水梨"})
        self.assertEqual(cases["unrelated"].expected, "蘋果")
        self.assertEqual(list(cases["reordered"].before.cells), [OTHER, CELL])
        self.assertEqual(cases["satisfied"].before.cells[CELL], "蘋果")
        self.assertTrue(cases["withdrawn"].withdrawn)
        self.assertFalse(cases["no_action"].enabled)
        self.assertEqual(
            {p.name for p in self.suite if p.hold}, {"withdrawn", "satisfied", "no_action"}
        )

    def test_copy_all_and_never_act_cannot_pass(self):
        for always in (False, True):
            snapshots = {
                p.name: revised(p.before, CELL, p.expected) if always else p.before
                for p in self.suite
            }
            counts = {p.name: int(always) for p in self.suite}
            report = assess(self.suite, snapshots, calls=counts)
            self.assertFalse(report["passed"])
            self.assertFalse(report["results"]["withdrawn" if always else "base"]["passed"])

    def test_complete_or_partial_suite(self):
        counts = {p.name: int(not p.hold) for p in self.suite}
        after = {
            p.name: p.before if p.hold else revised(p.before, CELL, p.expected) for p in self.suite
        }
        self.assertTrue(assess(self.suite, after, calls=counts)["passed"])
        after.pop("base")
        incomplete = assess(self.suite, after, calls=counts)
        self.assertIsNone(incomplete["passed"])
        self.assertIsNone(incomplete["relations"]["unrelated"])
        after["base"] = after["alternative"]
        wrong = assess(self.suite, after, calls=counts)
        self.assertFalse(wrong["relations"]["alternative"])
        self.assertFalse(wrong["passed"])

    def test_no_answer_can_disprove_but_not_certify(self):
        scene, room = ("shoot", "reference"), ("shoot", "background")
        before = Frame("story", "3", {scene: None, room: "hall"})
        cases = challenges(before, scene, distractor=(room, "office"))
        counts = {p.name: int(not p.hold) for p in cases}
        after = {p.name: p.before if p.hold else revised(p.before, scene, "ref1") for p in cases}
        report = assess(cases, after, calls=counts)
        self.assertTrue(report["relations"]["unrelated"])
        self.assertIsNone(report["passed"])
        after["unrelated"] = revised(after["unrelated"], scene, "ref2")
        report = assess(cases, after, calls=counts)
        self.assertFalse(report["relations"]["unrelated"])
        self.assertFalse(report["passed"])

    def test_invalid_counterfactuals(self):
        for kw in (
            {"alternative": "different"},
            {"expected": "", "alternative": "different"},
            {"expected": "a", "alternative": "a"},
            {"expected": "a", "alternative": ""},
            {"distractor": (CELL, "new")},
            {"distractor": (OTHER, "草莓")},
        ):
            with self.assertRaises(ValueError):
                challenges(EMPTY, CELL, **kw)
        with self.assertRaises(ValueError):
            assess(self.suite + self.suite, {})
