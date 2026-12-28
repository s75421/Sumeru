import json
import tempfile
import unittest
from pathlib import Path

from sumeru5 import Journal, work
from sumeru5.cli import execute, wire
from sumeru5.observer import private


def ev(k, text, role="user", **kwargs):
    return dict(key=k, text=text, kind=role, turn=kwargs.pop("turn", "day"), **kwargs)


class TestJournal(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name
        self.j = Journal(self.root, "p")
        self.addCleanup(self.j.db.close)

    def test_groups(self):
        cases = json.loads((Path(__file__).resolve().parent / "audit_cases.json").read_bytes())
        self.assertEqual(sum(len(c["queries"]) for c in cases), 45)
        for case in cases:
            with self.subTest(case=case["name"]):
                with Journal(self.root, case["name"]) as j:
                    ids = j.append("one", case["events"])
                    self.assertEqual(ids, j.append("one", case["events"]))
                    snap = j.freeze()
                with Journal(self.root, case["name"]) as j:
                    for cycle in range(2):
                        if cycle:
                            j.rebuild()
                        for task in case["queries"]:
                            hits = j.lookup(task["q"], limit=50, history=True, at=snap)
                            keys = {x["key"] for x in hits}
                            self.assertEqual(set(task["expected"]), keys)
                            self.assertFalse(keys.intersection(task["forbidden"]))
                            for h in hits:
                                start, end = h["chars"]
                                self.assertEqual(
                                    j.trace(h["sid"], at=snap)["text"][start:end], h["excerpt"]
                                )

    def test_dedupe_conflict_tombstone(self):
        j = self.j
        a, b = j.append("one", [ev("a", "雪青"), ev("b", "雪青")])
        self.assertNotEqual(a, b)
        self.assertEqual(j.stats()["originals"], 1)
        with self.assertRaises(ValueError):
            j.append("one", [ev("c", "新案件"), ev("b", "替換")])
        self.assertFalse(j.lookup("新案件"))
        j.forget(a)
        self.assertEqual(j.append("one", [ev("a", "雪青")]), [None])
        self.assertEqual(j.trace(b)["text"], "雪青")
        j.forget(b)
        j.rebuild()
        self.assertEqual(j.stats()["originals"], 0)
        self.assertFalse(j.lookup("雪青", history=True))

    def test_versions_and_withdrawal(self):
        j = self.j
        a = j.append("one", [ev("a", "淺藍", "note", topic="松香")])[0]
        snap = j.freeze()
        b = j.append("one", [ev("b", "淡紫", "note", topic="松香")])[0]
        now = j.freeze()
        self.assertEqual(j.lookup("請問松香那題怎樣了")[0]["sid"], b)
        self.assertEqual(j.lookup("松香", at=snap)[0]["sid"], a)
        j.forget(b)
        self.assertFalse(j.lookup("松香", at=now))
        self.assertEqual(j.lookup("松香", history=True)[0]["sid"], a)
        self.assertEqual(j.lookup("松香", at=snap)[0]["sid"], a)

    def test_project_and_continuation(self):
        j = self.j
        a, b = j.append("one", [ev("a", "窄口瓶"), ev("b", "赤陶碎片", "assistant")])
        with Journal(self.root, "q") as other:
            other.append("two", [ev("c", "窄口瓶")])
            with self.assertRaises(LookupError):
                other.trace(a)
            with self.assertRaises(ValueError):
                other.lookup("窄口瓶", at=j.freeze())
        for refs in ([], [a, b], [b]):
            self.assertEqual(j.lookup("", intent="continue", refs=refs, role="user"), [])
        self.assertEqual(j.lookup("", intent="continue", refs=[a])[0]["sid"], a)
        for intent in ("no_store", "edit", "skip", "unrelated", "no_recall"):
            self.assertFalse(j.lookup("窄口瓶", intent=intent))

    def test_exact_speaker_quote(self):
        j = self.j
        a = j.append("one", [ev("a", "沿河左轉。")])[0]
        x = j.trace(a)
        for role, q, expected in [
            ("assistant", "左轉", False),
            ("user", "右轉", False),
            ("user", "左轉", True),
        ]:
            self.assertEqual(
                work.cite(j, a, x["sha256"], 2, 4, q, role=role, at=j.freeze())["ok"], expected
            )

    def test_dormancy(self):
        j = self.j
        a = j.append("one", [ev("a", "保留紅盒")])[0]
        snap = j.freeze()
        b = work.decision(j, a, "改用藍盒", session="x", key="rev1")
        self.assertFalse(j.lookup("紅盒"))
        self.assertEqual(j.lookup("藍盒")[0]["supersedes"], a)
        self.assertEqual(j.lookup("紅盒", at=snap)[0]["sid"], a)
        work.decision(j, b, "已交付", session="x", key="rev2", kind="close")
        self.assertFalse(j.lookup("藍盒"))
        self.assertEqual(j.trace(a)["text"], "保留紅盒")

    def test_episode_and_calls(self):
        j = self.j
        ids = j.append(
            "one",
            [
                ev("a", "我先佔用顯示器"),
                ev("b", "", "tool_call", tool="display", call="a"),
                ev("c", "", "tool_result", tool="display", call="a"),
                ev("d", "怎麼還有游標"),
                ev("e", "", "tool_call", tool="display", call="b"),
                ev("f", "", "tool_result", tool="display", call="b"),
                ev("g", "這才對，操作要收尾"),
                ev("h", "換個案子", turn="tomorrow"),
            ],
        )
        self.assertEqual(len(j.related("display")), 2)
        self.assertEqual([r["sid"] for r in j.call_chain(ids[4])], ids[4:6])
        self.assertEqual([r["sid"] for r in j.episode(ids[6])], ids[:-1])
        self.assertEqual(j.neighbours(ids[6])["next"]["sid"], ids[-1])
        self.assertEqual(j.followups(ids[3])[0]["sid"], ids[6])
        self.assertFalse(work.interventions(j, "printer"))
        self.assertFalse(work.interventions(j, "display", session="one", turn="day"))
        tip = work.interventions(j, "display", session="two", turn="new")[0]
        self.assertEqual(tip["response"], ids[6])
        self.assertFalse(tip["eligible_for_automatic_action"])

    def test_scoped_receipts(self):
        j = self.j
        keys = dict(version="r3", scope="replay", run="test", metric="incidents", unit="cases")
        other = dict(keys, scope="entire")
        text = json.dumps([dict(keys, value=3), dict(other, value=None, status="not_run")])
        a, b = j.append(
            "one",
            [
                ev("a", text, "observation", coverage="full"),
                ev("b", text, "assistant", coverage="text"),
            ],
        )
        payload = dict(ids=[str(a)], requests=[keys, other])
        rows = wire(execute(j, "project", payload))["rows"]
        self.assertTrue(execute(j, "check", dict(payload, claims=rows))["check"]["ok"])
        self.assertEqual(rows[1]["status"], "not_run")
        rows[1]["value"] = 3
        self.assertFalse(execute(j, "check", dict(payload, claims=rows))["check"]["ok"])
        with self.assertRaises(ValueError):
            execute(j, "project", dict(payload, ids=[b]))

    def test_hints_are_not_quotes(self):
        j = self.j
        j.append("x", [ev("a", "瓶口沿開了一道裂紋"), ev("b", "甲七和赤陶碎片")])
        self.assertFalse(j.lookup("瓶沿"))
        self.assertEqual(j.clues("瓶沿")[0]["matched"], ["瓶口沿"])
        self.assertEqual(j.clues("新赤陶")[0]["matched"], ["赤陶"])
        self.assertFalse(j.clues("甲71"))
        self.assertFalse(j.clues("赤陶", exclude=("x", "day")))
        self.assertFalse(private("別弄混，窄口瓶是雪青"))
        self.assertFalse(private("不是紅色，是雪青"))

    def test_integrity(self):
        j = self.j
        a = j.append("x", [ev("a", "憑證編號")])[0]
        with j.db:
            j.db.execute("UPDATE event SET meta=replace(meta,'user','assistant')")
        with self.assertRaises(ValueError):
            j.trace(a)
