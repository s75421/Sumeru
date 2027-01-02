"""Public, offline regressions. No user profile, model, or external tool is required."""

import importlib.util
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from sumeru.conversation import jobs, receipt504
from sumeru5 import capture

ADAPTER = Path(__file__).resolve().parents[1] / "integrations/hermes/sumeru-recall"


def component(name):
    spec = importlib.util.spec_from_file_location(name, ADAPTER / (name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Release510(unittest.TestCase):
    def test_adapter_and_worker_agree(self):
        self.assertEqual(
            (ADAPTER / "receipt504.py").read_text("utf8"),
            Path(receipt504.__file__).read_text("utf8"),
        )

    def test_receipt_state(self):
        def normalize(**kwargs):
            return jobs.normalize(
                "inventory",
                {"job_id": "JOB-710", "action": "status"},
                dict(job_id="JOB-710", state="completed", **kwargs),
                "ok",
            )[0]

        for key in ("pending", "completed", "failed"):
            for n in (0, 1, 17):
                counts = {key: n, key + "_count": n + 1}
                self.assertEqual(normalize(counts=counts)["state"], "unknown")
                self.assertEqual(
                    normalize(**{key: n}, counts={key + "_count": n + 1})["error"], "state_conflict"
                )
                self.assertFalse(receipt504.conflicting({"counts": {key: n, key + "_count": n}}))
        for n, expected in [
            (2, "partial"),
            (3, "completed"),
            (4, "unknown"),
            (2**53 - 1, "unknown"),
        ]:
            result = normalize(scheduled=3, completed_count=n)
            self.assertEqual(result["state"], expected)
            self.assertEqual(result["acceptance"], "unknown")

    def test_permuted_zero(self):
        fields = {f"x{i}": i for i in range(20)}
        first = {"scrap": 0, **fields}
        second = {**fields, "scrap": 0}
        self.assertEqual(first, second)
        a = receipt504.index_counts({"counts": first})
        b = receipt504.index_counts({"counts": second})
        self.assertTrue(a)
        self.assertEqual(a, b)

    def test_repeated_return(self):
        p = component("passive506")
        watch = p.Watch()
        for op in ("start", "return", "return"):
            watch.step((op, 0, 0, 0, 0))
        report = watch.report()
        self.assertEqual(report["counts"], {"duplicate_return": 1})
        case = p.rehearse(report["cases"][0])
        self.assertTrue(case["reproduced"])
        self.assertEqual(p.replay(case.get("reduced_events", case["events"])), report["counts"])

    def test_chunk_order(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            sid = str(uuid4())
            timestamp = "2026-12-04T13:30:00Z"

            def line(kind, **payload):
                return (
                    json.dumps(dict(timestamp=timestamp, type=kind, payload=payload)) + "\n"
                ).encode()

            file = folder / f"rollout-2026-12-04T13-30-00-{sid}.jsonl"
            for order in (("timestamp", "payload", "type"), ("type", "timestamp", "payload")):
                d = dict(timestamp=timestamp, type="compacted", payload={"message": "x" * 65537})
                file.write_bytes(
                    line("session_meta", id=sid, cwd=tmp, source="cli")
                    + line("event_msg", type="user_message", turn_id="abc", message="hello")
                    + (json.dumps({k: d[k] for k in order}) + "\n").encode()
                    + line("event_msg", type="agent_message", turn_id="abc", message="done")
                )
                pos = None
                seen = []
                for _ in range(10):
                    events, pos, stats = capture.read_batch(
                        folder, file, sid, tmp, pos, max_bytes=65536, recover_large=True
                    )
                    self.assertEqual(stats["gaps"], 0)
                    seen.extend(ev["kind"] for ev in events)
                    if not stats["pending"]:
                        break
                self.assertFalse(stats["pending"])
                self.assertIn("assistant", seen)
