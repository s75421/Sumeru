import random
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

from sumeru.lineage import Lineage


class LineageTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "audit.db"
        self.log = self.open()
        self.start = self.log.record(
            "order",
            version="1",
            stage="request",
            source="mail/1#L3",
            required={"date": "週五", "qty": 2},
        )

    def open(self, actor="sender", workspace="dispatch"):
        log = Lineage(self.path, actor=actor, workspace=workspace)
        self.addCleanup(log.close)
        return log

    def step(self, key, *ids, **kw):
        return self.log.record(key, version="1", stage="export", source=key, inputs=ids, **kw)

    def test_explicit_loss_recovery_and_reopen(self):
        a = self.step("a", self.start, receipts={"date": ("confirmed", "parsed:1")})
        b = self.step("b", a, receipts={"date": ("missing", "review:2")})
        c = self.step(
            "c", b, receipts={"date": ("confirmed", "check:3"), "qty": ("confirmed", "check:4")}
        )
        self.log.close()
        log = self.open()
        self.assertEqual(log.audit(a)["state"], "unverified")
        self.assertEqual(log.audit(b)["state"], "missing")
        current = log.audit(c)
        self.assertEqual(current["state"], "confirmed")
        self.assertEqual(
            current["pins"]["date"],
            dict(
                origin=self.start,
                source="mail/1#L3",
                value="週五",
                receipt="check:3",
                state="confirmed",
                first_missing=b,
                first_unverified=None,
            ),
        )
        self.assertEqual(current["pins"]["qty"]["first_unverified"], a)
        self.assertIsNone(current["pins"]["qty"]["first_missing"])
        self.assertEqual(current["inputs"], [b])
        self.assertEqual(log.impact(self.start), {"nodes": [a, b, c], "truncated": False})

    def test_restricted_facets_and_independent_requirements(self):
        n = self.start
        a = self.step("label", n, uses={n: ["date"]}, receipts={"date": ["confirmed", "scan/4"]})
        b = self.step("summary", a, n, uses={n: ["qty"]})
        c = self.step("detached", n, uses={n: []})
        d = self.step("unrelated")
        self.assertEqual(self.log.audit(a)["state"], "confirmed")
        self.assertEqual(self.log.audit(a, against=n)["untracked"], ["qty"])
        self.assertEqual(self.log.audit(a, against=n)["state"], "unverified")
        self.assertEqual(self.log.audit(a)["uses"], {n: ["date"]})
        self.assertEqual(self.log.audit(b)["inputs"], [a, n])
        self.assertEqual(set(self.log.audit(b)["pins"]), {"date", "qty"})
        self.assertEqual(self.log.audit(c)["state"], "empty")
        self.assertEqual(self.log.audit(d, against=n)["state"], "unverified")
        self.assertEqual(self.log.impact(n, pin="qty")["nodes"], [b])
        self.assertEqual(self.log.impact(n, pin="date")["nodes"], [a, b])
        self.assertEqual(self.log.impact(n)["nodes"], [a, b, c])
        with self.assertRaises(ValueError):
            self.log.impact(a, pin="qty")

    def test_redeclaration_cannot_replace_an_original(self):
        n = self.start
        a = self.step("copy", n, uses={n: []}, required={"qty": 2, "date": "週五"})
        self.assertEqual(self.log.audit(a, against=n)["untracked"], ["date", "qty"])
        with self.assertRaisesRegex(ValueError, "conflicting origins"):
            self.step("duplicate", n, a)
        with self.assertRaises(ValueError):
            self.step("duplicate", n, required={"date": "週六"})
        self.assertEqual(self.log.impact(a)["nodes"], [])

    def test_diamond_merge_and_budget(self):
        n = self.start
        a = self.step("a", n, receipts={"qty": ("missing", "review-A")})
        b = self.step("b", n, receipts={"qty": ("missing", "review-B")})
        c = self.step("c", b, a)
        self.assertEqual(self.log.audit(c)["pins"]["qty"]["first_missing"], a)
        self.assertEqual(self.log.impact(n, limit=2), dict(nodes=[a, b], truncated=True))
        self.assertEqual(self.log.impact(n, limit=3), dict(nodes=[a, b, c], truncated=False))
        for size in (0, -1, True, 4097):
            with self.assertRaises(ValueError):
                self.log.impact(n, limit=size)

    def test_digest_types_and_versioned_retries(self):
        opts = dict(stage="assemble", version="2", source="bundle/location", digest="7" * 64)
        fields = {"blank": None, "boolean": False, "number": 0, "space": " x\n"}
        original = self.log.record("map", required=fields, **opts)
        event = self.log.audit(original)
        self.assertEqual(event["digest"], "7" * 64)
        self.assertIs(event["pins"]["boolean"]["value"], False)
        self.assertIsNone(event["pins"]["blank"]["value"])
        self.assertEqual(event["pins"]["space"]["value"], " x\n")
        self.assertEqual(
            original, self.log.record("map", required=dict(reversed(fields.items())), **opts)
        )
        with self.assertRaises(ValueError):
            self.log.record("map", required={**fields, "number": False}, **opts)
        old = self.step("output", original)
        latest = self.log.record("map", required=fields, **{**opts, "version": "3"})
        self.assertEqual(self.log.impact(latest)["nodes"], [])
        self.assertEqual(self.log.impact(original)["nodes"], [old])

    def test_scope_boundaries(self):
        for log in (self.open(actor="other"), self.open(workspace="other")):
            for f in (log.audit, log.impact):
                with self.assertRaises(ValueError):
                    f(self.start)
            with self.assertRaises(ValueError):
                log.record("e", version="1", stage="join", source="doc", inputs=[self.start])
            n = log.record("order", version="1", stage="request", source="doc")
            with self.assertRaises(ValueError):
                log.audit(n, against=self.start)

    def test_batch_rollback_and_visibility(self):
        other = self.open()
        with self.assertRaises(RuntimeError):
            with self.log.batch():
                self.step("A", self.start)
                self.assertFalse(other.impact(self.start)["nodes"])
                with self.assertRaises(ValueError), self.log.batch():
                    pass
                raise RuntimeError("cancel")
        self.assertFalse(self.log.impact(self.start)["nodes"])
        with self.log.batch():
            a = self.step("A", self.start)
            with self.assertRaises(ValueError):
                self.step("bad", a, receipts={"date": ["missing", ""]})
            b = self.step("B", a)
        self.assertEqual(other.impact(self.start)["nodes"], [a, b])

    def test_no_foreign_database_writes(self):
        foreign = self.path.parent / "foreign.sqlite"
        with closing(sqlite3.connect(foreign)) as db:
            db.execute("CREATE TABLE x(v)")
        baseline = foreign.read_bytes()
        with self.assertRaises(ValueError):
            Lineage(foreign, actor="u", workspace="s")
        self.assertEqual(foreign.read_bytes(), baseline)

    def test_bounded_validation_and_non_circular_inputs(self):
        n = self.start
        for kw in (
            dict(required={"x": float("nan")}),
            dict(required={"bad": []}),
            dict(required={"x": "a" * 8193}),
            dict(required={"x" + str(i): "x" * 8192 for i in range(9)}),
            dict(required={str(i): i for i in range(65)}),
            dict(receipts={"x": ["confirmed", "check"]}),
            dict(receipts={"date": "ok"}),
            dict(receipts={"date": ["true", "X"]}),
            dict(uses={n: ["zero"]}),
            dict(uses={n: ["date", "date"]}),
            dict(uses={True: []}),
            dict(uses={n + 1: ["date"]}),
            dict(uses={n: []}, receipts={"date": ["confirmed", "X"]}),
            dict(digest="bad"),
        ):
            with self.subTest(keys=list(kw)), self.assertRaises(ValueError):
                self.step("bad", n, **kw)
        for ids in ((n, n), (True,), (n + 1,), (2**64,), (0,), ("1",)):
            with self.assertRaises(ValueError):
                self.step("bad", *ids)
        self.assertEqual(self.log.impact(n)["nodes"], [])

    def test_concurrent_idempotence(self):
        def worker(i):
            with Lineage(self.path, actor="sender", workspace="dispatch") as w:
                return w.record(
                    "joined", version="1", stage="save", source="result", inputs=[self.start]
                )

        with ThreadPoolExecutor(max_workers=4) as pool:
            jobs = list(pool.map(worker, range(12)))
        self.assertEqual(len(set(jobs)), 1)
        self.assertEqual(self.log.impact(self.start)["nodes"], [jobs[0]])

    def test_seeded_dependency_matrix(self):
        # A boolean reachability matrix gives an independent oracle for transitive
        # and per-field impact, including branches merged in different orders.
        rng = random.Random(45)
        labels = ("qty", "date")
        nodes = [self.start]
        fields = {self.start: list(labels)}
        ancestors = {name: {self.start: set()} for name in (*labels, None)}
        with self.log.batch():
            for i in range(80):
                parents = rng.sample(nodes, min(len(nodes), rng.randint(1, 4)))
                scopes = {p: [k for k in fields[p] if rng.random() < 0.75] for p in parents}
                n = self.step(str(i), *parents, uses=scopes)
                nodes.append(n)
                fields[n] = [k for k in labels if any(k in v for v in scopes.values())]
                self.assertEqual(set(self.log.audit(n)["pins"]), set(fields[n]))
                for k, matrix in ancestors.items():
                    selected = [p for p in parents if k is None or k in scopes[p]]
                    matrix[n] = set(selected).union(*(matrix[p] for p in selected))
        for n in nodes:
            for k in (*fields[n], None):
                expected = {m for m in nodes if n in ancestors[k][m]}
                affected = self.log.impact(n, pin=k)
                self.assertEqual(set(affected["nodes"]), expected)
                self.assertEqual(len(affected["nodes"]), len(expected))
                self.assertFalse(affected["truncated"])
