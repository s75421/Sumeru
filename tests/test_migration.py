"""Compatibility with a synthetic early library. No legacy runtime is installed."""

import hashlib
import json
import sqlite3
import tempfile
import unittest
import zlib
from contextlib import closing
from pathlib import Path

from sumeru import Memory
from sumeru.vault.models import E5_VERSION


class MigrationTests(unittest.TestCase):
    def test_import_and_replay_a_legacy_vector(self):
        text = "藍色箱子交給小禾。"
        digest = hashlib.sha256(text.encode()).hexdigest()
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            data = root / "data"
            (data / "raw").mkdir(parents=True)
            (data / "raw/item").write_bytes(zlib.compress(text.encode()))
            with closing(sqlite3.connect(data / "sumeru.sqlite3")) as c, c:
                c.executescript("""
                    CREATE TABLE raw_objects(sha256, raw_relpath);
                    CREATE TABLE documents(id, raw_sha256, transform_version, source_key, is_current, text_content, source, fetched_at, supersedes_id, title);
                    CREATE TABLE chunks(id, doc_id, ordinal, char_start, char_end, text_content);
                """)
                c.execute("INSERT INTO raw_objects VALUES(?, 'raw/item')", (digest,))
                c.execute(
                    "INSERT INTO documents VALUES(1,?,'t1','u1',1,?,'Sheet',1000000000,NULL,'Archive')",
                    (digest, text),
                )
                c.execute("INSERT INTO chunks VALUES(4,1,0,0,?,?)", (len(text), text))
            (root / "standalone").mkdir()
            key = hashlib.sha256(
                json.dumps([4, 1, digest, "Sheet", text], ensure_ascii=False).encode()
            ).hexdigest()
            blob = bytes(4 * 384)
            checksum = hashlib.sha256(E5_VERSION.encode() + key.encode() + blob).hexdigest()
            with closing(sqlite3.connect(root / "standalone/vectors.sqlite3")) as c, c:
                c.execute("CREATE TABLE vec(version,k,data,h)")
                c.execute("INSERT INTO vec VALUES(?,?,?,?)", (E5_VERSION, key, blob, checksum))
            with Memory(root=root) as memory:
                first = memory.call("sync")
                self.assertEqual((first["new"], first["vector"]), (1, 1))
                self.assertEqual(memory.call("sync")["existing"], 1)
                found = memory.call("search", query="箱子", project="舊文件庫", semantic=False)
                self.assertEqual(found["hits"][0]["excerpt"], text)
                self.assertTrue(memory.call("status", deep=True)["ok"])
