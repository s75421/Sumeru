"""Conversation tests with deterministic answers and a real temporary ledger."""

import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from sumeru.bridge import main
from sumeru.context.decision import decide
from sumeru.context.feedback import observe

TAG = "【夜班分工】"
Q = "A-10 到底誰接？"
FIRST = "A-10 交給小周接。"
NEXT = "還是給小傅接好了，小周要休假。"


def check(q, *items):
    return decide(TAG + q, [(i, TAG + text) for i, text in enumerate(items, 1)]) or {}


class Reading(unittest.TestCase):
    def test_subject(self):
        record = check(Q, FIRST, NEXT)
        self.assertEqual(record["reading"]["value"], "小傅")
        self.assertEqual(record["refs"], [1, 2])
        self.assertEqual(record["audit"][0]["effect"], "antecedent")
        self.assertNotIn("小周", record["context"])
        for bad in ["A-101 的負責人是小金。", "A-11 交給小范。"]:
            self.assertNotIn("小傅", check(Q, FIRST, bad, NEXT).get("context", ""))

    def test_output_policy_does_not_withdraw(self):
        rule = "找不到寫「不詳」，若已撤回填「撤回」。"
        self.assertEqual(check(Q + rule, FIRST)["reading"]["value"], "小周")
        self.assertEqual(check(Q, FIRST, rule)["reading"]["value"], "小周")
        self.assertFalse(
            check(Q, FIRST, "我撤回，如果取消填「撤回」。").get("reading", {}).get("value")
            == "小周"
        )
        self.assertEqual(check(Q, FIRST, "A-10 撤回。" + rule)["state"], "cancel")

    def test_time(self):
        self.assertEqual(check("更改前 A-10 交給誰？", FIRST, NEXT)["reading"]["value"], "小周")
        self.assertEqual(check("更正前 A-10 交給誰？", FIRST)["state"], "no_prior")
        self.assertEqual(
            check("最早 A-10 交給誰？", FIRST, NEXT, "A-10 撤回。")["reading"]["value"], "小周"
        )
        self.assertEqual(check(Q, FIRST, NEXT, "A-10 撤回。")["state"], "cancel")

    def test_scope(self):
        for bad in [
            "A-10 的負責人是周周。",
            "A-10 可能改成周周。",
            "A-10 不要改成周周。",
            "A-10 的負責人改成你。",
            "只是舉例。A-10 改成周周。",
            "A-10 改成阿山跟小雨。",
            "A-10 的負責人改為周周，改成小雨。",
            "有人說 A-10 改成林林。",
        ]:
            with self.subTest(bad=bad):
                self.assertFalse(check(Q, FIRST, bad).get("reading"))
        self.assertEqual(check(Q, FIRST, "A-10 的聯絡人改成林林。")["reading"]["value"], "小周")
        self.assertFalse(check("到底誰接？", FIRST, "A-11 交給小柯。").get("reading"))

    def test_non_person(self):
        for question, fact, value in [
            ("S-37 幾點集合？", "S-37 的集合時間是14:32。", "14:32"),
            ("S-37 在哪裡碰頭？", "S-37 在捷運站碰頭。", "捷運站"),
            ("S-37 能花多少？", "S-37 的預算是120元。", "120元"),
            ("S-37 哪天交貨？", "S-37 的交貨日期是5月2日。", "5月2日"),
        ]:
            with self.subTest(question=question):
                self.assertEqual(check(question, fact)["reading"]["value"], value)

    def test_exact_is_not_mention(self):
        self.assertEqual(observe("王", "不是王，是張"), "mentioned")
        self.assertEqual(observe("王", "王。"), "exact")
        self.assertEqual(observe("王", "不確定"), "abstained")
        self.assertEqual(observe("王", "張"), "different")


class Ledger(unittest.TestCase):
    def setUp(self):
        f = tempfile.TemporaryDirectory()
        self.addCleanup(f.cleanup)
        self.data = Path(f.name)
        self.owner = "cli-" + "b" * 24
        self.next = 0
        self.path = self.data / "passive" / (self.owner + ".sqlite3")

    def send(self, text, sid="one"):
        self.next += 1
        self.turn = f"turn{self.next}"
        self.sid = sid
        res = main(
            dict(
                data=self.data,
                owner=self.owner,
                event=dict(kind="user", text=text, model="example", turn=self.turn, session=sid),
            )
        )
        return res.get("decision") or {}

    def observed(self, record, answer="我不知道"):
        return main(
            dict(
                data=self.data,
                owner=self.owner,
                observe_use=dict(
                    reading=record["reading"], answer=answer, turn=self.turn, session=self.sid
                ),
            )
        )

    def test_echo_is_not_automatic(self):
        self.send(TAG + FIRST)
        self.send(TAG + NEXT)
        record = self.send(TAG + Q, "two")
        r = self.observed(record)
        self.assertEqual(r["use"], "abstained")
        self.assertIn("小傅", r["note"])
        with closing(sqlite3.connect(self.path)) as db:
            raw = db.execute("SELECT report FROM choice42 WHERE tid=?", (self.turn,)).fetchone()[0]
            self.assertEqual(json.loads(raw)["use"], "abstained")
            self.assertNotIn("我不知道", raw)
            self.assertNotIn("小傅", raw)
        strict = self.send(TAG + Q + "只回名字。", "three")
        self.assertEqual(self.observed(strict), dict(use="abstained"))
        self.assertEqual(self.observed(strict, "小傅"), dict(use="exact"))
        strict["reading"]["value"] = "張張"
        self.assertEqual(self.observed(strict), dict(use="changed"))

    def test_no_project(self):
        self.send(FIRST)
        self.assertFalse(self.send(Q, "two").get("reading"))
        self.assertEqual(self.send(Q)["reading"]["value"], "小周")

    def test_recheck(self):
        self.send(TAG + FIRST)
        r = self.send(TAG + Q)
        self.send(TAG + NEXT)
        self.turn = "turn2"
        self.assertEqual(self.observed(r), dict(use="changed"))
