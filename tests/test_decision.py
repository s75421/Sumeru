"""The core must work without an agent, model, server or network."""

import json
import tempfile
import unittest
from pathlib import Path

from sumeru import Memory
from sumeru.bridge import main
from sumeru.context.decision import decide
from sumeru.context.delivery import inspect_delivery
from sumeru.context.review import explain

TAG = "【打樣校對】"
ASK = TAG + "幫我看一下 T-22 的代稱是什麼？"
OLD = TAG + "T-22 的代稱是山風。"
NEW = TAG + "更正，T-22 的代稱換成海浪。"
BOOK = TAG + "幫我寫入單列 CSV，path、bytes、digest 是來源檔案路徑、位元組數、SHA256 前12碼。"
ROW = TAG + "交付的檔案是 中文/二 稿.md，位元組數 540，SHA256 前16碼 a1b2c3d4e5f67890。"


class ChoiceTests(unittest.TestCase):
    def test_one_sentence_at_a_time(self):
        mix = OLD + "T-221 的代稱是雨。"
        r = decide(ASK, [(4, mix), (8, NEW)])
        self.assertEqual(r["refs"], [8])
        self.assertNotIn("山風", r["context"])
        self.assertIn("海浪", r["context"])
        self.assertEqual(
            [x["effect"] for x in r["audit"]], ["competing_value", "off_target", "required"]
        )
        self.assertEqual([x["probe"] for x in r["audit"]], ["add", "add", "remove"])
        self.assertEqual([x["changes"] for x in r["audit"]], [False, False, True])
        i = r["audit"][1]
        self.assertEqual(mix[i["start"] : i["end"]], "T-221 的代稱是雨。")

    def test_different_label_and_uncertain_current(self):
        negative = decide(ASK, [(1, TAG + "T-22 的舊代稱是山風。")])
        self.assertNotIn("山風", negative["context"])
        ambiguous = decide(TAG + "T-22 的代稱可能改成白雲。" + ASK[len(TAG) :], [(1, OLD)])
        self.assertFalse(ambiguous["context"])

    def test_field_update(self):
        r = decide(
            ASK,
            [(1, OLD), (2, TAG + "T-22 的代稱更正為水星。"), (3, TAG + "T-22 的舊代稱改成金星。")],
        )
        self.assertEqual(r["refs"], [2])
        self.assertIn("水星", r["context"])

    def test_header_example(self):
        r = decide(
            "【打样校对】帮我查 T-22 的代称是什么？",
            [
                (1, "【打样校对】T-22 的代称是山风。"),
                (2, "【打样校对】更正，T-22 的代称换成海浪。"),
            ],
        )
        self.assertIn("海浪", r["context"])
        self.assertNotIn("山风", r["context"])

    def test_order_and_size(self):
        for q in [
            BOOK.replace("path、bytes、digest", "bytes、digest、path"),
            BOOK.replace("前12碼", "完整值"),
            BOOK.replace("單列", "多列"),
        ]:
            self.assertFalse(decide(q, [(1, ROW)]).get("contract"))
        self.assertEqual(decide(ASK, [(i, OLD) for i in range(1, 98)])["state"], "overflow")

    def test_duplicate_set_not_removed_together(self):
        r = decide(ASK, [(1, OLD), (2, OLD)])
        self.assertEqual(r["refs"], [2])
        self.assertEqual(r["audit"][-1]["alternative"], "missing")

    def test_conflict_preserved_without_sending_a_guess(self):
        for text in [
            "T-22 的代稱是路燈。",
            "T-22 的代稱可能改成麻雀。",
            "T-22 的代稱不是山風。",
            "T-22 的代稱沒有撤回。",
            "如果 T-22 的代稱撤回。",
        ]:
            with self.subTest(text=text):
                r = decide(ASK, [(1, OLD), (2, TAG + text)])
                self.assertEqual(r["state"], "unclear")
                self.assertNotIn("山風", r["context"])

    def test_cancel_is_decisive(self):
        r = decide(ASK, [(1, OLD), (3, TAG + "T-22 的代稱撤回。")])
        self.assertEqual(r["state"], "cancel")
        self.assertEqual(r["refs"], [3])
        self.assertEqual(r["audit"][-1]["alternative"], "missing")

    def test_ack_and_self_contained(self):
        for q in ["先幫我放著，請只回「收到」。", TAG + "T-22 的代稱改成白鷺。" + ASK[len(TAG) :]]:
            self.assertFalse(decide(q, [(1, OLD)])["context"])

    def test_manifest(self):
        r = decide(BOOK, [(9, ROW)])
        self.assertEqual(r["contract"]["values"], ["中文/二 稿.md", "540", "a1b2c3d4e5f6"])
        self.assertFalse(decide(BOOK.replace("12碼", "40碼"), [(1, ROW)])["contract"])
        self.assertFalse(decide(BOOK + "請含表頭", [(1, ROW)]).get("contract"))
        self.assertFalse(decide(BOOK + "現在改用另一份。", [(1, ROW)]).get("contract"))
        self.assertFalse(decide(BOOK, [(1, ROW), (2, TAG + "改用另一份。")]).get("contract"))

    def test_manifest_cancel_needs_explicit_policy(self):
        rows = [(1, ROW), (2, TAG + "撤回。")]
        self.assertFalse(decide(BOOK, rows).get("contract"))
        r = decide(BOOK + "若已撤回，三欄都填「停」。", rows)
        self.assertEqual(r["contract"]["values"], ["停"] * 3)


