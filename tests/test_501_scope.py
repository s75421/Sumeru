"""Synthetic work references, actor roles and source byte offsets."""

import sqlite3
import unittest

from sumeru.context import reminders, work
from sumeru.conversation import ledger, seals
from sumeru.vault.core import Store

FIRST, SECOND = "a1" * 16, "a2" * 16
REQUEST = "請接著做，等我確認再交件"


class WorkScopeTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        ledger.init(self.db)

    def say(self, turn, text, root="main", receipt=None):
        event = dict(turn=turn, text=text)
        number = ledger.push(self.db, root, event, "user", dict(text=text))
        seals.stamp(self.db, root, turn, "user", text, 0)
        reminders.index(self.db, root, turn, text, 0)
        work.link(self.db, root, event, 0)
        if receipt:
            job = dict(kind="job", version="v1", tool="export") | receipt
            ledger.push(self.db, root, event, "jobs", dict(call=turn, rows=[job]), turn)
        return number

    def ask(self, token, **options):
        event = dict(text=token + " " + REQUEST, turn="lookup", **options)
        return (work.evidence(self.db, "main", event) or {}).get("refs", [])

    def test_only_one_complete_reference_can_match(self):
        original = self.say("draft", FIRST + " " + REQUEST + "，保留原稿。", root="old")
        self.assertEqual(self.ask(FIRST), [original])
        self.assertEqual(self.ask(FIRST, no_cross=True), [])
        for token in (SECOND, FIRST[:8], FIRST + "x", FIRST + " " + SECOND):
            with self.subTest(token=token):
                self.assertEqual(self.ask(token), [])

    def test_case_preserved_receipt(self):
        ticket = "JOB-10001"
        self.say("draft", ticket + " " + REQUEST + "，保留原稿。", "old", dict(ref=ticket))
        self.say("check", "查進度", receipt=dict(ref=ticket, owner="another"))
        self.assertEqual(self.ask(ticket), [])

    def test_same_reference_different_receipt(self):
        original = self.say("draft", FIRST + " " + REQUEST + "，保留原稿。", "old", dict(ref=FIRST))
        for n, change in enumerate(
            (dict(version="v2"), dict(owner="other"), dict(tool="copy"), dict(workspace="other"))
        ):
            with self.subTest(change=change):
                self.say(f"check{n}", "查進度", receipt=dict(ref=FIRST) | change)
                self.assertEqual(self.ask(FIRST), [])
        self.say("match", "查進度", receipt=dict(ref=FIRST))
        self.assertEqual(self.ask(FIRST), [original])

    def test_named_workspace_cannot_supply_a_general_quote(self):
        self.say(
            "draft",
            FIRST + " " + REQUEST + "，保留原稿。",
            "old",
            dict(ref=FIRST, workspace="other"),
        )
        self.say("match", "查進度", receipt=dict(ref=FIRST))
        self.assertEqual(self.ask(FIRST), [])

    def test_implicit_continuation_after_switch(self):
        original = self.say("draft", REQUEST + "，保留原稿。", receipt=dict(ref=FIRST))
        self.say("status", "查進度", receipt=dict(ref=FIRST))
        self.assertEqual(self.ask(""), [original])
        self.say("switch", "改查這筆", receipt=dict(ref=SECOND))
        self.assertEqual(self.ask(""), [])


class SourceTests(unittest.TestCase):
    def test_tool_and_person_can_coexist(self):
        with Store(":memory:") as store:
            tags = store.add("負責人是小青。", kind="tool", actor="export")["tags"]
            self.assertIn("工具/export", tags)
            self.assertNotIn("人物/export", tags)
            self.assertIn("人物/小青", tags)
            self.assertIn("人物/export", store.add("測試", kind="user", actor="export")["tags"])

    def test_path_ends_before_next_clause(self):
        examples = [
            ("😀位置在../draft/表.csv，另外確認", "../draft/表.csv"),
            (r"路徑是「..\batch one\a,b」，另外確認", r"..\batch one\a,b"),
            (r"路徑：\\example\share\draft；另外確認", r"\\example\share\draft"),
            ("【草稿】檔案=/sample/output , 另外確認", "/sample/output"),
        ]
        with Store(":memory:") as store:
            for text, expected in examples:
                with self.subTest(text=text):
                    doc = store.add(
                        text, kind="user", claims=[], meta=dict(origin="hermes-passive-3.6")
                    )
                    (number,) = doc["facts"]
                    fact = store.fact(number)
                    self.assertEqual((fact["op"], fact["value"]), ("待確認", expected))
                    trace = store.trace(doc["id"], fact=number)
                    self.assertTrue(trace["L5"]["verified"])
                    start, end = trace["L5"]["raw_bytes"]
                    self.assertEqual(text.encode()[start:end].decode(), expected)
            self.assertFalse(store.add("位置在「../draft，另外確認")["facts"])
            self.assertEqual(store.add("位置是倉庫")["origin"], "declaration")
