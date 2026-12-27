"""4.0 acceptance. Only temporary data, no model weights or personal databases."""

import sqlite3
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from sumeru import Memory
from sumeru.conversation.calibration import calibrate
from sumeru.shelf import across
from sumeru.vault.catalog import migrate


class EvidenceTests(TestCase):
    def setUp(self):
        t = TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.home = Path(t.name)
        self.file = self.home / "資料 庫.db"
        self.m = Memory(self.file, root=self.home)
        self.addCleanup(self.m.close)

    def put(self, text, **kw):
        return self.m.call("record", project="晨光", text=text, index=False, **kw)

    def packet(self, **kw):
        return self.m.call("bundle", project="晨光", **kw)

    def state(self, **kw):
        return self.m.call("timeline", project="晨光", field="負責人", **kw)["values"]

    def test_verifier_mutations(self):
        self.assertEqual(calibrate()["errors"], [])

    def test_no_false_revival(self):
        a = self.put("負責人是小竹。")
        b = self.put("更正，負責人改成小禾。")
        self.put("撤回剛剛的更正。")
        self.assertFalse(self.state())
        self.assertEqual(self.state(known=b["recorded"])[0]["value"], "小禾")
        self.assertEqual(self.state(known=a["recorded"])[0]["value"], "小竹")
        r = self.packet(field="負責人")
        self.assertEqual(r["source_ids"], [1, 2, 3])
        self.assertTrue(self.m.call("verify_packet", packet=r)["ok"])

    def test_both_voices(self):
        self.put("負責人是小竹。", actor="甲")
        self.put("負責人是小禾。", actor="乙")
        self.assertEqual(len(self.state()), 2)
        self.assertEqual(len(self.packet(field="負責人")["evidence"]), 2)
        self.assertEqual(self.packet(field="負責人", budget=5)["context"], "")

    def test_ambiguous(self):
        for i, text in enumerate(
            [
                "負責人是小竹。後來換成小禾。",
                "我可沒說負責人是小竹。",
                "聽說負責人是小竹。",
                "負責人是小竹，這是例句。",
            ]
        ):
            self.put(text, session=str(i))
            self.assertFalse(self.state())
            self.assertIn(text, self.packet(field="負責人")["context"])

    def test_unicode_budget_and_positions(self):
        text = "🌲" * 1070 + "甲" + "子" * 181 + "乙" + "🍐" * 2100 + "ＡＢＣＤ"
        self.put(text)
        for needle in ("ＡＢＣＤ", "abcd", "🍐", "甲" + "子" * 181 + "乙"):
            kw = dict(project="晨光", query=needle)
            r = self.m.call("corroborate", **kw)
            self.assertTrue(r["ok"], r)
            self.assertEqual(r["originals"], 1)
            p = self.packet(query=needle, budget=480)
            self.assertTrue(self.m.call("verify_packet", packet=p, request=p["request"])["ok"])
            row = p["evidence"][0]
            self.assertTrue(row["partial"])
            self.assertEqual(text.encode()[slice(*row["raw_bytes"])].decode(), row["quote"])
            self.assertLess(p["chars"], 480)
            self.assertFalse(
                self.m.call("verify_packet", packet=p, request={"project": "南"})["ok"]
            )

    def test_independent_omission(self):
        self.put("藍盒子先不用動")
        self.m.store.db.execute("delete from literal4 where rowid=1")
        kw = dict(project="晨光", query="藍盒子")
        self.assertEqual(self.m.call("corroborate", **kw)["missing"], [1])
        self.m.call("rebuild")
        self.assertTrue(self.m.call("corroborate", **kw)["ok"])

    def test_small_shared_phrase(self):
        self.put("員工的腳踏車可以停在北側車棚。")
        r = self.m.call("search", query="買了不喜歡可以幾天內退？", project="晨光", semantic=False)
        self.assertEqual(r["hits"], [])

    def test_multiple_vaults(self):
        self.put("胸章在小蘭手上。")
        b = self.home / "第二份.db"
        with Memory(b) as m:
            m.call("record", text="胸章在小青手上。", project="晨光", index=False)
        missing = self.home / "尚未匯入.db"
        r = across([self.file, b, missing], project="晨光", query="胸章")
        self.assertFalse(r["ok"])
        self.assertFalse(missing.exists())
        self.assertEqual(
            [(x["volume"], x["hits"][0]["id"]) for x in r["volumes"][:2]], [(1, 1), (2, 1)]
        )

    def test_old_vault_intact(self):
        import sumeru

        src = self.home / "old.db"
        dest = self.home / "new.db"
        con = sqlite3.connect(src)
        con.executescript((Path(sumeru.__file__).parent / "vault/schema.sql").read_text("utf8"))
        con.close()
        before = src.read_bytes()
        with self.assertRaises(ValueError):
            Memory(src)
        self.assertTrue(migrate(src, dest)["ok"])
        self.assertEqual(before, src.read_bytes())
        with self.assertRaises(ValueError):
            migrate(src, dest)

    def test_conflicting_batch_rolls_back(self):
        with self.assertRaises(ValueError), self.m.store.atomic():
            self.put("第一句", uid="一")
            self.put("第二句", uid="一")
        self.assertEqual(self.m.call("status")["counts"]["source"], 0)