class IntegrationTests(unittest.TestCase):
    def setUp(self):
        box = tempfile.TemporaryDirectory()
        self.addCleanup(box.cleanup)
        self.data = Path(box.name)
        self.path = self.data / "passive" / ("cli-" + "f" * 24 + ".sqlite3")
        self.n = 0

    def send(self, text, s="one", owner="f", **extra):
        self.n += 1
        r = main(
            dict(
                data=self.data,
                owner="cli-" + owner * 24,
                event=dict(
                    kind="user",
                    text=text,
                    model="example",
                    turn=f"test{self.n}",
                    session=s,
                    **extra,
                ),
            )
        )
        self.assertFalse(r.get("continuity_error"), r)
        return r.get("decision") or {}

    def test_scope(self):
        self.send(OLD)
        self.send(NEW, "two")
        for r in (
            self.send(ASK, "three", "b"),
            self.send(ASK, "four", no_cross=True),
            self.send(ASK.replace("校對", "校對二"), "five"),
        ):
            self.assertNotIn("海浪", str(r))
        r = self.send(ASK, "six")
        self.assertIn("海浪", r["context"])
        self.assertEqual(r["scope"], "cross")
        with Memory(self.path) as a:
            rows = a.call("choices", project="打樣校對")
            self.assertIn("舊值可能混淆", explain(rows))
            self.assertIn("海浪", explain(rows))

    def test_tamper(self):
        self.send(OLD)
        self.send(NEW)
        self.send(ASK)
        with Memory(self.path) as a:
            with a.store.db as c:
                c.execute("UPDATE agent37 SET model='changed' WHERE tid='test2' AND kind='user'")
            self.assertNotIn("海浪", explain(a.call("choices")))
        self.assertEqual(self.send(ASK, "new")["state"], "unavailable")

    def test_link_cutoff(self):
        self.send(OLD)
        self.send(NEW)
        self.send(ASK, "two")
        with Memory(self.path) as a:
            with a.store.db as c:
                orig, cut = c.execute(
                    "select root,id from agent37 where kind='user' and tid='test1'"
                ).fetchone()
                dest = c.execute(
                    "select root from agent37 where kind='user' and tid='test3'"
                ).fetchone()[0]
                c.execute("insert into linked37 values(?,?,?,?)", (dest, orig, cut, "cut"))
        r = self.send(ASK, "two")
        self.assertIn("山風", r["context"])
        self.assertNotIn("海浪", r["context"])

    def test_visibility(self):
        self.send(OLD)
        self.send(NEW)
        self.send(ASK)
        with Memory(self.path) as a:
            with a.store.db as c:
                sid = json.loads(
                    c.execute(
                        "select body from agent37 where kind='scope' and tid='test2'"
                    ).fetchone()[0]
                )["sid"]
                c.execute("UPDATE visibility SET active=0 WHERE sid=?", (sid,))
            self.assertNotIn("海浪", explain(a.call("choices")))
        self.assertEqual(self.send(ASK, "new")["state"], "unavailable")

    def test_pause_and_omit(self):
        self.send(OLD)
        self.send(NEW + "不用記。")
        self.assertIn("山風", self.send(ASK)["context"])
        for name in ["context-paused", "passive-paused"]:
            flag = self.data / name
            flag.touch()
            self.assertFalse(self.send(ASK))
            flag.unlink()


class FileTests(unittest.TestCase):
    def setUp(self):
        box = tempfile.TemporaryDirectory()
        self.addCleanup(box.cleanup)
        self.dest = Path(box.name) / "出貨單.csv"
        self.binding = decide(BOOK, [(1, ROW)])["contract"]
        self.text = ",".join(self.binding["values"]) + "\n"

    def test_no_pass_without_bytes(self):
        args = dict(zip(self.binding["fields"], self.binding["values"]))
        self.assertEqual(inspect_delivery(self.binding, arguments=args)["state"], "unverified")
        self.assertEqual(inspect_delivery(self.binding, path=self.dest)["state"], "unverified")
        args["path"] = "出貨單.csv"
        self.assertEqual(inspect_delivery(self.binding, arguments=args)["fields"], ["path"])

    def test_reread(self):
        self.dest.write_bytes(self.text.replace("\n", "\r\n").encode("utf-8-sig"))
        first = inspect_delivery(self.binding, self.dest, self.text)
        self.assertEqual(first["state"], "verified")
        self.dest.write_bytes(b"other,5,012345678912\n")
        second = inspect_delivery(self.binding, self.dest, self.text)
        self.assertEqual(second["fields"], ["changed_since_write"])
        self.assertNotEqual(first["sha256"], second["sha256"])

    def test_malformed(self):
        for raw in [b"\xff", b"", b'"xyz', b"1,2\n", (self.text * 2).encode(), b"x" * 524289]:
            self.dest.write_bytes(raw)
            self.assertNotEqual(inspect_delivery(self.binding, self.dest)["state"], "verified")
