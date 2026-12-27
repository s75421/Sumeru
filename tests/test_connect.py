"""Profile transactions use disposable homes. The release also tests a real host."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sumeru import connect as c


class Connections(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        # Windows runners may provide an 8.3 alias for TEMP. Compare the
        # same canonical paths as the profile discovery and detach code.
        root = Path(temp.name).resolve()
        self.home = root / "Hermes 測試"
        self.home.mkdir()
        self.cfg = self.home / "config.yaml"
        self.initial = b"# keep the exact bytes\r\nplugins: {}\r\n"
        self.cfg.write_bytes(self.initial)
        self.plugin = self.home / "plugins" / c.NAME
        self.python = root / "python.exe"
        self.python.touch()
        self.link = self.home / c.LINK
        self.vault = root / "vault"
        self.source = Path(__file__).resolve().parents[1] / "integrations" / "hermes" / c.NAME
        self.enterContext(
            patch.dict(os.environ, HERMES_HOME=str(self.home), SUMERU_HOME=str(self.vault))
        )
        self.enterContext(patch.object(c, "source", return_value=self.source))
        self.verify = self.enterContext(patch.object(c, "verify", return_value="OK"))
        self.update = self.enterContext(
            patch.object(c, "config_update", return_value=b"plugins: {enabled: [sumeru-recall]}\n")
        )

    def test_discovery_and_profile(self):
        second = self.home / "profiles" / "other"
        second.mkdir(parents=True)
        (second / "config.yaml").touch()
        self.assertEqual(c.candidates()[:2], [self.home, second])
        self.assertFalse(self.link.exists())

    def test_connect_repeat_and_remove(self):
        c.connect(self.home, self.python)
        self.assertEqual(c.connect(self.home, self.python), "OK")
        self.update.assert_called_once()
        self.assertTrue((self.plugin / "sdk.py").exists())
        self.assertTrue(self.link.exists())
        c.disconnect(self.home)
        self.assertFalse(self.plugin.exists())
        self.assertFalse(self.link.exists())
        self.assertEqual(self.cfg.read_bytes(), self.initial)

    def test_restore_after_rejected_probe(self):
        self.plugin.mkdir(parents=True)
        old = self.plugin / "original"
        old.write_bytes(b"hello")
        with self.assertRaises(FileExistsError):
            c.connect(self.home, self.python)
        self.verify.side_effect = RuntimeError("no tool")
        with self.assertRaises(RuntimeError):
            c.connect(self.home, self.python, True)
        self.assertEqual(old.read_bytes(), b"hello")
        self.assertEqual(self.cfg.read_bytes(), self.initial)
        self.assertFalse(self.link.exists())
        self.assertFalse(c.statefile(self.home).exists())

    def test_changed_configuration(self):
        c.connect(self.home, self.python)
        current = self.cfg.read_bytes() + b"extra: true\n"
        self.cfg.write_bytes(current)
        self.update.return_value = b"extra: true\n"
        c.disconnect(self.home)
        self.update.assert_called_with(self.home, str(self.python), self.plugin, current, False)
        self.assertEqual(self.cfg.read_bytes(), b"extra: true\n")

    def test_changed_adapter(self):
        c.connect(self.home, self.python)
        custom = self.plugin / "mine.py"
        custom.write_bytes(b"custom")
        with self.assertRaises(RuntimeError):
            c.disconnect(self.home)
        self.assertEqual(custom.read_bytes(), b"custom")

    def test_demo(self):
        try:
            from sumeru.start import demo
        except ModuleNotFoundError as err:
            if err.name in ("tkinter", "_tkinter"):
                self.skipTest("No Tk on this build")
            raise
        for lang in range(3):
            self.assertEqual([r["id"] for r in demo(lang)], [1, 2, 3])
        self.assertFalse((self.vault / "standalone" / "memory3" / "vault.sqlite3").exists())

    def test_switch_link_and_restore(self):
        c.connect(self.home, self.python)
        original = self.link.read_bytes()
        with patch.dict(os.environ, SUMERU_HOME=str(self.vault.parent / "new")):
            with self.assertRaises(RuntimeError):
                c.connect(self.home, self.python)
            self.verify.side_effect = RuntimeError("probe")
            with self.assertRaises(RuntimeError):
                c.connect(self.home, self.python, True)
            self.assertEqual(self.link.read_bytes(), original)
            self.verify.side_effect = None
            c.connect(self.home, self.python, True)
            self.assertNotEqual(self.link.read_bytes(), original)
            c.disconnect(self.home)
            self.assertEqual(self.link.read_bytes(), original)
        c.disconnect(self.home)
        self.assertEqual(self.cfg.read_bytes(), self.initial)
