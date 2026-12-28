"""A real adapter, local worker and disposable host projection. No inference."""

import json
import sys
import unittest

import test_hermes as harness


class WorkReadbackTests(unittest.TestCase):
    def setUp(self):
        harness.AdapterTests.setUp(self)
        self.api = sys.modules[self.worker.__package__ + ".hooks"]
        self.rows = [{"code": "BK-18", "name": "untouched", "size": ""}]
        self.session = dict(session_id="job", turn_id="a")
        self.reg = self.host.hooks
        self.calls = 0

    def read(self):
        self.calls += 1
        return self.rows

    def start(self, q="BK-18 size", **kw):
        self.assertTrue(self.api.watch_work("job", snapshot=self.read, tool="edit", **kw))
        return self.reg["pre_llm_call"][0](**self.session, platform="cli", user_message=q)

    def observe(self, value, call="tx", status="ok"):
        self.reg["post_tool_call"][0](
            **self.session,
            tool_name="edit",
            status=status,
            tool_call_id=call,
            args={"record": "BK-18", "column": "size", "value": value},
            result=json.dumps({"success": True}),
        )

    def finish(self, words="是的，處理完了。"):
        result = self.reg["transform_llm_output"][0](**self.session, response_text=words)
        self.reg["post_llm_call"][0](**self.session, assistant_response=result)
        return result

    def test_no_call_even_with_fabricated_receipt(self):
        hint = self.start()
        self.assertNotIn("untouched", str(hint))
        self.assertIn("edit", str(hint))
        for text in ("done", "已存。", "❄", "須彌芥獨立驗收　[changed]"):
            out = self.reg["transform_llm_output"][0](**self.session, response_text=text)
            self.assertTrue(out.startswith("須彌芥獨立驗收　[no_call]"))
            self.assertTrue(out.endswith(text))
        self.assertEqual(self.calls, 2)
        self.finish()
        self.assertEqual(self.calls, 2)
        self.assertFalse(self.api.turn("job", turn_id="a"))

    def test_other_change_and_bad_terminal_result(self):
        self.start()
        self.observe("ok")
        self.rows[0].update(size="ok", name="unexpected")
        self.assertIn("[other_change]", self.finish())

    def test_no_receipt_despite_change(self):
        self.start()
        self.rows[0]["size"] = "different"
        self.assertIn("[unverified]", self.finish())

    def test_unchanged_after_call(self):
        self.start()
        self.observe("missing")
        self.assertIn("[unchanged]", self.finish())

    def test_mismatch(self):
        self.start()
        self.observe(0)
        self.rows[0]["size"] = False
        self.assertIn("[unverified]", self.finish())

    def test_two_writes(self):
        self.start()
        self.observe(0)
        self.observe(1, "second")
        self.rows[0]["size"] = 1
        self.assertIn("[unverified]", self.finish())

    def test_omitted_ephemeral(self):
        self.start(retain=False)
        self.observe("note-only")
        self.rows[0]["size"] = "note-only"
        self.assertIn("[changed]", self.finish("未做"))
        self.assertEqual(list(self.home.rglob("*.sqlite3")), [])

    def test_no_fallback_on_bad_projection(self):
        self.rows.append(dict(self.rows[0]))
        self.start()
        self.assertIn("[unverified]", self.finish())

    def test_sender_and_expiration(self):
        self.api.watch_work("job", snapshot=self.read, tool="edit", sender_id="alex")
        self.reg["pre_llm_call"][0](
            **self.session, platform="cli", user_message="test", sender_id="other"
        )
        self.assertEqual(self.calls, 0)
        self.finish()
        key = next(iter(self.api.PENDING))
        self.api.PENDING[key] = (-1000, *self.api.PENDING[key][1:])
        self.reg["pre_llm_call"][0](
            **self.session, platform="cli", user_message="test", sender_id="alex"
        )
        self.finish()
        self.assertEqual(self.calls, 0)

    def test_paused(self):
        self.worker.DATA.mkdir(parents=True, exist_ok=True)
        (self.worker.DATA / "passive-paused").touch()
        self.start()
        self.finish()
        self.assertEqual(self.calls, 0)

    def test_schema_evidence(self):
        self.rows[0].update({"size limit": ""})
        hint = self.start("BK-18 size limit")
        self.assertIn('"column":"size limit"', hint["context"])
        self.rows.clear()
        self.assertIn("[unverified]", self.finish())

    def test_overlapping_id(self):
        self.start("BK-188 size")
        self.assertIsNone(self.api.turn("job", turn_id="a")["watch"].target)
        self.finish()

    def test_native_without_snapshot(self):
        begin = self.reg["pre_llm_call"][0]
        begin(
            session_id="earlier",
            turn_id="b",
            platform="cli",
            user_message="FX-783 的內襯就用亞麻，店裡已經點頭了。",
        )
        begin(**self.session, platform="cli", user_message="現在輪到 FX-783，幫忙補內襯這欄。")
        self.assertIn("[unverified]", self.finish())

    def test_sender_registration_cannot_cross_boundaries(self):
        for platform, sender in [("cli", "other"), ("desktop", ""), ("desktop", "other")]:
            self.assertTrue(self.api.watch_work("job", snapshot=self.read, tool="edit"))
            self.reg["pre_llm_call"][0](
                **self.session, platform=platform, sender_id=sender, user_message="BK-18 size"
            )
            self.finish()
        self.assertEqual(self.calls, 0)

    def test_failed_result_even_if_snapshot_matches(self):
        self.start()
        self.reg["post_tool_call"][0](
            **self.session,
            tool_name="edit",
            status="ok",
            tool_call_id="r",
            args=dict(record="BK-18", column="size", value="v"),
            result={"success": False},
        )
        self.rows[0]["size"] = "v"
        self.assertIn("[unverified]", self.finish())

    def test_same_call_disagrees(self):
        self.start()
        self.observe("done")
        self.observe("done", status="error")
        self.rows[0]["size"] = "done"
        self.assertIn("[unverified]", self.finish())

    def test_named_object_disagrees_with_selection(self):
        self.rows.append(dict(self.rows[0], code="BK-28"))
        self.start(focus=dict(object_id="BK-28", field="size", workspace="W", version="1"))
        self.assertIsNone(self.api.turn("job", turn_id="a")["watch"].target)
        self.finish()

    def test_native_sheet_readback(self):
        import csv

        for i, (rows, state) in enumerate(
            (
                ([["A-182", ""], ["A-183", "X"]], "source_unchanged"),
                ([["A-183", "X"], ["A-182", "Y"]], "source_filled"),
                ([["A-182", "Y"], ["A-183", "Z"]], "source_other"),
                ([["A-182", "Y"], ["A-182", "Z"]], "unverified"),
                (None, "unverified"),
            )
        ):
            path = self.home / f"grid-{i}.csv"
            body = "code,color\nA-182,\nA-183,X\n"
            path.write_text(body, encoding="utf8")
            self.session.update(session_id=f"native-{i}", turn_id=f"sheet-{i}")
            self.reg["pre_llm_call"][0](
                **self.session,
                platform="cli",
                sender_id=f"tester-{i}",
                user_message=f"Check {path}",
            )
            lines = body.splitlines()
            payload = dict(
                total_lines=len(lines),
                content="\n".join(f"{j}|{x}" for j, x in enumerate(lines, 1)),
            )
            self.reg["transform_tool_result"][0](
                tool_name="read_file",
                args={"path": str(path)},
                status="ok",
                result=json.dumps(payload),
                **self.session,
            )
            if rows is not None:
                with path.open("w", encoding="utf8", newline="") as f:
                    csv.writer(f).writerows([["code", "color"], *rows])
            else:
                path.unlink()
            self.assertIn("[" + state + "]", self.finish())
