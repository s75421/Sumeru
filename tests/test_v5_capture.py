"""Only synthetic transcripts. Never touch an installed store or real session."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sumeru5.capture import enroll, identify, read_batch

SID = "01a2b1f2-9c29-7d83-b44e-112233445566"
OTHER = "01a2b1f2-9c29-7d83-b44e-665544332211"
TS = "2026-12-26T11:10:15.307Z"


def row(typ, payload, **extra):
    return (
        json.dumps(dict(timestamp=TS, type=typ, payload=payload, **extra), ensure_ascii=False)
        + "\n"
    ).encode()


def message(role, text, turn="t1", id=None, phase=None, source=None):
    content = [{"type": "input_text" if role == "user" else "output_text", "text": text}]
    meta = {"turn_id": turn}
    if role == "user" or source:
        meta["content_item_metadata"] = [{"provenance": {"type": source or "user"}}]
    return row(
        "response_item",
        dict(
            type="message",
            role=role,
            content=content,
            phase=phase,
            id=id,
            internal_chat_message_metadata_passthrough=meta,
        ),
        metadata={
            "retained_source": {
                "id": {"role": role, "turn_id": turn},
                "complete": phase != "final_answer",
            }
        },
    )


def legacy(text, **kw):
    return row("event_msg", {"type": "user_message", "message": text, **kw})


class CaptureTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cwd = Path(tmp.name).resolve()
        self.root = self.cwd / "sessions"
        self.path = self.root / "2026" / "12" / "26" / f"rollout-2026-12-26T19-10-15-{SID}.jsonl"
        self.path.parent.mkdir(parents=True)
        self.header = dict(
            id=SID,
            cwd=str(self.cwd),
            source="vscode",
            thread_source="user",
            base_instructions={"text": "NEVER_COPY"},
        )
        self.write()

    def write(self, *lines, **meta):
        header = row("session_meta", dict(self.header, **meta))
        self.path.write_bytes(header + b"".join(lines))
        return len(header)

    def append(self, *lines):
        with self.path.open("ab") as f:
            f.write(b"".join(lines))

    def get(self, cursor=None, **kw):
        return read_batch(self.root, self.path, SID, self.cwd, cursor, **kw)

    def test_steering_and_final(self):
        line = message("user", " 改成「乙」!\r\n", id="m2")
        offset = self.write(
            row("event_msg", {"type": "task_started", "turn_id": "t1"}),
            message("user", "先做甲", id="m1"),
            message("assistant", "處理中", phase="commentary"),
            line,
            message("assistant", "交付", phase="final_answer"),
            row("event_msg", {"type": "task_complete", "last_agent_message": "交付"}),
        )
        events, c, stats = self.get()
        self.assertEqual(
            [e["text"] for e in events], ["先做甲", "處理中", " 改成「乙」!\r\n", "交付"]
        )
        self.assertEqual(events[-1]["phase"], "final_answer")
        self.assertEqual(events[-1]["coverage"], "visible_text")
        self.assertTrue(all(e["turn"] == "t1" and e["at"] == TS for e in events))
        self.assertEqual(self.path.stat().st_size, c["offset"])
        self.assertEqual(stats["gaps"], 0)
        begin, end = map(int, events[2]["source"].split("/")[-1].split("-"))
        self.assertGreater(begin, offset)
        self.assertEqual(self.path.read_bytes()[begin:end], line)
        self.assertEqual(self.get()[0], events)
        self.assertEqual(self.get(c)[0], [])
        self.assertNotIn("改成", json.dumps(c, ensure_ascii=False))

    def test_scope(self):
        self.assertEqual(identify(self.root, self.path), (SID, str(self.cwd)))
        self.assertEqual(read_batch(self.root, None, SID, self.cwd)[0], [])
        cases = [
            (self.path.parent / "other", self.path, SID, self.cwd),
            (self.root, self.path, OTHER, self.cwd),
            (self.root, self.path, SID, self.root),
        ]
        for args in cases:
            with self.assertRaises(ValueError):
                read_batch(*args)
        for extra in [
            dict(id=OTHER),
            dict(thread_source="subagent"),
            dict(source={"subagent": {"thread_spawn": {}}}),
            dict(forked_from_id="old"),
            dict(source="other"),
        ]:
            self.write(**extra)
            with self.assertRaises(ValueError):
                identify(self.root, self.path)

    def test_file_identity_and_ambiguous_lookup(self):
        alt = self.path.with_name(self.path.name.replace("19-10", "18-10"))
        alt.write_bytes(self.path.read_bytes())
        with self.assertRaises(ValueError):
            read_batch(self.root, None, SID, self.cwd)
        hard = self.path.parent / "hard"
        os.link(self.path, hard)
        with self.assertRaises(ValueError):
            identify(self.root, self.path)

    def test_symlink(self):
        link = self.cwd / "alias"
        try:
            link.symlink_to(self.root, target_is_directory=True)
        except OSError:
            if os.name != "nt":
                raise
            import _winapi

            _winapi.CreateJunction(str(self.root), str(link))
            self.addCleanup(link.rmdir)
        with self.assertRaises(ValueError):
            identify(link, link / self.path.relative_to(self.root))

    def test_reject_scope_change(self):
        self.append(row("turn_context", dict(cwd=str(self.root), turn_id="t2")), legacy("bad"))
        with self.assertRaises(ValueError):
            self.get()
        self.write(row("session_meta", self.header), legacy("bad"))
        with self.assertRaises(ValueError):
            self.get()

    def test_ignored_content_and_provenance(self):
        hidden = "NEVER_COPY"
        self.append(
            message("developer", hidden),
            message("system", hidden),
            message("assistant", hidden, phase="analysis"),
            message("user", hidden, source="agents_md"),
            message("user", hidden, source="harness"),
            row("response_item", dict(type="reasoning", summary=hidden)),
            row("response_item", dict(type="agent_message", author="sub", content=hidden)),
            row(
                "response_item",
                dict(type="message", role="user", content=[dict(type="input_text", text=hidden)]),
            ),
            row("event_msg", dict(type="task_started", turn_id="t2")),
            message("user", hidden, turn="t1"),
            message("assistant", "ok", turn="t2", phase="commentary"),
        )
        # Detect accidental deserialization of command/instruction text.
        decode = json.loads

        def check(raw):
            self.assertNotIn(hidden.encode(), raw)
            return decode(raw)

        with patch("sumeru5.capture.json.loads", check):
            result = self.get()
        self.assertNotIn(hidden, json.dumps(result))
        self.assertEqual([e["text"] for e in result[0]], ["ok"])

    def test_tools(self):
        self.append(
            row(
                "response_item",
                dict(
                    type="function_call",
                    name="open",
                    namespace="desk",
                    call_id="aa",
                    arguments="NEVER_COPY",
                ),
            ),
            row(
                "response_item",
                dict(type="function_call_output", call_id="aa", output="TEST_RESPONSE"),
            ),
            row(
                "response_item",
                dict(type="custom_tool_call", name="read", call_id="bb", input="NEVER_COPY"),
            ),
            row(
                "response_item",
                dict(
                    type="custom_tool_call_output",
                    call_id="bb",
                    output=[
                        dict(type="text", text="TEST_BODY"),
                        dict(type="image", url="NEVER_COPY"),
                    ],
                ),
            ),
            row(
                "response_item",
                dict(type="web_search_call", id="cc", action={"query": "NEVER_COPY"}),
            ),
        )
        events, c, _ = self.get(max_events=1)
        tail = self.get(json.loads(json.dumps(c)))
        self.assertEqual(tail[0][0]["tool"], "desk.open")
        self.assertEqual(tail[0][0]["status"], "observed")
        self.assertNotIn("TEST_", json.dumps([events, c, tail]))
        self.assertNotIn("NEVER_COPY", json.dumps([events, c, tail]))
        self.assertNotIn("TEST_", json.dumps(self.get(tool_output="yes")))
        opted = self.get(tool_output=True)
        self.assertNotIn("NEVER_COPY", json.dumps(opted))
        self.assertEqual([e["text"] for e in opted[0]], ["", "TEST_RESPONSE", "", "TEST_BODY", ""])
        self.assertEqual(opted[0][-1]["coverage"], "metadata")

    def test_legacy_provenance_and_replay(self):
        self.append(
            legacy("NEVER_COPY", source="system"),
            legacy("NEVER_COPY", source={"type": "developer"}),
            legacy("NEVER_COPY", provenance={"type": "agents_md"}),
            legacy("NEVER_COPY", replay=True),
            legacy("NEVER_COPY", channel="analysis"),
            row(
                "event_msg",
                dict(type="user_message", message="NEVER_COPY"),
                metadata={"is_replay": True},
            ),
            row(
                "event_msg",
                dict(type="agent_message", message="NEVER_COPY", recipient="functions.exec"),
            ),
            legacy("safe", source="user"),
        )
        result = self.get()
        self.assertNotIn("NEVER_COPY", json.dumps(result))
        self.assertEqual([e["text"] for e in result[0]], ["safe"])

    def test_duplicate_schemas(self):
        self.append(
            row("event_msg", dict(type="task_started", turn_id="t1")),
            legacy("confirm"),
            message("user", "confirm", id="m"),
            message("user", "confirm", id="m"),
            message("user", "confirm", id="n"),
            legacy("confirm"),
            legacy("confirm"),
        )
        events, c, _ = self.get(max_events=1)
        original = json.dumps(c)
        more, _, _ = self.get(c)
        self.assertEqual(len(events + more), 3)
        self.assertEqual(len({e["key"] for e in events + more}), 3)
        self.assertEqual(json.dumps(c), original)
        self.assertEqual(self.get(c)[0], more)

    def test_turn_after_missing_start(self):
        self.append(legacy("A", turn_id="old"), legacy("B", turn_id="new"))
        _, c, _ = self.get(max_events=1)
        self.assertEqual(c["turn"], "old")
        _, c, _ = self.get(c)
        self.assertEqual(c["turn"], "new")
        self.append(legacy("A", turn_id="old", replay=True))
        rows, c, _ = self.get(c)
        self.assertEqual(c["turn"], "new")
        self.assertEqual(rows, [])

    def test_enrollment_in_middle_of_record(self):
        before, after = legacy("old"), legacy("new")
        self.append(before[:25])
        sid, cwd, c = enroll(self.root, self.path)
        self.assertEqual((sid, cwd), (SID, str(self.cwd)))
        _, tail, _ = self.get(tail=True)
        self.assertEqual(c, tail)
        self.append(before[25:], after)
        for events, _, stats in (self.get(c), self.get(start_offset=c["offset"])):
            self.assertEqual(events[0]["status"], "boundary")
            self.assertEqual([e["text"] for e in events], ["", "new"])
            self.assertEqual(stats["gaps"], 1)
            self.assertEqual(stats["pending"], 0)

    def test_partial_utf8_across_restart(self):
        data = legacy("嘿")
        split = data.index("嘿".encode()) + 1
        self.append(data[:split])
        events, c, stats = self.get()
        self.assertEqual(events, [])
        self.assertTrue(stats["waiting_for_newline"])
        self.assertEqual(stats["pending"], split)
        self.append(data[split:])
        self.assertEqual(self.get(json.loads(json.dumps(c)))[0][0]["text"], "嘿")

    def test_invalid_and_oversized(self):
        self.append(legacy("X" * 4096), b"not json\n", legacy("safe"))
        result, c = [], None
        for _ in range(25):
            events, c, stats = self.get(c, max_bytes=256)
            self.assertLessEqual(stats["bytes"], 256)
            result.extend(events)
            if not stats["pending"]:
                break
        self.assertEqual([e["status"] for e in result], ["oversized", "unreadable_record", ""])
        self.assertEqual(result[-1]["text"], "safe")
        self.assertNotIn("XXX", json.dumps(result))
        c = None
        for _ in range(12):
            events, c, _ = self.get(c, max_bytes=512)
            if events:
                break
        self.assertEqual(events[0]["key"], result[0]["key"])

    def test_truncation_rotation_rewrite(self):
        self.write(legacy("orig"))
        _, _, c = enroll(self.root, self.path)
        self.write()
        with self.assertRaises(ValueError):
            self.get(c)
        self.write(legacy("copy"))
        with self.assertRaises(ValueError):
            self.get(c)
        self.path.rename(self.path.with_suffix(".old"))
        self.write(legacy("orig"))
        with self.assertRaises(ValueError):
            self.get(c)


if __name__ == "__main__":
    unittest.main()
