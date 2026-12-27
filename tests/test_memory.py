"""Public API tests. Every database lives under a temporary directory."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest.mock import patch

from sumeru import Memory, __version__
from sumeru.conversation.assurance import relations, replay
from sumeru.library.catalog import prepare, query
from sumeru.library.tree import Tree


class MemoryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name) / "測試 空間"
        env = patch.dict(
            os.environ, {"SUMERU_HOME": str(self.home), "SUMERU_MODELS": str(self.home / "empty")}
        )
        env.start()
        self.addCleanup(env.stop)
        self.memory = Memory()
        self.addCleanup(self.memory.close)
        self.call = self.memory.call

    def test_exact_bytes_and_idempotent_import(self):
        source = self.home / "原文.txt"
        raw = "  📌 這份入場證先交給芷晴。\r\n".encode("utf-8-sig")
        source.write_bytes(raw)
        saved = self.call("import", path=source)
        self.assertTrue(self.call("import", path=source)["duplicate"])
        hit = self.call("search", query="入場證")["hits"][0]
        self.assertTrue(hit["verified"])
        lo, hi = hit["raw_bytes"]
        self.assertEqual(raw[lo:hi].decode(), hit["excerpt"])
        output = self.home / "copy.txt"
        self.call("export", sid=saved["id"], path=output)
        self.assertEqual(raw, output.read_bytes())
        source.write_text("入場證換人保管。", encoding="utf8")
        self.assertNotEqual(saved["id"], self.call("import", path=source)["id"])
        self.assertTrue(self.call("status", deep=True)["ok"])

    def test_no_weights_and_project_isolation(self):
        saved = self.call("record", project="南館", text="訂單 QH1234 在南館。")
        self.assertEqual(saved["index"], {"indexed": 0, "warnings": [], "mode": "lexical"})
        self.assertEqual(self.call("search", project="北館", query="QH1234")["hits"], [])
        result = self.call("search", project="南館", query="QH1234")
        self.assertTrue(result["hits"][0]["verified"])
        self.assertEqual(result["warnings"], [])
        self.assertEqual(self.call("status")["version"], __version__)

    def test_idempotency_key_collision_rolls_back(self):
        rec = dict(text="手冊用藍色。", uid="form-7")
        self.call("record", **rec)
        self.assertTrue(self.call("record", **rec)["duplicate"])
        with self.assertRaises(ValueError):
            self.call("record", text="手冊用黃色。", uid="form-7")
        self.assertEqual(self.call("status", deep=True)["counts"]["source"], 1)

    def test_two_clocks_and_correction(self):
        def save(value, day, **options):
            return self.call(
                "record",
                text="負責人是" + value + "。",
                valid=day,
                claims=[{"field": "負責人", "value": value}],
                **options,
            )

        first = save("阿蘭", "2020-01-01")
        save("小竹", "2020-02-01", op="更正", ref=first["facts"][0])

        def values(day, **cutoff):
            report = self.call("timeline", field="負責人", valid=day, **cutoff)
            return [v["value"] for v in report["values"]]

        self.assertEqual(values("2019-12-31"), [])
        self.assertEqual(values("2020-01-09"), ["阿蘭"])
        self.assertEqual(values("2020-03-01", known=first["recorded"]), ["阿蘭"])
        self.assertEqual(values("2020-03-01"), ["小竹"])

    def test_independent_conflict(self):
        for family, value in [("east", "阿蘭"), ("west", "小竹")]:
            self.call(
                "record",
                kind="official",
                family=family,
                actor=family,
                text="負責人是" + value + "。",
                claims=[{"field": "負責人", "value": value}],
            )
        r = self.call("timeline", field="負責人")
        self.assertEqual(r["status"], "衝突")
        self.assertEqual(len(r["values"]), 2)

    def test_historical_tags(self):
        saved = self.call("record", text="手冊定稿")
        sid, rev = saved["id"], saved["revision"]
        tag = "狀態/已發佈"
        self.call("taxonomy", operation="edit", sid=sid, add=[tag], base=rev)
        self.assertIn(tag, self.call("taxonomy", sid=sid)["tags"])
        self.assertNotIn(tag, self.call("taxonomy", sid=sid, rev=rev)["tags"])
        self.call("taxonomy", operation="restore", sid=sid, rev=rev)
        self.assertEqual(saved["tags"], self.call("taxonomy", sid=sid)["tags"])

    def test_damaged_source_is_not_cited(self):
        sid = self.call("record", text="黑貓交接。")["id"]
        self.memory.store.db.execute("UPDATE raw SET z=?", (zlib.compress(b"changed"),))
        with self.assertRaises(ValueError):
            self.call("trace", sid=sid)
        with self.assertRaises(ValueError):
            self.call("status", deep=True)

    def test_backup_round_trip(self):
        self.call("record", text="借用單在西館。")
        copy = self.call("backup", folder=self.home / "copies")
        with Memory(copy["path"]) as other:
            self.assertEqual(other.call("status", deep=True)["counts"]["source"], 1)

    def test_library_quote(self):
        directory = self.home / "library"
        directory.mkdir()
        article = directory / "說明.md"
        article.write_text("藍色通行證使用到月底。", encoding="utf8")
        path = self.home / "index.db"
        self.assertTrue(prepare(path, directory=directory)["audit"]["ok"])
        hit = query("通行證", path, directory=directory)["hits"][0]
        with Tree(path) as tree:
            self.assertEqual(hit["quote"], tree.read(hit["ref"])["quote"])
            article.write_text("原文已變更。", encoding="utf8")
            with self.assertRaises(ValueError):
                tree.read(hit["ref"])


class PackagingTests(unittest.TestCase):
    def test_demo_does_not_initialize_default_vault(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td) / "unused"
            out = subprocess.check_output(
                [sys.executable, "-I", "-X", "utf8", "-m", "sumeru", "demo"],
                cwd=td,
                env=dict(os.environ, SUMERU_HOME=str(home)),
            )
            self.assertTrue(json.loads(out)["verified"])
            self.assertFalse(home.exists())

    def test_assurance_fixtures(self):
        self.assertEqual(replay(), [])
        checks = relations()
        self.assertEqual(checks["count"], 66)
        self.assertFalse(checks["errors"])
