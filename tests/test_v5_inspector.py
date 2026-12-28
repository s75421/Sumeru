"""Integration checks using synthetic session files. No hardware / production data."""

import io
import json
import os
import sys
import tempfile
import threading
import time
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from sumeru5 import Journal, cli, scope
from sumeru5 import observer as obs


def rec(kind, data, ts="2099-01-02T09:00:00.000Z"):
    return (
        json.dumps(dict(type=kind, payload=data, timestamp=ts), ensure_ascii=False).encode("utf8")
        + b"\n"
    )


def msg(body, role="user", origin=None, turn="A"):
    payload = dict(
        type="message",
        id=uuid.uuid4().hex,
        role=role,
        content=[dict(type="input_text" if role == "user" else "output_text", text=body)],
        internal_chat_message_metadata_passthrough=dict(
            content_item_metadata=[dict(provenance=dict(type=origin or role))], turn_id=turn
        ),
    )
    return rec("response_item", payload)


class CodexCaptureInspector(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        d = Path(tmp.name).resolve()
        self.root, self.home = d / "sessions", d / "data5"
        self.cwd = d / "sample"
        self.cwd.mkdir()
        self.sid = str(uuid.uuid4())
        self.p = self.root / "2099/01/02" / ("rollout-2099-01-02T09-00-00-" + self.sid + ".jsonl")
        self.p.parent.mkdir(parents=True)
        self.header = rec(
            "session_meta",
            dict(id=self.sid, source="vscode", thread_source="user", cwd=str(self.cwd)),
        )
        self.p.write_bytes(self.header + msg("PREVIOUS-MUST-NOT-APPEAR"))
        self.resume()

    def resume(self):
        obs.enable(self.home, self.root)
        self.cfg = obs.load(obs.key_path(self.home))

    def feed(self, buf):
        with self.p.open("ab") as f:
            f.write(buf)

    def sync(self, **kw):
        return obs.sync_one(self.home, self.root, self.p, self.cfg, **kw)

    def events(self):
        with Journal(self.home / "projects", scope(self.cwd)) as db:
            return list(db.export())

    def texts(self):
        return [e["text"] for e in self.events() if e["text"]]

    def invoke(self, *args, hook=""):
        raw = dict(
            hook_event_name="UserPromptSubmit", prompt=hook, cwd=str(self.cwd), session_id=self.sid
        )
        stream = io.TextIOWrapper(io.BytesIO(json.dumps(raw).encode()))
        with (
            patch.object(sys, "argv", ["link.py", *args]),
            patch.object(sys, "stdin", stream),
            patch.dict(os.environ, {"CODEX_THREAD_ID": self.sid}),
            patch.object(os, "getcwd", return_value=str(self.cwd)),
        ):
            return cli.main(self.home.parent / "link.py")

    def test_pause_epoch_no_replay_or_loss_after_resume(self):
        self.feed(msg("new"))
        self.sync()
        self.feed(msg("paused"))
        self.sync(can_write=lambda: False)
        before = self.cfg
        self.resume()
        self.feed(msg("after resume"))
        obs.sync_one(self.home, self.root, self.p, before)
        self.sync()
        self.sync()
        self.assertEqual(self.texts(), ["new", "after resume"])

    def test_cut_inside_record(self):
        line = msg("hidden")
        self.feed(line[:120])
        self.resume()
        self.feed(line[120:] + msg("open"))
        self.sync()
        self.assertEqual(self.texts(), ["open"])

    def test_no_tool_or_instruction_contents(self):
        self.feed(
            msg("public")
            + msg("SECRET1", "developer")
            + msg("SECRET2", "system")
            + msg("SECRET3", origin="agents_md")
            + msg("SECRET-conflicting", "assistant", origin="user")
            + rec("event_msg", dict(type="user_message", source="system", message="SECRET-source"))
            + rec("event_msg", dict(type="user_message", replay=True, message="SECRET-replay"))
            + rec("response_item", dict(type="reasoning", summary="SECRET4"))
            + rec(
                "response_item",
                dict(type="function_call", call_id="x", name="ping", arguments="SECRET5"),
            )
            + rec("response_item", dict(type="function_call_output", call_id="x", output="SECRET6"))
            + rec(
                "response_item",
                dict(type="custom_tool_call", call_id="y", name="draw", input="SECRET7"),
            )
            + rec(
                "response_item",
                dict(type="custom_tool_call_output", call_id="y", output=[dict(text="SECRET8")]),
            )
            + msg("received", "assistant")
        )
        self.sync()
        self.assertEqual(self.texts(), ["public", "received"])
        self.assertNotIn("SECRET", json.dumps(self.events()))
        self.assertEqual(
            [e["call"] for e in self.events() if e["kind"] == "tool_result"], ["x", "y"]
        )

    def test_control_covers_echo_and_preserves_later_turn(self):
        self.feed(
            rec("event_msg", dict(type="task_started", turn_id="A")) + msg("/private disregard-me")
        )
        self.sync()
        self.feed(
            msg("echo-disregard", "assistant")
            + rec("event_msg", dict(type="task_started", turn_id="B"))
            + msg("another turn", turn="B")
        )
        self.sync()
        self.assertEqual(self.texts(), ["another turn"])

    def test_explicit_natural_instruction_and_nearby_negative(self):
        self.feed(
            msg("請不要保存這段對話，樣本金鑰")
            + msg("收到樣本金鑰", "assistant")
            + msg("別弄混，瓶底標記 27", turn="B")
        )
        self.sync()
        self.assertEqual(self.texts(), ["別弄混，瓶底標記 27"])

    def test_initial_unattributed_private_turn(self):
        self.feed(msg("/private hidden", turn=""))
        self.sync()
        self.feed(msg("hidden echo", "assistant", turn="A"))
        self.sync()
        self.feed(msg("next turn", turn="B"))
        self.sync()
        self.assertEqual(self.texts(), ["next turn"])

    def test_short_refusals(self):
        for marker in (
            "請不要保存這個對話",
            "不要保存這筆",
            "不要記住我剛說的資訊",
            "請先不要記錄這次對話",
            "別存這段",
            "不要保存這一段",
        ):
            with self.subTest(marker=marker):
                self.assertTrue(obs.private(marker))

    def test_private_cannot_become_note(self):
        self.invoke("hook", hook="/private hidden")
        for flags in ([], ["--shared"]):
            result = self.invoke("note", "topic", "unwanted summary", *flags)
            self.assertEqual(result["status"], "withheld")
        self.assertEqual(self.events(), [])

    def test_wire_preserves_large_ids(self):
        number = 5322288966194298000000000002
        payload = dict(
            ids=[number], sid=number, refs=[dict(event_id=number)], supersedes=number, value=47
        )
        wire = json.loads(json.dumps(cli.wire(payload)))
        self.assertEqual(
            wire,
            dict(
                ids=[str(number)],
                sid=str(number),
                refs=[dict(event_id=str(number))],
                supersedes=str(number),
                value=47,
            ),
        )

    def test_synthetic_poll_and_pause(self):
        halt = threading.Event()
        seen = threading.Event()

        def paused():
            if halt.is_set():
                seen.set()
                return True
            return False

        def wait_for(predicate):
            end = time.monotonic() + 3
            while time.monotonic() < end:
                if predicate():
                    return
                time.sleep(0.01)
            self.fail("observer failed to reach expected state")

        self.feed(msg("activated"))
        worker = threading.Thread(
            target=obs.supervise,
            args=(self.home, self.root, paused),
            kwargs={"interval": 0.02},
            daemon=True,
        )
        worker.start()
        try:
            wait_for(lambda: (self.home / "observer.json").exists())
            wait_for(lambda: self.texts() == ["activated"])
            halt.set()
            self.assertTrue(seen.wait(2))
            wait_for(lambda: (self.home / "held").exists())
            self.feed(msg("paused"))
            self.resume()
            (self.home / "held").unlink(missing_ok=True)
            halt.clear()
            self.feed(msg("after", turn="B"))
            wait_for(lambda: self.texts() == ["activated", "after"])
        finally:
            (self.home / "stop").touch()
            worker.join(3)
        self.assertFalse(worker.is_alive())

    def test_time_cut_prevents_self_hit(self):
        self.feed(msg("previous", turn="P"))
        self.sync()
        self.invoke("hook", hook="puzzle target")
        self.feed(
            msg("puzzle target", turn="A") + msg("puzzle target is unknown", "assistant", turn="A")
        )
        self.sync()
        self.assertEqual(self.invoke("recall", "puzzle target")["hits"], [])
        self.assertEqual(len(self.invoke("recall", "previous")["hits"]), 1)

    def test_truncated_then_repaired(self):
        self.feed(msg("accepted"))
        self.sync()
        pre = self.p.read_bytes()
        self.p.write_bytes(pre[:-12])
        with self.assertRaises(ValueError):
            self.sync()
        self.p.write_bytes(pre + msg("pending"))
        self.sync()
        self.assertEqual(self.texts(), ["accepted", "pending"])

    def test_append_race_does_not_duplicate(self):
        self.feed(msg("a"))
        self.sync()
        self.feed(msg("b"))
        barrier = threading.Barrier(2)
        result = []

        def run():
            try:
                result.append(self.sync(can_write=lambda: barrier.wait(timeout=5) is not None))
            except ValueError:
                result.append(None)

        workers = [threading.Thread(target=run) for _ in range(2)]
        for w in workers:
            w.start()
        for w in workers:
            w.join(10)
        self.assertEqual(len(result), 2)
        self.assertEqual(self.texts(), ["a", "b"])

    def test_pre_activation_timestamp_on_newly_discovered_file(self):
        self.feed(msg("past-time").replace(b"2099-01", b"1998-01") + msg("now-visible"))
        self.sync()
        self.assertEqual(self.texts(), ["now-visible"])

    def test_different_working_directory_rejected(self):
        second = self.cwd.parent / "other"
        second.mkdir()
        self.feed(
            rec("turn_context", dict(cwd=str(second), turn_id="S")) + msg("other project", turn="S")
        )
        with self.assertRaises(ValueError):
            self.sync()
        self.assertEqual(self.texts(), [])

    def test_projection_rejects_fork(self):
        other = str(uuid.uuid4())
        p = self.p.with_name(self.p.name.replace(self.sid, other))
        p.write_bytes(
            rec(
                "session_meta",
                dict(
                    id=other,
                    source="vscode",
                    thread_source="user",
                    cwd=str(self.cwd),
                    forked_from_id=self.sid,
                ),
            )
            + msg("old copied from parent")
        )
        with self.assertRaises(ValueError):
            obs.sync_one(self.home, self.root, p, self.cfg)
        self.assertEqual(self.texts(), [])


if __name__ == "__main__":
    unittest.main()
