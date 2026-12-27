import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from sumeru.workspace import Workspace


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "work.db"
        self.w = self.open()

    def open(self, actor="user", workspace="shipping"):
        w = Workspace(self.path, actor=actor, workspace=workspace)
        self.addCleanup(w.close)
        return w

    def test_reopen_and_restore_after_reordering(self):
        with self.w.batch() as w:
            original = w.put("A", version="1", fields={"日": "星期四"}, source="file-a")
            w.put("B", version="1", fields={"日": "星期三"}, source="file-b")
            picked = w.select(["A"], source="pick-1")
        self.w.close()
        w = self.open()
        w.put("B", version="1", fields={"日": "星期三"}, source="file-b")
        current = w.put("A", version="1", fields={"日": "星期四"}, source="sorted-a")
        self.assertEqual(
            w.put("A", version="1", fields={"日": "星期四"}, source="sorted-a"), current
        )
        now = w.resolve("日")
        self.assertEqual(
            (now["state"], now["value"], now["selection"]), ("selected", "星期四", picked)
        )
        self.assertEqual(now["source"], "pick-1")
        item = now["candidates"][0]
        self.assertEqual((item["id"], item["version"], item["source"]), ("A", "1", "sorted-a"))
        self.assertEqual((item["selected_source"], item["selected_event"]), ("file-a", original))
        self.assertEqual(w.resolve(at=original)["state"], "empty")
        self.assertEqual(w.resolve(at=picked)["candidates"][0]["source"], "file-a")
        w.select([], source="deselect")
        self.assertEqual(w.resolve()["state"], "empty")
        self.assertEqual(w.resolve("日", at=current)["value"], "星期四")

    def test_ambiguity_is_field_specific_and_preserves_all_evidence(self):
        w = self.w
        w.put(
            "red",
            version="r1",
            fields={"day": "Wed", "owner": "A", "n": 0, "seen": False},
            source="a",
        )
        w.put(
            "blue",
            version="b1",
            fields={"day": "Wed", "owner": "B", "n": False, "seen": False},
            source="b",
        )
        w.select(["blue", "red"], source="two")
        shared = w.resolve("day")
        self.assertEqual(shared["state"], "common")
        self.assertEqual(shared["value"], "Wed")
        self.assertEqual([x["source"] for x in shared["candidates"]], ["b", "a"])
        self.assertEqual(w.resolve()["state"], "alternatives")
        self.assertEqual(w.resolve("seen")["state"], "common")
        self.assertIs(w.resolve("seen")["value"], False)
        for field in ["n", "owner", "absent"]:
            reply = w.resolve(field)
            self.assertIsNone(reply["value"])
            self.assertEqual(reply["state"], "alternatives")
        self.assertEqual([v["value"] for v in w.resolve("owner")["candidates"]], ["B", "A"])
        w.put("blue", version="b2", fields={}, source="other")
        self.assertEqual(w.resolve("day")["state"], "stale")
        w.select(["red", "blue"], source="both")
        self.assertEqual(w.resolve("day")["state"], "alternatives")
        self.assertEqual(
            [v["state"] for v in w.resolve("day")["candidates"]], ["current", "unknown"]
        )

    def test_reused_version_cannot_resurrect_focus(self):
        w = self.w
        w.select(["x"], source="before")
        self.assertEqual(w.resolve()["candidates"][0]["state"], "missing")
        w.put("x", version="1", fields={"a": "old"}, source="old")
        self.assertEqual(w.resolve()["state"], "stale")
        start = w.select(["x"], source="focus")
        with self.assertRaises(ValueError):
            w.put("x", version="1", fields={"a": "new"}, source="bad")
        w.put("x", version="2", fields={"a": "new"}, source="new")
        self.assertEqual(w.resolve("a")["state"], "stale")
        w.put("x", version="1", fields={"a": "old"}, source="old")
        self.assertEqual(w.resolve()["state"], "stale")
        w.select(["x"], source="again")
        w.delete("x", version="1", source="removed")
        self.assertEqual(w.resolve()["candidates"][0]["state"], "deleted")
        w.put("x", version="1", fields={"a": "old"}, source="old")
        self.assertEqual(w.resolve()["state"], "stale")
        self.assertIsNone(w.resolve("a")["value"])
        self.assertEqual(w.resolve("a", at=start)["value"], "old")
        w.select(["x"], source="reselected")
        self.assertEqual(w.resolve("a")["value"], "old")

    def test_templates_rebind_only_to_the_current_single_target(self):
        w = self.w
        for label in ["A", "B"]:
            w.put(label, version=label + "1", fields={"state": "new"}, source=label)
        ref = w.remember("prep", field="state", value="ready", source="receipt-1")
        for ids in [[], ["A", "B"], ["C"]]:
            w.select(ids, source="not unique or unavailable")
            self.assertIsNone(w.propose("prep")["proposal"])
        for label in ["A", "B"]:
            w.select([label], source="point")
            count = len(w.events())
            result = w.propose("prep")
            self.assertEqual(result["template"], {"event": ref, "source": "receipt-1"})
            self.assertEqual(
                result["proposal"],
                {"id": label, "version": label + "1", "field": "state", "value": "ready"},
            )
            self.assertEqual(w.resolve("state")["value"], "new")
            self.assertEqual(len(w.events()), count)
        w.delete("B", version="B2", source="del")
        self.assertIsNone(w.propose("prep")["proposal"])
        with self.assertRaises(KeyError):
            w.propose("missing")

    def test_separate_streams_share_a_file_but_no_focus_or_templates(self):
        w = self.w
        e = w.put("x", version="r", fields={"phase": "one"}, source="first")
        w.select(["x"], source="focus")
        w.remember("phase", field="phase", value="two", source="receipt")
        for other in [self.open(actor="someone"), self.open(workspace="another")]:
            self.assertEqual(other.resolve()["state"], "empty")
            self.assertEqual(other.events(), [])
            with self.assertRaises(ValueError):
                other.resolve(at=e)
            with self.assertRaises(KeyError):
                other.propose("phase")
            other.put("x", version="r", fields={"phase": "other"}, source="second")
            other.select(["x"], source="focus")
        self.assertEqual(w.resolve("phase")["value"], "one")
        self.assertEqual(len(w.events()), 3)

    def test_batch_is_atomic_and_stream_is_paged(self):
        w = self.w
        reader = self.open()
        with self.assertRaises(RuntimeError):
            with w.batch():
                w.put("x", version="v", fields={"count": 5}, source="s")
                w.select(["x"], source="focus")
                self.assertEqual(w.resolve("count")["value"], 5)
                self.assertEqual(reader.events(), [])
                raise RuntimeError("abort")
        self.assertEqual(reader.events(), [])
        with w.batch():
            w.put("x", version="v", fields={"count": 5}, source="s")
            w.select(["x"], source="focus")
            w.delete("x", version="2", source="removed")
        page = reader.events(limit=2)
        self.assertEqual([e["data"] for e in page], [{"count": 5}, ["x"]])
        rest = reader.events(after=page[-1]["seq"])
        self.assertEqual([e["data"] for e in rest], [None])

    def test_limits_are_explicit_and_do_not_trim_or_leak_data(self):
        w = self.w
        for ids in ["id", [str(i) for i in range(33)], ["id", "id"], [""], [3]]:
            with self.assertRaises(ValueError):
                w.select(ids, source="event")
        for fields in [{"k": {}}, {"k": float("nan")}, {"k": "甲" * 6000}, {"": 1}]:
            with self.assertRaises(ValueError):
                w.put("key", version="v", fields=fields, source="event")
        for seq in [-1, True, 123]:
            with self.assertRaises(ValueError):
                w.resolve(at=seq)
        with self.assertRaises(ValueError):
            w.events(limit=101)
        self.assertEqual(w.events(), [])

    def test_unrelated_db_is_left_intact(self):
        other = self.path.with_name("other.db")
        with closing(sqlite3.connect(other)) as db:
            db.execute("CREATE TABLE example (k TEXT)")
        before = other.read_bytes()
        with self.assertRaises(ValueError):
            Workspace(other, actor="user", workspace="ws")
        self.assertEqual(other.read_bytes(), before)
