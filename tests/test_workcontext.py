import csv
import io
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from sumeru import cli
from sumeru.workcontext import WorkContext
from sumeru.workspace import Workspace


class WorkContextTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)
        self.db = self.dir / "work.sqlite3"
        self.key = dict(
            artifact_id="invoice/17", object_id="A-17", version="rev-1", field="destination"
        )
        self.w = self.open()

    def open(self, actor="user", project="fulfilment"):
        instance = WorkContext(self.db, actor=actor, project=project)
        self.addCleanup(instance.close)
        return instance

    def declare(self, text="寄到南投，週五之前。", lifetime="durable", **changes):
        return self.w.record(
            **{**self.key, **changes}, quote=text, source="orders/17#3", lifetime=lifetime
        )

    def need(self, **changes):
        return self.w.need(**{**self.key, **changes}, missing=True)

    def test_claim_and_original_reference_are_exact(self):
        text = ' 第一行\n第二行 "原樣"。 '
        seq = self.declare(text)
        self.w.close()
        copy = self.open()
        focus = copy.need(**self.key, missing=True)
        self.assertEqual(focus["state"], "evidence")
        self.assertEqual(
            focus["evidence"],
            dict(
                quote=text,
                source="orders/17#3",
                event=seq["event"],
                version="rev-1",
                lifetime="durable",
            ),
        )
        self.assertEqual(focus["artifact_id"], "invoice/17")
        self.assertFalse(copy.events(lifetime="session"))

    def test_no_implicit_alias_or_cross_project_lookup(self):
        self.declare()
        for key, other in [
            ("artifact_id", "invoice/17 copy"),
            ("artifact_id", None),
            ("field", "destination name"),
            ("object_id", "A17"),
            ("object_id", "a-17"),
        ]:
            answer = self.need(**{key: other})
            self.assertEqual(answer["state"], "missing")
            self.assertIsNone(answer["evidence"])
        for w in [self.open(actor="someone"), self.open(project="another")]:
            self.assertEqual(w.need(**self.key, missing=True)["state"], "missing")
            self.assertEqual(w.events(), [])
        self.declare("Different album", artifact_id="duplicate")
        self.assertNotEqual(self.need()["evidence"], self.need(artifact_id="duplicate")["evidence"])

    def test_already_supplied_input_never_injects_old_evidence(self):
        self.declare("old")
        supplied = self.w.need(**self.key, missing=False)
        self.assertEqual(supplied["state"], "present")
        self.assertIsNone(supplied["evidence"])
        self.assertNotIn("old", json.dumps(supplied))
        with self.assertRaises(ValueError):
            self.w.observe(focus=supplied, before="a", after="b", source="output")

    def test_session_only_leaves_no_files(self):
        self.w.record(**self.key, source="meeting", quote="private instructions")
        focus = self.need()
        self.w.observe(focus=focus, before=None, after="temporary", source="receipt")
        with self.assertRaises(ValueError):
            self.w.observe(
                focus=focus, before=None, after="private", source="receipt", lifetime="durable"
            )
        self.assertEqual(
            [r["op"] for r in self.w.events(lifetime="session")], ["record", "observe"]
        )
        self.assertEqual(self.w.events(), [])
        self.assertEqual(self.open().need(**self.key, missing=True)["state"], "missing")
        self.w.close()
        self.assertEqual(list(self.dir.iterdir()), [])

    def test_new_session_cannot_use_preceding_sessions_focus(self):
        self.w.record(**self.key, quote="a", source="s")
        saved = self.need()
        with WorkContext(None, actor="user", project="fulfilment") as other:
            other.record(**self.key, quote="a", source="s")
            with self.assertRaises(ValueError):
                other.observe(focus=saved, before="1", after="2", source="readback")
            with self.assertRaises(ValueError):
                other.withdraw(**self.key, source="delete", lifetime="durable")
        self.assertFalse(self.db.exists())

    def test_volatile_scopes_and_receipts_do_not_leak_to_wal(self):
        self.declare("base")
        secret = "never-store-this"
        for worker in [self.w, self.open(actor=secret), self.open(project=secret)]:
            worker.record(**self.key, quote=secret, source=secret)
            temporary = worker.need(**self.key, missing=True)
            worker.observe(focus=temporary, before=secret, after=secret, source=secret)
            self.assertEqual(temporary["evidence"]["quote"], secret)
        for f in self.dir.iterdir():
            self.assertNotIn(secret.encode(), f.read_bytes())
        self.assertEqual(self.open().need(**self.key, missing=True)["evidence"]["quote"], "base")

    def test_withdrawals_durable_and_temporary(self):
        self.declare("v1")
        self.w.withdraw(**self.key, source="chat/2")
        self.assertEqual(self.need()["state"], "withdrawn")
        # Only this session sees a temporary withdrawal.
        self.assertEqual(self.open().need(**self.key, missing=True)["evidence"]["quote"], "v1")
        self.w.withdraw(**self.key, quote="作廢", source="chat/3", lifetime="durable")
        self.assertEqual(self.open().need(**self.key, missing=True)["state"], "withdrawn")
        self.assertIsNone(self.need()["evidence"])
        self.declare("explicit replacement")
        self.assertEqual(self.need()["evidence"]["quote"], "explicit replacement")

    def test_version_change_invalidates_other_fields_even_on_version_reuse(self):
        for life in ("session", "durable"):
            self.declare("Friday", life, field="date")
            self.declare("warehouse", life)
            self.assertEqual(self.need(field="date")["state"], "evidence")
            self.declare("client", life, version="rev-2")
            self.assertEqual(self.need()["state"], "stale")
            self.assertIsNone(self.need()["evidence"])
            self.assertEqual(self.need(version="rev-2", field="date")["state"], "missing")
            self.declare("new delivery", life)
            self.assertEqual(self.need(field="date")["state"], "missing")

    def test_private_revision_does_not_revive_old_field(self):
        self.declare("expected date", field="day")
        self.declare("new address", "session", version="rev-2")
        self.declare("old tag again", "session")
        self.assertEqual(self.need(field="day")["state"], "missing")
        self.declare("confirmed", field="day")
        self.assertEqual(self.need(field="day")["evidence"]["quote"], "confirmed")

    def test_concurrent_correction_supersedes_session_field(self):
        self.declare("first")
        self.declare("session fix", "session")
        other = self.open()
        other.record(
            **{**self.key, "field": "priority"}, quote="urgent", source="z", lifetime="durable"
        )
        self.assertEqual(self.need()["evidence"]["quote"], "session fix")
        other.withdraw(**self.key, source="chat/4", lifetime="durable")
        self.assertEqual(self.need()["state"], "withdrawn")
        self.declare("private new revision", "session", version="beta")
        other.record(**self.key, quote="confirmed", source="s", lifetime="durable")
        self.assertEqual(self.need()["evidence"]["quote"], "confirmed")

    def test_reject_stale_or_modified_observation_links(self):
        self.declare()
        original = self.need()
        for focus in (
            {**original, "actor": "other"},
            {**original, "evidence": None},
            {**original, "evidence": {**original["evidence"], "quote": "changed"}},
        ):
            with self.assertRaises(ValueError):
                self.w.observe(focus=focus, source="out", before="", after="x", lifetime="durable")
        self.declare("replacement")
        with self.assertRaises(ValueError):
            self.w.observe(focus=original, source="r", before="", after="x", lifetime="durable")
        self.assertEqual([r["op"] for r in self.w.events()], ["record", "record"])

    def test_receipt_reads_actual_file_and_does_not_replace_evidence(self):
        # The host application owns file access and the acceptance criterion.
        path = self.dir / "daily.csv"
        path.write_text("id,place\n17,\n", "utf8")

        def read():
            with path.open(encoding="utf8", newline="") as f:
                return next(csv.DictReader(f))["place"]

        before = read()
        self.declare("週五請寄到倉庫", field="place")
        focus = self.need(field="place")
        self.assertEqual(read(), before)
        path.write_text("id,place\n17,門市\n", "utf8")
        out = self.w.observe(
            focus=focus, before=before, after=read(), source="daily.csv#17", lifetime="durable"
        )
        self.assertEqual(out["after"], "門市")
        self.assertEqual(out["evidence"], focus["evidence"])
        self.assertEqual(self.need(field="place"), focus)
        events = self.open().events(after=focus["evidence"]["event"], limit=1)
        self.assertEqual(events[0]["event"], out["event"])
        self.assertEqual(events[0]["before"], "")
        self.assertEqual(events[0]["after"], read())
        self.assertNotIn("ok", events[0])

    def test_validation_and_isolation(self):
        for kw in (
            dict(version=""),
            dict(field=""),
            dict(object_id="\0"),
            dict(artifact_id=""),
            dict(lifetime="invalid"),
            dict(text="x" * 8193),
        ):
            with self.assertRaises(ValueError):
                self.declare(**kw)
        with self.assertRaises(ValueError):
            self.w.need(**self.key, missing=1)
        with self.assertRaises(ValueError):
            self.w.events(limit=101)
        with closing(sqlite3.connect(self.db)) as db:
            db.execute("CREATE TABLE foreign_table(x)")
        old = self.db.read_bytes()
        with self.assertRaises(ValueError):
            self.declare("non-empty")
        self.assertEqual(self.db.read_bytes(), old)

    def call_cli(self, payload, *, file=False, db=True):
        encoded = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
        args = ["sumeru"] + (["--db", str(self.db)] if db else []) + ["work-context"]
        if file:
            f = self.dir / "request.json"
            f.write_text(encoded, "utf-8-sig")
            args.append(str(f))
        out = io.StringIO()
        with (
            patch("sys.argv", args),
            patch("sys.stdin", io.StringIO(encoded)),
            redirect_stdout(out),
        ):
            cli.execute()
        return json.loads(out.getvalue())

    def test_cli_strict_lifetime_and_recording(self):
        path = dict(
            actor="HR",
            project="meetings",
            object_id="agenda/3",
            version="rev-b",
            field="venue",
            artifact_id="original/204",
        )
        write = dict(**path, op="record", quote="會議改在中央館", source="msg:113")
        with self.assertRaises(ValueError):
            self.call_cli(write)
        with self.assertRaises(ValueError):
            self.call_cli(dict(**write, lifetime="durable"), db=False)
        with self.assertRaises(ValueError):
            self.call_cli('{"op":"record","op":"need"}')
        self.assertFalse(self.db.exists())
        self.call_cli(dict(**write, lifetime="durable"), file=True)
        res = self.call_cli(dict(**path, op="need", missing=True))
        self.assertEqual(res["evidence"]["quote"], write["quote"])
        receipt = dict(
            op="observe",
            actor=path["actor"],
            project=path["project"],
            focus=res,
            lifetime="durable",
            before=None,
            after="中央館",
            source="invite/3",
        )
        result = self.call_cli(receipt)
        self.assertEqual(result["after"], "中央館")
        self.call_cli(dict(**path, op="withdraw", lifetime="durable", source="msg:114"))
        updated = self.call_cli(dict(**path, op="need", missing=True))
        self.assertEqual(updated["state"], "withdrawn")
        self.assertIsNone(updated["evidence"])
        with self.assertRaises(ValueError):
            self.call_cli(receipt)

    def test_cli_session_readback_and_invalid_batches(self):
        req = dict(actor="analyst", project="parts")
        k = dict(object_id="bk-17", version="v2", field="code")
        steps = [
            dict(**k, op="record", quote="7B", source="log/part", lifetime="session"),
            dict(**k, op="need", missing=True),
            dict(
                op="observe",
                focus="previous",
                before=7,
                after="7B",
                source="file/actual",
                lifetime="session",
            ),
            dict(op="events", lifetime="session"),
        ]
        result = self.call_cli(dict(**req, steps=steps), db=False)
        self.assertEqual(result[1]["evidence"]["quote"], "7B")
        self.assertEqual(result[2]["after"], "7B")
        self.assertEqual([x["op"] for x in result[3]], ["record", "observe"])
        self.assertEqual(self.call_cli({**req, **steps[1]})["state"], "missing")
        for bad in (
            [],
            [steps[0]] * 65,
            [{"op": "__init__"}],
            [dict(steps[0], lifetime="durable")],
        ):
            with self.assertRaises(ValueError):
                self.call_cli(dict(**req, steps=bad))
        self.assertFalse(self.db.exists())

    def test_separate_workspace_file_remains_unchanged(self):
        with Workspace(self.db, actor="other", workspace="catalog") as old:
            old.put("x", version="1", fields={"day": "Fri"}, source="log/1")
        original = self.db.read_bytes()
        with self.assertRaises(ValueError):
            self.call_cli(
                dict(
                    **self.key,
                    actor="other",
                    project="catalog",
                    op="record",
                    lifetime="durable",
                    source="log/1",
                    quote="other",
                )
            )
        self.assertEqual(self.db.read_bytes(), original)
