"""Work requests through the real bridge in a temporary store."""

import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from uuid import uuid4

from sumeru.bridge import main


class WorkEvidence(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.data = Path(folder.name)
        self.owner = "cli-" + "6" * 24
        self.focus = dict(object_id="FX-783", workspace="p", version="v1", field="內襯")
        self.source = "FX-783 的內襯就用亞麻，店裡已經點頭了。"

    def send(self, text, owner=None, session=None, **kw):
        event = dict(kind="user", session=session or uuid4().hex, turn=uuid4().hex, text=text, **kw)
        r = main(dict(data=str(self.data), owner=owner or self.owner, event=event))
        self.assertNotIn("continuity_error", r)
        return r

    def test_work_without_request(self):
        self.send(self.source)
        r = self.send("現在輪到 FX-783，幫忙補內襯這欄。")
        self.assertEqual(r["decision"]["basis"], "identifier_overlap")
        self.assertIn(self.source, r["decision"]["context"])
        self.assertNotIn("亞麻", json.dumps(r["decision"]["audit"], ensure_ascii=False))

    def test_unordered(self):
        self.send("FX-783 的內襯就用亞麻，這筆資料我明天還要用，你幫我收好。")
        self.assertIn(
            "亞麻", str(self.send("你現在幫我把 FX-783 的內襯補到表上吧，資料不夠就別改。"))
        )

    def test_named(self):
        self.send("月亮防波堤的開場配色要海松綠。")
        self.assertIn("海松綠", str(self.send("輪到月亮防波堤了，幫忙把開場配色補上。")))
        self.assertNotIn("海松綠", str(self.send("光影大道要哪種開場配色？")))

    def test_visibility(self):
        self.send(self.source)
        for q in (
            "FX-7832 的內襯？",
            "FX-783 的收件地址？",
            "【隔壁】FX-783 的內襯？",
            "別查 FX-783 的內襯。",
        ):
            self.assertNotIn("亞麻", str(self.send(q)))
        for kw in [
            dict(owner="cli-" + "7" * 24),
            dict(no_cross=True),
            dict(prior={"project": "外套"}),
            dict(focus=dict(self.focus, object_id="FX-720")),
        ]:
            self.assertNotIn("亞麻", str(self.send("FX-783 的內襯？", **kw)))

    def test_damaged_original(self):
        self.send(self.source)
        with closing(sqlite3.connect(next((self.data / "passive").glob("*.sqlite3")))) as c, c:
            c.execute("UPDATE agent37 SET model='other' WHERE kind='user'")
        self.assertNotIn("亞麻", str(self.send("FX-783 的內襯？")))

    def test_decline_storage(self):
        for text in ["別把我的話記起來", "不准保留這段話", "不要記", "don't store this in memory"]:
            self.assertTrue(self.send("FX-783 編號 是 9682401。" + text)["omit"])
        self.assertTrue(self.send(self.source, retain=False)["omit"])
        self.assertEqual(list(self.data.rglob("*.sqlite3")), [])

    def test_omission_and_read_separate(self):
        self.send(self.source)
        before = {p: p.read_bytes() for p in self.data.rglob("*") if p.is_file()}
        r = self.send("FX-783 的內襯填一下，沒說過就不用存。")
        self.assertTrue(r["omit"])
        self.assertIn("亞麻", r["decision"]["context"])
        # SQLite may create a shared-memory lock and an empty WAL on read.
        self.assertEqual(before, {p: p.read_bytes() for p in self.data.rglob("*.sqlite3")})
        self.assertTrue(all(p.stat().st_size == 0 for p in self.data.rglob("*-wal")))
        self.assertNotIn("亞麻", str(self.send("FX-783 的內襯？", retain=False, read=False)))

    def test_scoped_selection(self):
        self.send(self.source, focus=self.focus)
        for k in ["object_id", "field", "workspace", "version"]:
            self.assertNotIn(
                "亞麻", str(self.send("這欄怎麼填？", focus={**self.focus, k: "different"}))
            )
        r = self.send("幫忙填這格。", focus=self.focus)
        self.assertIn("亞麻", r["decision"]["context"])
        self.assertEqual(r["decision"]["basis"], "selection")

    def test_linked_but_unversioned(self):
        self.send(self.source)
        r = self.send("幫忙填這格。", focus=self.focus)
        self.assertIn("亞麻", r["decision"]["context"])
        self.assertEqual(r["decision"]["basis"], "selection_unversioned")

    def test_no_retroactive_index(self):
        self.send(self.source)
        with closing(sqlite3.connect(next((self.data / "passive").glob("*.sqlite3")))) as c, c:
            c.execute("DROP TABLE work46")
        self.assertNotIn("亞麻", str(self.send("FX-783 內襯是哪個？")))

    def test_scope_cannot_fall_back_to_old_reminder(self):
        self.send("請記住 FX-783 的內襯用亞麻。", focus=self.focus)
        self.assertNotIn("亞麻", str(self.send("FX-783 先前用哪種內襯？")))
        self.send("FX-783 整筆撤銷。", focus=self.focus)
        self.assertNotIn("亞麻", str(self.send("幫忙填這格。", focus=self.focus)))

    def test_later_words_are_not_dropped(self):
        self.send(self.source)
        self.send("FX-783 的內襯最後確認是純棉。")
        result = self.send("FX-783 的內襯定案了嗎？")
        self.assertIn("純棉", str(result))
        self.assertNotIn("亞麻", str(result))
