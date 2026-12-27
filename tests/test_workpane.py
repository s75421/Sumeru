"""CSV savepoints on disk, without a display, live vault or Hermes."""

import csv
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sumeru.workpane import MAX_BYTES, MAX_ROWS, handover, read_sheet, save_or_restore


class DesktopSavepoints(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        env = patch.dict(os.environ, {"SUMERU_HOME": str(self.home)})
        env.start()
        self.addCleanup(env.stop)
        self.path = self.home / "備料表.csv"
        self.db = self.home / "standalone" / "workmarks.sqlite3"
        self.headers = ["工件", "寄件日", "附註"]
        self.rows = [
            ["A-01", "星期三", '左邊,「原件」\n待"核對"'],
            ["A-010", "星期三", "右邊"],
            ["A-02", "", "另案"],
        ]

    def sheet(self, rows=None, headers=None):
        with self.path.open("w", encoding="utf-8-sig", newline="") as f:
            writer = csv.writer(f, lineterminator="\n")
            writer.writerow(headers or self.headers)
            writer.writerows(self.rows if rows is None else rows)
        return read_sheet(self.path)

    def test_changed_since_selection_not_since_last_read(self):
        snapshot = self.sheet()
        save_or_restore(snapshot, "工件", "寄件日", selected=["A-01", "A-010"])
        self.rows[0][1] = "星期四"
        self.rows[1][1] = ""
        for _ in range(2):
            current, result = save_or_restore(self.sheet(), "工件", "寄件日")
            self.assertEqual(result["changes"]["A-01"]["saved"], "星期三")
            self.assertEqual(result["changes"]["A-01"]["now"], "星期四")
            self.assertEqual(result["changes"]["A-010"]["state"], "unknown")
            self.assertIn("與存檔不同", handover(current, "工件", result))
        self.rows[0][1] = "星期三"
        _, result = save_or_restore(self.sheet(), "工件", "寄件日")
        self.assertNotIn("A-01", result["changes"])

    def test_reopen_restore_after_row_and_column_reorder(self):
        original = self.sheet()
        raw = self.path.read_bytes()
        self.assertFalse(self.db.exists())
        _, saved = save_or_restore(original, "工件", "寄件日", selected=["A-01"])
        self.assertTrue(self.db.is_file())
        self.assertEqual(self.path.read_bytes(), raw)
        reordered = self.sheet([row[::-1] for row in self.rows[::-1]], self.headers[::-1])
        raw = self.path.read_bytes()
        actual, result = save_or_restore(reordered, "工件", "附註")
        self.assertEqual(self.path.read_bytes(), raw)
        self.assertEqual((result["state"], result["value"]), ("selected", self.rows[0][2]))
        self.assertEqual(saved["candidates"][0]["event"], result["candidates"][0]["event"])
        text = handover(actual, "工件", result)
        self.assertIn("A-01", text)
        self.assertNotIn("A-010", text)
        self.assertNotIn(str(self.home), text)
        self.assertNotIn("右邊", text)

    def test_common_alternatives_and_missing_cells(self):
        sheet = self.sheet()
        _, both = save_or_restore(sheet, "工件", "寄件日", selected=["A-01", "A-010"])
        self.assertEqual((both["state"], both["value"]), ("common", "星期三"))
        self.assertEqual(len(both["candidates"]), 2)
        _, diff = save_or_restore(sheet, "工件", "附註")
        self.assertEqual((diff["state"], diff["value"]), ("alternatives", None))
        self.assertIn("右邊", handover(sheet, "工件", diff))
        _, empty = save_or_restore(sheet, "工件", "寄件日", selected=["A-02", "A-010"])
        self.assertEqual((empty["state"], empty["value"]), ("alternatives", None))
        self.assertIn("空白", handover(sheet, "工件", empty))

    def test_stale_deleted_recreated_and_new_confirmation(self):
        original = self.sheet()
        save_or_restore(original, "工件", "寄件日", selected=["A-01"])
        self.sheet([["A-01", "星期四", "新備註"]])
        with self.assertRaises(ValueError):
            save_or_restore(original, "工件", "寄件日", selected=["A-01"])
        for rows, state in [
            ([["A-01", "星期四", "新備註"]], "stale"),
            ([], "deleted"),
            (self.rows, "stale"),
        ]:
            self.sheet(rows)
            _, res = save_or_restore(original, "工件", "寄件日")
            self.assertEqual(res["state"], "stale")
            self.assertEqual(res["candidates"][0]["state"], state)
            self.assertIsNone(res["value"])
        _, res = save_or_restore(self.sheet(), "工件", "寄件日", selected=["A-01"])
        self.assertEqual(res["state"], "selected")

    def test_scope_is_path_and_column_and_invalid_files_do_not_replace_selection(self):
        first = self.sheet()
        save_or_restore(first, "工件", "寄件日", selected=["A-01"])
        _, other_column = save_or_restore(first, "附註", "寄件日")
        self.assertEqual(other_column["state"], "empty")
        path = self.path
        self.path = self.home / "另一份.csv"
        _, elsewhere = save_or_restore(self.sheet(), "工件", "寄件日")
        self.assertEqual(elsewhere["state"], "empty")
        self.path = path
        for bad in (
            ["A-01", "星期四", "重複"],
            [" ", "星期四", "空白"],
            ["長" * 200, "星期一", "長"],
        ):
            with self.assertRaises(ValueError):
                save_or_restore(self.sheet([*self.rows, bad]), "工件", "寄件日")
        _, ok = save_or_restore(self.sheet(), "工件", "寄件日")
        self.assertEqual(ok["value"], "星期三")

    def test_limits_and_invalid_structure(self):
        for data in (
            b"a,a\n1,2\n",
            b"one\n",
            b"a,b\n1\n",
            b"bad\xff",
            b"a,b\n\x00,b\n",
            b"x" * (MAX_BYTES + 1),
            b"a,b\n" + b"1,2\n" * (MAX_ROWS + 1),
        ):
            self.path.write_bytes(data)
            with self.assertRaises(ValueError):
                read_sheet(self.path)
        ids = [f"T-{i}" for i in range(33)]
        many = self.sheet([[key, "星期二", "字" * 90] for key in ids])
        with self.assertRaises(ValueError):
            save_or_restore(many, "工件", "寄件日", selected=ids)
        _, report = save_or_restore(many, "工件", "附註", selected=ids[:32])
        text = handover(many, "工件", report)
        self.assertLess(len(text), 1700)
        self.assertIn("未列出", text)

    def test_oversize_write_rolls_back(self):
        initial = self.sheet()
        save_or_restore(initial, "工件", "寄件日", selected=["A-01"])
        changed = self.sheet([["A-01", "星期四", "變更"], ["A-02", "星期三", "字" * 6000]])
        with self.assertRaises(ValueError):
            save_or_restore(changed, "工件", "寄件日", selected=["A-01", "A-02"])
        _, restored = save_or_restore(self.sheet(), "工件", "寄件日")
        self.assertEqual(restored["state"], "selected")
        self.assertEqual(restored["value"], "星期三")
