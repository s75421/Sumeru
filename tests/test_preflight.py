"""Regression cases identified during the independent package review."""

import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from unittest import TestCase

from sumeru import Memory


class PreflightTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.m = Memory(self.folder / "四月.db", root=self.folder)
        self.addCleanup(self.m.close)

    def put(self, text, **options):
        return self.m.call("record", text=text, index=False, project="春", **options)

    def packet(self, **options):
        return self.m.call("bundle", project="春", **options)

    def test_parallel_first_open(self):
        for k in range(4):
            p = self.folder / f"simultaneous-{k}.sqlite3"
            wait = Barrier(6)

            def insert(i):
                wait.wait(timeout=30)
                with Memory(p, root=self.folder) as memory:
                    memory.call("record", text="第" + str(i) + "份", index=False)

            with ThreadPoolExecutor(max_workers=6) as pool:
                list(pool.map(insert, range(6)))
            with Memory(p, root=self.folder) as app:
                self.assertEqual(app.call("status")["counts"]["source"], 6)
                self.assertTrue(app.call("audit")["ok"])

    def test_index_omits_one_of_two_sources(self):
        for t in ("盒子在西邊。", "盒子在東邊。"):
            self.put(t)
        self.m.store.db.execute("delete from literal4 where rowid=2")
        packet = self.packet(query="盒子")
        self.assertFalse(self.m.call("verify_packet", packet=packet)["ok"])
        self.assertEqual(self.m.call("corroborate", project="春", query="盒子")["missing"], [2])
        self.m.call("rebuild")
        fresh = self.packet(query="盒子")
        self.assertTrue(self.m.call("verify_packet", packet=fresh)["ok"])
        self.assertEqual(fresh["source_ids"], [1, 2])

    def test_filename_is_not_file_text(self):
        f = self.folder / "已經繳費.bin"
        f.write_bytes(b"\xff\xfe\x00\x01\x83")
        stored = self.m.call("import", path=f, project="春", index=False)
        b = self.packet(query="繳費")
        self.assertEqual(b["context"], "")
        self.assertFalse(self.m.call("verify_packet", packet=b)["ok"])
        search = self.m.call("search", query="繳費", semantic=False)
        self.assertFalse(search["hits"])
        self.assertFalse(search["suggestions"][0]["verified"])
        audit = self.m.call("audit")
        self.assertTrue(audit["ok"])
        self.assertFalse(audit["complete_text_coverage"])
        copy = self.folder / "copy.bin"
        self.m.call("export", sid=stored["id"], path=copy)
        self.assertEqual(f.read_bytes(), copy.read_bytes())

    def test_unmapped_text_does_not_certify(self):
        self.put("負責人是小荷。", raw=b"abc")
        self.assertFalse(self.m.call("timeline", project="春", field="負責人")["values"])
        b = self.packet(query="小荷")
        self.assertFalse(self.m.call("verify_packet", packet=b)["ok"])
        self.assertFalse(self.m.call("trace", sid=1)["L5"]["verified"])

    def test_line_endings_json_and_bom(self):
        obj = {"旗標": "春天好", "序號": [1, 2]}
        for raw, text, key in [
            ("  第一行\r\n第二行  ".encode("utf-8-sig"), "第一行\n第二行", "第二行"),
            (
                json.dumps(obj, ensure_ascii=False).encode(),
                json.dumps(obj, ensure_ascii=False, indent=2),
                "春天好",
            ),
        ]:
            self.put(text, raw=raw)
            b = self.packet(query=key)
            self.assertTrue(self.m.call("verify_packet", packet=b)["ok"])
            a = self.m.call("audit")
            self.assertTrue(a["ok"], a)
            self.assertTrue(a["complete_text_coverage"])

    def test_gap_in_text_is_rejected(self):
        with self.assertRaises(ValueError):
            self.put("盒子放在東邊", spans=[(0, 2, "盒子", None)])
        self.assertEqual(self.m.call("status")["counts"]["source"], 0)

    def test_later_retraction_after_unrelated_field(self):
        self.put("負責人是小禾。", session="a")
        self.put("地點是南港。", session="a")
        self.put("更正，之前那句負責人作廢。", session="a")
        self.assertFalse(self.m.call("timeline", project="春", field="負責人")["values"])
        self.assertEqual(
            self.m.call("timeline", project="春", field="地點")["values"][0]["value"], "南港"
        )
        packet = self.packet(field="負責人")
        self.assertEqual(packet["source_ids"], [1, 3])

    def test_distinct_sessions(self):
        self.put("負責人是小禾。", session="a")
        self.put("換成小波。", session="b")
        self.assertEqual(
            self.m.call("timeline", project="春", field="負責人")["values"][0]["value"], "小禾"
        )

    def test_negation_does_not_repeat_stale_value(self):
        self.put("負責人是小禾。")
        self.put("負責人不是小禾，是小波。")
        self.assertFalse(self.m.call("timeline", project="春", field="負責人")["values"])
        self.assertIn("不是小禾", self.packet(field="負責人")["context"])

    def test_inactive_record_excluded_consistently(self):
        self.put("負責人是小禾。", active=False)
        self.assertFalse(self.packet(field="負責人")["context"])
        self.assertFalse(self.packet(query="負責人")["context"])
