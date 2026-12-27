"""Integration checks use the separate local worker API, not a running model."""

import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from sumeru.bridge import main
from sumeru.context.decision import decide

OWNER = "cli-" + "4" * 24
TAG = "【河口測量】"


class Replay(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name)
        self.i = 0

    def call(self, session, question, *, reply="", owner=OWNER, no_cross=False):
        self.i += 1
        params = dict(session=session, turn="turn" + str(self.i), model="sample")
        extra = dict(data=self.data, owner=owner)
        result = main(
            dict(**extra, event=dict(**params, kind="user", text=question, no_cross=no_cross))
        )
        self.assertFalse(result.get("continuity_error"))
        if reply:
            main(
                dict(
                    **extra,
                    timeline=dict(
                        **params, kind="assistant", body=dict(text=reply, truncated=False)
                    ),
                )
            )
        return result.get("decision", {})

    def test_source_and_hypothesis(self):
        self.call("s", TAG + "第一條記錄是蘆葦。請只回收到。", reply="收到。")
        self.call("s", TAG + "換成芒草。請只回收到。", reply="我認為這是大樹。")
        val = self.call("n", TAG + "那片後來是啥？")
        self.assertEqual(val["state"], "replay")
        self.assertEqual(val["scope"], "cross")
        self.assertNotIn("reading", val)
        self.assertIn("蘆葦", val["context"])
        self.assertIn("芒草", val["context"])
        self.assertNotIn("大樹", val["context"])
        self.assertEqual(len(val["ack_refs"]), 1)
        with closing(sqlite3.connect(self.data / "passive" / (OWNER + ".sqlite3"))) as con:
            record = con.execute("SELECT report FROM choice42 WHERE tid='turn3'").fetchone()[0]
            self.assertEqual(json.loads(record)["refs"], val["refs"])
            self.assertNotIn("芒草", record)

    def test_scope(self):
        self.call("s", TAG + "原圖是河岸。")
        for sid, tag, owner, forbid in [
            ("t", TAG, "cli-" + "3" * 24, False),
            ("z", "【河口測量甲】", OWNER, False),
            ("q", TAG, OWNER, True),
            ("f", "", OWNER, False),
        ]:
            res = self.call(sid, tag + "那張怎麼畫的？", owner=owner, no_cross=forbid)
            self.assertNotIn("河岸", res.get("context", ""))

    def test_turn_pair_budget_and_damage(self):
        self.call("s", TAG + "編號 TT-89 免填。")
        self.assertNotIn("TT-89", self.call("t", TAG + "TT-8 那回要啥？").get("context", ""))
        with closing(sqlite3.connect(self.data / "passive" / (OWNER + ".sqlite3"))) as con, con:
            con.execute(
                "UPDATE agent37 SET body=? WHERE id=1",
                (json.dumps({"text": TAG + "有問題的原件"}),),
            )
        self.assertNotIn("有問題的原件", self.call("u", TAG + "那回要啥？").get("context", ""))
        for i in range(4):
            self.call("s", "【資料長度】" + "甲" * 300 + "。請只回收到。")
        self.assertNotEqual("replay", self.call("t", "【資料長度】還記得什麼？").get("state"))

    def test_paused_and_omitted(self):
        self.call("s", TAG + "不用存這是月亮。")
        self.assertNotIn("月亮", self.call("t", TAG + "那顆是啥？").get("context", ""))
        self.call("s", TAG + "原先是土星。")
        (self.data / "context-paused").touch()
        self.assertEqual({}, self.call("n", TAG + "那顆是啥？"))

    def test_prior_question_is_a_route_not_a_fact(self):
        for i in range(3):
            self.call("s", TAG + f"無關紀錄第{i}類。")
        self.call("s", TAG + "展示櫃擺的是琥珀。")
        pivot = self.call("t", TAG + "展示櫃的漂亮玩意是啥？", reply="明明是我瞎編的")
        self.assertIn("琥珀", pivot["context"])
        self.call("t", TAG + "展品後來換為珊瑚。")
        again = self.call("last", TAG + "漂亮玩意咧？")
        self.assertIn("珊瑚", again["context"])
        self.assertNotIn("我瞎編", again["context"])
        self.assertEqual(again["route"], "prior_question")

    def test_after_compaction(self):
        self.call("alpha", "櫃子裡收著一塊陸地模型。", reply="收到")
        self.assertNotEqual(self.call("unlinked", "那個是啥？").get("state"), "replay")
        main(
            dict(
                owner=OWNER,
                data=self.data,
                timeline=dict(session="omega", old="alpha", kind="compact", reason="test"),
            )
        )
        msg = self.call("omega", "之前那個是啥？")
        self.assertIn("陸地模型", msg["context"])

    def test_setting_operator(self):
        r = decide(TAG + "濃淡最後是哪個？", [(1, TAG + "濃淡設為中。"), (2, TAG + "濃淡改成淺。")])
        self.assertEqual(r["reading"]["value"], "淺")

    def test_target_without_id_and_mixed_sentence(self):
        self.call("s", TAG + "汽艇在3號碼頭。")
        self.call("s", TAG + "位置改到5號碼頭。這樣清楚嗎？")
        self.assertNotIn("碼頭", self.call("t", TAG + "K-772 那個在哪呀？").get("context", ""))
        res = self.call("u", TAG + "出海的那個在哪呀？")
        self.assertIn("5號碼頭", res["context"])

    def test_scope_before_limit_and_ack_cutoff(self):
        from sumeru.conversation.ledger import digest

        self.call("old", TAG + "有一艘大木船。", reply="收到")
        self.call("new", TAG + "還記得哪一艘？")
        with closing(sqlite3.connect(self.data / "passive" / (OWNER + ".sqlite3"))) as c, c:
            c.execute(
                "insert into linked37 values(?,?,?,?)", (digest("new"), digest("old"), 1, "example")
            )
            c.executemany(
                "insert into agent37(root,tid,kind,project,body) values('hidden',?,'user','河口測量','{}')",
                ((str(i),) for i in range(130)),
            )
        result = self.call("new", TAG + "出海用的是啥？", no_cross=True)
        self.assertIn("大木船", result["context"])
        self.assertEqual(result["ack_refs"], [])
