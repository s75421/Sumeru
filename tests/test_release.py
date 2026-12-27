"""The source archive should never silently pick up an unrelated working file."""

import re
import runpy
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

TOOLS = runpy.run_path(str(Path(__file__).resolve().parents[1] / "tools/release.py"))


class ReleaseTests(unittest.TestCase):
    def test_synthetic_paths_and_secret_shapes(self):
        inspect = TOOLS["inspect_text"]
        for sample in ["Z" + ":/Demo/data", "/" + "home" + "/tester/test", "sk" + "-" + "9" * 32]:
            with self.assertRaises(ValueError):
                inspect("test.py", sample.encode())
        inspect("test.py", re.compile(r"\d\d:\d\d:\d\d").pattern.encode())

    def test_only_declared_files_and_stable_bytes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "other.sqlite3").write_bytes(b"excluded")
            archives = [root / "one.zip", root / "two.zip"]
            for path in archives:
                TOOLS["archive"](path, {"README.md": b"example\n"})
                with ZipFile(path) as z:
                    self.assertEqual(z.namelist(), ["Sumeru/README.md"])
            self.assertEqual(archives[0].read_bytes(), archives[1].read_bytes())
