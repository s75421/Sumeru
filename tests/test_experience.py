import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from sumeru.experience import Experience


class ExperienceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "review" / "experience.db"
        self.scope = dict(actor="user", workspace="archive", model="model/1", reviewer="tests/4")
        self.x = self.open()

    def open(self, **kwargs):
        x = Experience(self.path, **(self.scope | kwargs))
        self.addCleanup(x.close)
        return x

    def trial(self, name, old=False, new=True, **changes):
        options = dict(
            task=name,
            context="merge",
            intervention="restore-citation",
            before=dict(input=name, output="out-1", ok=old, ms=3.5, tokens=9),
            after=dict(input=name, output="out-2", ok=new, memory="record/7", ms=8, tokens=5),
            source="runs/" + name,
        )
        return self.x.pair(name, **(options | changes))

    def report(self, **options):
        return self.x.report(context="merge", intervention="restore-citation", **options)

    def control(self, name, kind, first, second):
        return self.x.check(
            name, context="merge", kind=kind, first=first, second=second, source="key/" + name
        )

    def controls(self):
        self.control("positive", "known", True, True)
        self.control("negative", "known", False, False)
        self.control("r1", "repeat", 11.0, 11)

    def test_receipt_reopened_filtered_and_conflicting_ids(self):
        seq = self.trial("x")
        self.x.close()
        self.x = self.open()
        self.assertEqual(self.trial("x"), seq)
        with self.assertRaises(ValueError):
            self.trial("x", source="changed")
        self.assertEqual(self.x.get("x")["after"]["memory"], "record/7")
        self.assertEqual(self.x.get("x")["source"], "runs/x")
        self.assertEqual(self.x.events(), [self.x.get("x")])
        self.assertEqual(self.x.events(after=seq), [])
        for key in self.scope:
            other = self.open(**{key: "new"})
            self.assertIsNone(other.get("x"))
            self.assertEqual(other.events(), [])
            self.assertEqual(
                other.report(context="merge", intervention="restore-citation")["pairs"], 0
            )
        self.trial("y", context="audit")
        self.trial("z", intervention="another")
        self.assertEqual(self.report()["pairs"], 1)
        self.assertEqual(self.x.events(after=seq, limit=1)[0]["name"], "y")

    def test_measured_costs_missing_outcomes_and_harm(self):
        self.assertEqual(self.report()["recommendation"], "untested")
        self.assertIsNone(self.report()["tokens_delta"])
        with self.x.batch() as x:
            self.assertIs(x, self.x)
            self.trial("a", False, True)
            self.trial("b", True, False)
            self.trial("c", True, True)
            self.trial("d", False, False)
            self.trial("e", before=dict(input="e", output="e1", ok=None))
        r = self.report()
        self.assertEqual(r["pairs"], 5)
        for k in ["helped", "hurt", "both_pass", "both_fail", "unknown"]:
            self.assertEqual(r[k], 1)
        self.assertEqual(r["ms_pairs"], 4)
        self.assertEqual(r["ms_delta"], 18)
        self.assertEqual(r["tokens_delta"], -16)
        self.assertEqual(r["examples"]["hurt"], ["b"])
        self.assertEqual(r["recommendation"], "review_harm")

    def test_replication_across_tasks_and_matched_inputs(self):
        self.trial("a")
        self.assertEqual(self.report()["recommendation"], "collect_controls")
        self.controls()
        self.trial("b", task="a")
        self.trial("c", task="a")
        self.assertEqual(self.report()["recommendation"], "replicate")
        self.trial("d", task="d")
        self.trial("e", task="e")
        self.assertEqual(self.report()["recommendation"], "candidate")
        self.trial(
            "d2",
            task="d",
            before=dict(input="d", output="1", ok=True),
            after=dict(input="d", output="2", ok=True),
        )
        r = self.report()
        self.assertEqual((r["inputs"], r["tasks"], r["unstable_inputs"]), (5, 3, 1))
        self.assertEqual(r["recommendation"], "replicate")

    def test_task_relabelling_and_retries_do_not_prove_generality(self):
        self.controls()
        for n in "abcd":
            self.trial(
                n,
                before=dict(input="fixed", output="1", ok=False),
                after=dict(input="fixed", output="2", ok=True),
            )
        self.assertEqual(self.report()["helped_inputs"], 1)
        self.assertEqual(self.report()["recommendation"], "replicate")

    def test_same_artifact_opposite_grade_is_inconsistent(self):
        self.trial("x", after=dict(input="x", output="out-1", ok=True))
        r = self.report()
        self.assertEqual((r["helped"], r["unknown"], r["inconsistent"]), (0, 1, 1))
        self.assertEqual(r["recommendation"], "check_reviewer")

    def test_controls_are_separate_from_outcomes(self):
        self.control("key", "known", "approved", "denied")
        self.control("order", "reverse", "blue", "red")
        self.control("order2", "reverse", "red", "red")
        self.control("score", "repeat", 22, 16.5)
        self.trial("a")
        r = self.report()
        self.assertEqual(r["pairs"], 1)
        self.assertEqual(r["recommendation"], "check_reviewer")
        review = r["reviewer"]
        self.assertEqual(review["disagreements"], 3)
        self.assertEqual(review["reverse"], {"agree": 1, "total": 2})
        self.assertEqual(review["repeat"], {"agree": 0, "total": 1})
        self.assertEqual(review["max_repeat_delta"], 5.5)
        self.assertEqual(review["known"]["agree"], 0)
        self.assertEqual(self.x.reliability(context="blank")["disagreements"], 0)

    def test_no_recommendation_when_an_old_failure_falls_out_of_view(self):
        self.controls()
        self.trial("bad", True, False)
        for name in "abcdef":
            self.trial(name)
        recent = self.report(limit=4)
        self.assertTrue(recent["truncated"])
        self.assertEqual(recent["pairs"], 4)
        self.assertEqual(recent["recommendation"], "replicate")
        self.assertEqual(self.report()["recommendation"], "review_harm")
        self.assertTrue(self.x.reliability(context="merge", limit=1)["truncated"])
        for limit in [0, 8193, True]:
            with self.assertRaises(ValueError):
                self.report(limit=limit)

    def test_no_partial_batch_visible_on_other_connection(self):
        other = self.open()
        with self.assertRaises(ValueError):
            with self.x.batch():
                self.trial("a")
                self.assertEqual(len(self.x.events()), 1)
                self.assertEqual(other.events(), [])
                self.trial("a", source="conflict")
        self.assertEqual(other.events(), [])
        with self.x.batch():
            self.trial("b")
        self.assertEqual(other.events()[0]["name"], "b")

    def test_invalid_records_do_not_affect_counts(self):
        for change in [
            dict(input="different"),
            dict(output=""),
            dict(ok=1),
            dict(ms=float("nan")),
            dict(ms=-3),
            dict(ms=float("inf")),
            dict(tokens=True),
            dict(tokens=0.5),
            dict(model="model/2"),
            dict(reviewer="tests/5"),
            dict(success=True),
        ]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.trial("a", after=dict(input="a", output="2", ok=True) | change)
        for label in [None, [], {}, "\0", float("inf"), float("nan")]:
            with self.assertRaises(ValueError):
                self.control("a", "reverse", label, label)
        with self.assertRaises(ValueError):
            self.control("a", "known", 1, True)
        self.assertEqual(self.x.events(), [])

    def test_rejects_another_database(self):
        self.path = self.path.with_name("something.db")
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("CREATE TABLE works(id INTEGER PRIMARY KEY)")
        with self.assertRaises(ValueError):
            self.open()
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("PRAGMA application_id").fetchone()[0], 0)
