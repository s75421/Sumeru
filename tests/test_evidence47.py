"""A host projection narrows the question. It cannot create a historical binding."""

import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from uuid import uuid4

from sumeru.bridge import main
from sumeru.context.work import mentions, passage


class WorkPoint(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)
        self.scope = dict(workspace="art", version="rev", object_id="M-902", field="配色")
        self.addr = dict(work_point=["M-902", "配色"], fields=["配色", "配色代碼", "分類"])
        self.question = "M-902 這筆，配色那欄補一下。"
        self.old = "M-902 試過三種顏色，最後挑了薰衣草紫。"

    def send(self, text, owner="cli-" + "7" * 24, **metadata):
        event = dict(kind="user", session=uuid4().hex, turn=uuid4().hex, text=text, **metadata)
        out = main(dict(data=str(self.path), owner=owner, event=event))
        self.assertNotIn("continuity_error", out)
        return out.get("decision") or {}

    def test_headers(self):
        labels = ["time", "start time", "start time zone"]
        self.assertEqual(list(mentions("start time zone", labels)), ["start time zone"])
        self.assertEqual(list(mentions("time and start time", labels)), ["time", "start time"])
        self.assertEqual(list(mentions("甲乙丙", ["甲乙", "乙丙", "乙"])), ["甲乙", "乙丙"])
        self.assertEqual(list(mentions("aaaa", ["aaa", "aa"])), ["aaa", "aaa"])

    def test_object_only(self):
        self.send(self.old)
        d = self.send(self.question, **self.addr)
        self.assertEqual(d["basis"], "object_only")
        self.assertFalse(d["version_bound"])
        self.assertEqual(d["audit"][0]["event"], d["refs"][0])
        self.assertEqual(d["audit"][0]["end"], len(self.old))
        self.assertIn(json.dumps(self.old, ensure_ascii=False), d["context"])
        self.assertIn("欄位未核", d["context"])
        self.assertNotIn("#1", d["context"])
        self.assertNotIn("配色代碼", str(d))
        # No record of other column names in the original, shadow index or audit.
        with closing(sqlite3.connect(next((self.path / "passive").glob("*.sqlite3")))) as db:
            for sql in ["select body from agent37", "select report from choice42"]:
                self.assertNotIn("配色代碼", str(db.execute(sql).fetchall()))

    def test_nested(self):
        self.send("M-902 的配色代碼是 UB721。")
        self.assertNotIn("UB721", str(self.send(self.question, **self.addr)))
        self.send("M-902 的配色是紫，配色代碼是 UB721。")
        self.assertIn("紫", str(self.send(self.question, **self.addr)))

    def test_ambiguous_rows(self):
        self.send("M-902 和 M-903，配色一個紅一個綠。")
        self.assertNotIn("綠", str(self.send(self.question, **self.addr)))
        self.assertIsNone(passage("M-902.png", "m-902"))
        self.assertIsNone(passage("M-902、M-903 兩筆", "m-902"))

    def test_multiple_objects(self):
        original = "M-903 先保留，M-902 配色是桃紅，附圖 plate_29.tif。"
        self.send(original)
        self.assertNotIn("桃紅", str(self.send("M-902 要怎麼配色？")))
        d = self.send(self.question, **self.addr)
        self.assertIn(original, d["context"])
        self.assertNotIn(
            "桃紅", str(self.send("M-903 的配色？", work_point=["M-903", "配色"], fields=["配色"]))
        )

    def test_scoped_history(self):
        self.send(self.old, focus=self.scope)
        for metadata in [
            {},
            dict(focus=dict(self.scope, version="rev2")),
            dict(focus=dict(self.scope, workspace="other")),
            dict(focus=self.scope, read=False),
            dict(focus=self.scope, no_cross=True),
            dict(focus=self.scope, owner="cli-" + "8" * 24),
            dict(focus=self.scope, prior={"project": "other"}),
        ]:
            self.assertNotIn("薰衣草紫", str(self.send(self.question, **self.addr, **metadata)))
        hit = self.send(self.question, focus=self.scope, **self.addr)
        self.assertTrue(hit["version_bound"])

    def test_unbound_version_is_unknown(self):
        self.send(self.old)
        d = self.send(self.question, focus=self.scope, **self.addr)
        self.assertFalse(d["version_bound"])

    def test_unchanged_without_coordinates(self):
        self.send(self.old)
        self.assertNotIn("薰衣草紫", str(self.send("M-902 的預算？")))
        self.assertNotIn(
            "薰衣草紫",
            str(self.send("M-902 的配色？", work_point=["M-903", "配色"], fields=["配色"])),
        )

    def test_no_omitted_content(self):
        self.send(self.old, retain=False)
        self.assertNotIn("薰衣草紫", str(self.send(self.question, **self.addr)))

    def test_same_title_another_code(self):
        self.send("M-9020「月光」的配色是藍灰。")
        self.assertNotIn("藍灰", str(self.send("M-902「月光」的配色？", **self.addr)))

    def test_named_object_does_not_supply_missing_work_point(self):
        self.send("車站前的窗景要用鏡頭二。")
        q = "車站前的窗景，分鏡序號這格補一下。"
        self.assertNotIn("鏡頭二", str(self.send(q, retain=False)))
        result = self.send(
            q,
            work_point=["車站前的窗景", "分鏡序號"],
            fields=["分鏡序號", "場景名稱"],
        )
        self.assertIn("鏡頭二", str(result))

    def test_no_winner_among_object_only_candidates(self):
        self.send(self.old)
        self.send("M-902 想來想去就要淺灰。")
        self.assertNotIn("薰衣草紫", str(self.send(self.question, **self.addr)))
