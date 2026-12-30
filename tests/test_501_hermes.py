"""Offline Hermes checks with synthetic messages and a separate Sumeru ledger."""

import hashlib
import importlib.util
import json
import os
import sqlite3
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from sumeru.context.tables import KEY
from sumeru.conversation import counterevidence as ce
from sumeru.conversation import ledger, notices, seals
from sumeru.conversation.jobs import normalize

PLUGIN = Path(__file__).resolve().parents[1] / "integrations/hermes/sumeru-recall"
TICKET = "JOB-10001"


class HermesEvidenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        name = "test_adapter_" + uuid4().hex
        spec = importlib.util.spec_from_file_location(
            name, PLUGIN / "host.py", submodule_search_locations=[str(PLUGIN)]
        )
        cls.host = importlib.util.module_from_spec(spec)

        def unload():
            for key in list(sys.modules):
                if key == name or key.startswith(name + "."):
                    sys.modules.pop(key)

        cls.addClassCleanup(unload)
        sys.modules[name] = cls.host
        with patch.dict(os.environ, SUMERU_HOME=tmp.name):
            spec.loader.exec_module(cls.host)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.profile = Path(tmp.name)
        self.messages = sqlite3.connect(self.profile / "state.db", isolation_level=None)
        self.addCleanup(self.messages.close)
        self.messages.execute("""CREATE TABLE messages(
            id INTEGER PRIMARY KEY, session_id TEXT, role TEXT, content TEXT, tool_call_id TEXT,
            tool_name TEXT, timestamp REAL, display_kind TEXT, display_metadata TEXT)""")
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        ledger.init(self.db)
        self.event = dict(turn="lookup", project="alpha", text="查 " + TICKET)
        self.say("first", "交付 " + TICKET)
        self.claim = self.say("first", "已通過", kind="assistant")
        self.packet = {KEY: [[self.claim, "助手說法未驗", "已通過"]]}

    def say(self, turn, text, kind="user", project="alpha", root="main"):
        event = dict(turn=turn, project=project)
        number = ledger.push(self.db, root, event, kind, dict(text=text))
        seals.stamp(self.db, root, turn, kind, text, 0)
        return number

    def dispatch(self, number, attempt, state="running"):
        doc = dict(plugin_id="export", ticket=TICKET, attempt=attempt, submitted=True, status=state)
        text = json.dumps(doc)
        call = f"call_{number}"
        self.messages.execute(
            "INSERT INTO messages VALUES(?, 'main', 'tool', ?, ?, 'export_tool', ?, NULL, NULL)",
            (number, text, call, number),
        )
        rows = normalize("export_tool", dict(action="start"), doc)
        body = dict(rows=rows, call=call, sha=hashlib.sha256(text.encode()).hexdigest())
        event = dict(turn=attempt, project="alpha")
        index = ledger.push(self.db, "main", event, "jobs", body, call)
        return f"{index}.0"

    def card(self, number, attempt, phase, *, plugin="export", session="main", key=None):
        attrs = dict(ticket=TICKET, attempt=attempt, phase=phase, body="unrelated text")
        card = dict(plugin_id=plugin, card_id=key or f"card_{number}", directive=dict(attrs=attrs))
        self.messages.execute(
            "INSERT INTO messages VALUES(?, ?, 'user', '', NULL, NULL, ?, 'plugin_card', ?)",
            (number, session, number, json.dumps(dict(plugin_card=card))),
        )

    def test_ambiguous_anchors(self):
        for text in ("alpha/report007.txt", "beta/ABC-1245", "19:00:00", "X-0001.dat"):
            self.assertIsNone(ce.standalone_ids(text))
        self.assertEqual(ce.standalone_ids("關於 JOB-10001 的決定"), {"job-10001"})

    def test_unicode_spaces_before_private(self):
        self.dispatch(1, "run")
        self.messages.execute(
            "INSERT INTO messages VALUES(2,'main','user','',NULL,NULL,2,NULL,NULL)"
        )
        self.card(3, "run", "failed")
        for space in ("\u2003", "\u2028", "\u202f", "\u2009", "\u3000"):
            self.messages.execute(
                "UPDATE messages SET content=? WHERE id=2", (space + "/private off",)
            )
            self.assertFalse(notices.read(self.profile, "main"))

    def test_only_verified_same_project_update_is_quoted(self):
        update = TICKET + " 更正，尚未通過。"
        number = self.say("revision", update)
        self.say("different_project", TICKET + " 已通過", project="beta")
        self.say("different_session", TICKET + " 已通過", root="other")
        self.say("multiple", TICKET + " JOB-10002 已通過")
        self.say("different_ticket", TICKET + "-2 已通過")

        def lookup():
            return ce.linked_update(self.db, "main", self.event, self.packet, True)

        result = lookup()
        check = result[ce.FIELD]
        self.assertEqual(check["事件"], number)
        self.assertEqual(check["後續本人原話，是否更正待核"], update)
        self.assertEqual(result[KEY], self.packet[KEY])
        self.db.execute(
            "UPDATE agent37 SET body=? WHERE id=?",
            (json.dumps(dict(text=TICKET + " 已撤回")), number),
        )
        self.assertNotIn(ce.FIELD, lookup())

    def test_manual_lookup_does_not_bypass_capture_scope(self):
        receipts = sys.modules[self.host.__package__ + ".receipts"]
        for flags, skip in (({"omit": True}, True), ({"no_cross": True}, True), ({}, False)):
            ctx = {"tid": "turn", "owner": "test-" + "a" * 24, "q": "lookup", **flags}
            with (
                patch.object(receipts, "turn", return_value=ctx),
                patch.object(receipts, "run", return_value={}) as run,
            ):
                receipts.tool(dict(continuity=True, needed_fact=TICKET), session_id="main")
                request = run.call_args.args[0]
                self.assertIs(request["skip_observations"], skip)
                if skip:
                    self.assertIs(
                        ce.attach(request, self.packet, self.profile, notices.read), self.packet
                    )

    def test_disabled_turns_skip_archive_lookup(self):
        event = dict(kind="user", session="main", text=TICKET)
        for change in (
            dict(text="/private query"),
            dict(retain=False),
            dict(omit=True),
            dict(no_cross=True),
        ):
            with self.subTest(change=change):
                payload = dict(event=event | change, owner="test-" + "a" * 24)
                self.assertIs(
                    ce.attach(payload, self.packet, self.profile, notices.read), self.packet
                )

    def test_retry_and_late_notifications_keep_original_attempts(self):
        first = self.dispatch(1, "first")
        retry = self.dispatch(2, "retry")
        self.card(3, "retry", "completed")
        self.card(4, "first", "failed")
        self.card(5, "retry", "queued")
        rows = notices.read(self.profile, "main")
        self.assertEqual([r["message_id"] for r in rows if r["current"]], [3])
        self.assertNotIn("unrelated text", json.dumps(rows))
        targets = ce.jobs(self.db, "main")
        history = {}
        signals = ce.reconcile(self.db, "main", targets, rows, history=history, save=True)

        def project(packet, observations):
            return ce.project(
                self.db,
                "main",
                self.event,
                packet,
                targets,
                observations,
                history=history,
                direct=True,
            )

        past = project(self.packet, signals)[ce.FIELD]
        self.assertEqual((past["回條"], past["通知編號"]), (first, 4))
        self.assertIn("時效", past)
        jobs = {"過去工單": [dict(ref=TICKET, event_id=retry, state="running")]}
        current = project(jobs, signals)
        self.assertEqual(current[ce.FIELD]["通知編號"], 3)
        row = current["過去工單"][0]
        self.assertEqual((row["state"], row["acceptance"]), ("reported", "unknown"))
        self.assertEqual(jobs["過去工單"][0]["state"], "running")
        stored = ce.reconcile(self.db, "main", targets, [])
        archived = project(jobs, stored)
        self.assertIn("時效", archived[ce.FIELD])
        self.assertEqual(archived["過去工單"], jobs["過去工單"])

    def test_only_unique_matching_cards_and_original_receipts(self):
        self.card(1, "first", "queued")
        self.dispatch(2, "first")
        self.card(3, "first", "failed", plugin="other")
        self.card(4, "first", "failed", session="other")
        self.card(5, "first", "failed", key="duplicate")
        self.card(6, "first", "failed", key="duplicate")
        rows = notices.read(self.profile, "main")
        self.assertEqual([r["message_id"] for r in rows], [5])
        targets = ce.jobs(self.db, "main")
        self.assertIn(TICKET, ce.reconcile(self.db, "main", targets, rows))
        for change in (dict(sha="mismatch"), dict(submitted=False), dict(error="state_conflict")):
            with self.subTest(change=change):
                wrong = {TICKET: [targets[TICKET][0] | change]}
                self.assertFalse(ce.reconcile(self.db, "main", wrong, rows))
        self.card(7, "first", "completed", key="duplicate")
        self.assertEqual(notices.read(self.profile, "main"), [])

    def test_late_running_does_not_reopen_a_finished_receipt(self):
        for index, state in enumerate(("completed", "stopped", "failed", "timeout")):
            with self.subTest(state=state):
                event_id = self.dispatch(2 * index + 1, state, state)
                self.card(2 * index + 2, state, "running")
                targets = ce.jobs(self.db, "main")
                rows = notices.read(self.profile, "main")
                self.assertEqual([row["attempt"] for row in rows if row["current"]], [state])
                signals = ce.reconcile(self.db, "main", targets, rows)
                packet = {"過去工單": [dict(ref=TICKET, event_id=event_id, state=state)]}
                result = ce.project(
                    self.db, "main", self.event, packet, targets, signals, direct=True
                )
                self.assertEqual(result["過去工單"][0]["state"], state)

    def test_only_own_headers_are_removed_once(self):
        status = "須彌芥獨立驗收　測試"
        header = status + "\n\n模型原答（以實檔驗收為準）\n"
        source = header + "這段標頭是原文。\n"
        turn = dict(session_id="main", turn_id="answer")
        record = dict(created=time.monotonic(), verified=status, decision=dict(contract=True))
        self.host.TURNS["main", "answer"] = record
        receipts = self.host.Receipts()
        once = receipts.finish(response_text=source, **turn)
        twice = receipts.finish(response_text=once, **turn)
        self.assertEqual(twice, header * 2 + source)
        other = "轉寄\n" + twice
        self.assertEqual(self.host.answer_body(record, other)["text"], other)
        self.assertEqual(self.host.answer_body({}, source)["text"], source)
        with patch.object(self.host, "timeline") as save:
            self.host.cleanup(assistant_response=twice, **turn)
            self.host.cleanup(assistant_response=twice, **turn)
        save.assert_called_once()
        body = save.call_args.kwargs["body"]
        self.assertEqual(body["text"], source)
        start, end = body["wrapper"]["span"]
        self.assertEqual(twice[start:end], source)
