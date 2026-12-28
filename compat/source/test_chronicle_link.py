"""Offline display-hint checks using synthetic text. No plugin or network needed.

Run with Python and an optional path to the handoff module as the sole argument.
"""

from __future__ import annotations

import importlib.util
import json
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

SOURCE = Path(__file__).with_name("chronicle_link.py")
if __name__ == "__main__" and len(sys.argv) == 2 and sys.argv[1].endswith(".py"):
    SOURCE = Path(sys.argv.pop()).resolve()

_spec = importlib.util.spec_from_file_location("_offline_sumeru_hint_test", SOURCE)
link = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = link
_spec.loader.exec_module(link)
PROVIDER = SOURCE.resolve().parent.parent / "chronicle" / "provider.py"
Q = "What lining was chosen?"
WORD = "This parcel uses linen."
OTHER = "This parcel uses linen. Correction: use cotton."
TEXT = "[SESSION prior @ 2026-07-01]\nuser: " + WORD + "\nassistant: OK\nUser: " + OTHER


def publish(session="open", query=Q, quote=WORD):
    link.publish(session, query, json.dumps(quote, ensure_ascii=False))


def show(session="open", query=Q, raw=TEXT):
    return link.present(PROVIDER, session, query, raw)


class HandoffTests(unittest.TestCase):
    def setUp(self):
        with link._LOCK:
            link._pending.clear()
            link._outputs.clear()

    def test_no_sumeru(self):
        self.assertEqual(show(), TEXT)

    def test_complete_match_preserves_all_words(self):
        publish()
        self.assertEqual(show(), link._MATCH + "\n" + TEXT)
        self.assertEqual(show(), TEXT)

    def test_change_kept_verbatim(self):
        publish()
        changed = TEXT.replace(WORD + "\n", OTHER + "\n")
        self.assertEqual(show(raw=changed), changed)

    def test_no_substring_or_continuation_match(self):
        for suffix in ("!", "\nChanged my mind.", " "):
            publish()
            data = TEXT.replace(WORD + "\n", WORD + suffix + "\n")
            self.assertEqual(show(raw=data), data)

    def test_only_user_lines_in_identified_session(self):
        for data in ("user: " + WORD, "[SESSION prior]\nassistant: " + WORD,
                     "[SESSION prior]\ntool: " + WORD, "[SESSION prior]\n" + WORD):
            publish()
            self.assertEqual(show(raw=data), data)

    def test_mismatch_and_profile(self):
        publish()
        self.assertEqual(show("different"), TEXT)
        self.assertEqual(show(query=Q + "?"), TEXT)
        foreign = PROVIDER.parent.parent / "another" / "chronicle" / "provider.py"
        self.assertEqual(link.present(foreign, "open", Q, TEXT), TEXT)
        self.assertTrue(show().startswith(link._MATCH))

    def test_rotation(self):
        publish()
        link.rebind("open", "next")
        self.assertEqual(show(), TEXT)
        self.assertTrue(show("next").startswith(link._MATCH))

    def test_concurrent_collision(self):
        publish()
        publish()
        self.assertEqual(show(), TEXT)
        publish()
        publish("next")
        link.rebind("open", "next")
        self.assertEqual(show("next"), TEXT)

    def test_multiple_quotes_and_empty_results(self):
        link.publish("open", Q, json.dumps(WORD) + "\n" + json.dumps(OTHER))
        self.assertEqual(show(), TEXT)
        publish()
        self.assertEqual(show(raw=""), "")
        self.assertEqual(show(), TEXT)

    def test_receipt_requires_exact_message_and_original_session(self):
        old = "Stored."
        output = "Status unknown.\n" + old
        link.record_output("prior", old, output)
        source = "[SESSION prior]\nassistant: " + output
        for changed in (source.replace("prior", "other"), source + " Again.", source[:-1]):
            publish()
            self.assertEqual(show(raw=changed), changed)
        publish()
        self.assertEqual(show(raw=source), link._PRIOR + "\n" + source)

    def test_expiry_and_clock(self):
        with patch.object(link.time, "monotonic", return_value=10):
            publish()
            link.record_output("prior", "OK", "OK\nReceipt")
        with patch.object(link.time, "monotonic", return_value=41):
            self.assertEqual(show(), TEXT)
        with patch.object(link.time, "monotonic", return_value=911):
            publish()
            data = "[SESSION prior]\nassistant: OK\nReceipt"
            self.assertEqual(show(raw=data), data)

    def test_malformed_or_large_inputs(self):
        for q in (None, "", [], "q"*65537):
            link.publish("open", q, json.dumps(WORD))
            self.assertEqual(show(query=q), TEXT)
        link.publish("open", Q, "x"*32769)
        self.assertEqual(show(), TEXT)

    def test_bounded_cache(self):
        for i in range(300):
            publish(str(i))
            link.record_output(str(i), WORD, WORD + "\nReceipt")
        self.assertLessEqual(len(link._pending), 256)
        self.assertLessEqual(len(link._outputs), 256)
        self.assertNotIn(WORD, repr(link._pending))
        self.assertNotIn(WORD, repr(link._outputs))
        self.assertEqual(show("0"), TEXT)

    def test_independent_sessions(self):
        def exercise(i):
            sid = "turn-" + str(i)
            title = f"Project {i} / 包裝材料"
            data = f"[SESSION previous-{i}]\nuser: {title}\nassistant: Stored."
            publish(sid, Q, title)
            self.assertEqual(show(sid, raw=data), link._MATCH + "\n" + data)
            self.assertEqual(show(sid, raw=data), data)
        with ThreadPoolExecutor(max_workers=8) as workers:
            list(workers.map(exercise, range(512)))


if __name__ == "__main__":
    unittest.main()
