"""Compare complete, ordered context packets with the original 3.9 runtime."""

import hashlib
import json
import sqlite3
import unittest
from contextlib import closing

from scenarios import SEED, build

from sumeru.context import selection
from sumeru.conversation import continuity, ledger

EXPECTED = "4278a430b473ffd02d2611af9d443ec331c7b52cb64d6d9a0e91adb2424fd015"


def packet(question):
    with closing(sqlite3.connect(":memory:")) as conn:
        conn.row_factory = sqlite3.Row
        ledger.init(conn)
        for i, entry in enumerate(question["history"]):
            event = dict(turn=f"t{i}", project=entry["project"], model="prior")
            ledger.push(conn, "s", event, entry["role"], dict(text=entry["text"]))
        conn.commit()
        event = dict(
            kind="user",
            turn="q",
            project=question["project"],
            text=question["q"],
            model="current",
            session="s",
        )
        current = continuity.before(conn, "s", 1, event)
        return selection.refine(conn, "s", 1, event, current)


def fingerprint(rounds=40):
    digest = hashlib.sha256()
    count = 0
    for i in range(rounds):
        gap = (2, 12, 40, 80)[i % 4]
        for question, _ in build(SEED + 100 + i, gap):
            data = [question, packet(question)]
            encoded = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
            digest.update((encoded + "\n").encode("utf-8"))
            count += 1
    return count, digest.hexdigest()


class ContinuityTests(unittest.TestCase):
    def test_context_against_39(self):
        self.assertEqual(fingerprint(), (1920, EXPECTED))
