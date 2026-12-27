import json
import tempfile
import unittest
from pathlib import Path

from sumeru.bridge import main
from sumeru.work import execute_request


class Work(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.home = Path(t.name)
        self.i = 0

    def event(self, session, text="", kind="user", **kw):
        self.i += 1
        event = dict(session=session, turn=str(self.i), kind=kind, text=text, **kw)
        if kind == "tool37":
            event.update(call=f"call-{self.i}", sha="a" * 64)
        result = main(
            dict(
                data=self.home,
                owner="cli-" + "a" * 24,
                **{"event" if kind == "user" else "timeline": event},
            )
        )
        self.assertNotIn("continuity_error", result)
        return result

    def test_trace(self):
        def run(op, **kwargs):
            return execute_request(
                self.home / "trail.db", {"actor": "u", "workspace": "sku", "op": op, **kwargs}
            )

        base = run(
            "record",
            object_id="order",
            stage="input",
            source="line1",
            version="1",
            required={"qty": 3, "colour": "blue"},
        )["id"]
        n = run(
            "record",
            object_id="carton",
            stage="ship",
            source="manifest",
            version="2",
            inputs=[base],
            uses={str(base): ["qty"]},
            receipts={"qty": ["missing", "inspection"]},
        )["id"]
        r = run("audit", node=n, against=base)
        self.assertIn("colour", r["untracked"])
        self.assertEqual(r["pins"]["qty"]["first_missing"], n)
        self.assertEqual(run("impact", node=base)["nodes"], [n])
        with self.assertRaises(ValueError):
            run("__exit__")

    def test_pairs(self):
        def run(op, **kwargs):
            return execute_request(
                self.home / "pairs.db",
                dict(actor="u", workspace="a", model="m", reviewer="r", op=op, **kwargs),
            )

        run(
            "pair",
            name="1",
            task="a",
            context="mail",
            intervention="shorter",
            before=dict(input="i", output="a", ok=True),
            after=dict(input="i", output="b", ok=False),
            source="tests",
        )
        self.assertEqual(run("report", context="mail", intervention="shorter")["hurt"], 1)

    def test_status(self):
        self.event("seed", "幫我把這批轉檔")
        self.event(
            "seed",
            kind="tool37",
            tool="convert_batch",
            args={"action": "start"},
            raw={"job_id": "export-199", "state": "running"},
        )
        self.event("new", kind="compact", old="seed", reason="test")
        r = self.event("new", "我這個跑到哪了？")
        self.assertEqual(r["resume"]["過去工單"][0]["ref"], "export-199")
        self.assertNotIn("decision", r)
        self.assertNotIn("export-199", str(self.event("other", "我這個跑到哪了？")))
        self.event(
            "new",
            kind="tool37",
            tool="convert_batch",
            args={"action": "start"},
            raw={"job_id": "export-200", "state": "running"},
        )
        self.assertNotIn("export-19", str(self.event("new", "工單進度怎樣了？")))

    def test_no_old_ticket_for_location_or_negated_queries(self):
        self.event("a", "幫我跑轉檔")
        self.event(
            "a",
            kind="tool37",
            tool="batch",
            args={},
            raw={"job_id": "unused-10", "state": "running"},
        )
        self.event("b", kind="compact", old="a")
        for q in ("明天要到哪裡集合？", "不要查工單，進度欄的顏色是什麼？", "另一個專案做到哪？"):
            self.assertNotIn("unused-10", str(self.event("b", q)))

    def test_unlabelled_changes(self):
        for t in ["釘住裝訂方式：膠裝", "更正：要線裝", "紙色：白", "圖說：彩色", "打樣：星期五"]:
            self.event("p", "【印務訂單】" + t)
        ctx = self.event("q", "【印務訂單】之前裝訂方式是什麼？")["decision"]["context"]
        self.assertIn("線裝", ctx)

    def test_bound_lanes(self):
        for s in [
            "釘住「展架顏色」：靛青",
            "尺寸：小",
            "樣式：古典",
            "場地：一樓",
            "成本：低",
            "展架顏色：改成湖綠",
        ]:
            self.event("a", "【策展檔案】" + s)
        r = self.event("b", "【策展檔案】我之前說展架顏色用啥？")["decision"]
        self.assertIn("湖綠", r["context"])
        self.assertIn("靛青", r["context"])
        self.assertNotIn("場地", r["context"])
        self.assertTrue(r["focus"]["declared"])
        self.assertNotIn("湖綠", json.dumps(r["focus"], ensure_ascii=False))
        self.event("b", "【策展檔案】昨天我決定全部暫停")
        self.event("b", "【策展檔案】全部都還沒定")
        self.assertNotIn("focus", self.event("c", "【策展檔案】展架顏色用啥？").get("decision", {}))

    def test_opt_in_and_revoke(self):
        self.event("seed", "先幫我記住，GX-802 使用絨布。只回好。")
        self.assertIn("絨布", self.event("q", "GX-802 上次用啥？")["decision"]["context"])
        for q in (
            "GX-80 上次用啥？",
            "【外展項目】GX-802 上次用啥？",
            "GX-802 和 GX-900 上次用啥？",
        ):
            self.assertNotIn("絨布", str(self.event("other", q)))
        self.event("seed", "GX-802 改成紙板，之前的取消。")
        self.assertNotIn("絨布", str(self.event("later", "GX-802 之前確認用什麼？")))

    def test_consent_and_scope(self):
        self.event("one", "XT-4122 已經選緋紅。")
        self.assertNotIn("緋紅", str(self.event("two", "XT-4122 上次是什麼？")))
        self.event("one", "幫我記住 XT-7742 叫水瓶座。")
        self.assertNotIn("水瓶座", str(self.event("two", "XT-7742 之前叫啥？", no_cross=True)))
        self.event("one", "更正，剛剛取消。")
        self.assertNotIn("水瓶座", str(self.event("three", "XT-7742 之前叫啥？")))

    def test_index_is_only_a_hint(self):
        import sqlite3

        self.event("one", "這張 FD-2329 是一條小魚，記住。")
        with sqlite3.connect(self.home / "passive" / ("cli-" + "a" * 24 + ".sqlite3")) as con:
            con.execute("UPDATE agent37 SET model='unexpected' WHERE kind='user'")
        con.close()
        self.assertNotIn("小魚", str(self.event("two", "FD-2329 上次說什麼？")))

    def test_remember_versus_wait(self):
        from sumeru.context.reminders import requested_reminder

        self.assertTrue(requested_reminder("請記住 XY-900 做藍色，先不用操作。"))
        self.assertFalse(requested_reminder("不要幫我記住 XY-900 做藍色。"))
        self.assertFalse(requested_reminder("請記住 XY-900，等等，不要保存。"))
        self.assertFalse(requested_reminder("這是範例「請記住 XY-900」。"))
        self.assertFalse(requested_reminder("請記住 XY-900，不要帶到下次。"))
