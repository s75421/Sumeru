"""Offline Hermes SDK + two real isolated JSONL workers. No agent loop or network.

Run with a Python environment containing hermes_sdk. For a source installation,
HERMES_SDK_SOURCE may point to the directory containing hermes_sdk. To also test
a profile-local build, set SUMERU_TEST_ADAPTER to the staged adapter directory.
"""

import importlib.util
import json
import os
import shutil
import sys
import tempfile
import unittest
import venv
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

if os.environ.get("HERMES_SDK_SOURCE"):
    sys.path.insert(0, os.environ["HERMES_SDK_SOURCE"])

try:
    from hermes_sdk.testing import FakeServices, TestHost
except ModuleNotFoundError as exc:
    if exc.name != "hermes_sdk":
        raise
    TestHost = None

HERE = Path(__file__).resolve().parent
REPO = HERE / "repo" if (HERE / "repo").is_dir() else HERE.parent
SOURCE = (
    HERE / "adapter" if (HERE / "adapter").is_dir() else REPO / "integrations/hermes/sumeru-recall"
)
SOURCE = Path(os.environ.get("SUMERU_TEST_ADAPTER") or SOURCE)


@unittest.skipUnless(TestHost, "Hermes SDK offline harness required")
class AdapterSDK(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name).resolve()
        env = cls.root / "runtime"
        venv.EnvBuilder(with_pip=False).create(env)
        py = env / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        site = next(env.glob("*/site-packages" if os.name == "nt" else "lib/python*/site-packages"))
        for name in ("sumeru", "sumeru5"):
            shutil.copytree(REPO / "src" / name, site / name)
        profile = cls.root / "profile"
        base = cls.root / "home"
        plugin = profile / "plugins/sumeru-recall"
        shutil.copytree(SOURCE, plugin)
        (profile / "sumeru-link.json").write_text(
            json.dumps(dict(schema=1, home=str(base), python=str(py))), encoding="utf8"
        )
        cfg = patch.dict(os.environ, HERMES_HOME=str(profile), SUMERU_HOME=str(cls.root / "unused"))
        cfg.start()
        cls.addClassCleanup(cfg.stop)
        name = "offline_" + uuid4().hex
        spec = importlib.util.spec_from_file_location(name, plugin / "__init__.py")
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
        cls.addClassCleanup(module.client.CLIENT.close)
        cls.addClassCleanup(module.evidence.WORKER.close)
        cls.plugin = module
        cls.data = module.client.DATA
        cls.data.mkdir(parents=True, exist_ok=True)
        cls.enabled = cls.data / "experience5.enabled"
        cls.catalog = (plugin / "catalog").is_dir()

    def setUp(self):
        self.enabled.touch()
        self.session = "demo-" + uuid4().hex
        self.host = self.new_host(self.session)
        self.args = dict(
            session_id=self.session, task_id="work", model="offline", platform="desktop"
        )
        self.worker = self.plugin.evidence.WORKER
        for name in ("passive-paused", "context-paused"):
            self.addCleanup((self.data / name).unlink, missing_ok=True)

    def new_host(self, sid):
        host = TestHost(self.plugin.plugin, services=FakeServices(session_id=sid))
        self.addCleanup(host.dispose)
        return host

    def start(self, text, turn="1", **extra):
        data = dict(
            self.args,
            turn_id=turn,
            user_message=text,
            is_first_turn=turn == "1",
            conversation_history=[dict(role="user", content="HISTORY-HIDDEN")],
        )
        data.update(extra)
        self.assertTrue(self.host.fire_hook("pre_llm_call", data))
        return self.plugin.hooks.turn(session_id=data["session_id"], turn_id=turn)

    def end(self, text, turn="1", **extra):
        data = dict(
            self.args,
            turn_id=turn,
            user_message="ignored",
            assistant_response=text,
            conversation_history=[dict(role="tool", content="HISTORY-HIDDEN")],
        )
        data.update(extra)
        return self.host.fire_hook("post_llm_call", data)

    def ask(self, mode="recall", query="彩雲", sid=None, task="work", **extras):
        params = dict(needed_fact=query, evidence=mode, **extras)
        if sid is not None:
            params["evidence_id"] = sid
        return json.loads(self.host.call_tool("sumeru_recall", params, task_id=task))

    def test_default_and_legacy(self):
        self.enabled.unlink()
        self.start("彩雲的站號 015")
        self.assertIsNone(self.worker.proc)
        self.assertEqual(self.ask()["status"], "unavailable")
        instruction = dict(
            op="sort", table="編號,數量\nB,8\nA,3", source="樣本", key="編號", field="數量"
        )
        result = self.host.call_tool("sumeru_recall", dict(needed_fact="排序", concept=instruction))
        self.assertEqual(json.loads(result)["回執"]["value"], ["A", "B"])
        self.assertEqual(self.plugin.sdk.catalog is not None, self.catalog)
        self.assertEqual(self.plugin.client.DATA, self.root / "home/standalone/memory3")
        self.assertFalse((self.root / "unused").exists())

    def test_user_assistant_tool_and_snapshot(self):
        start_count = self.worker.count
        raw = "彩雲的箱號照這張。\r\n|貨名|箱號|\r\n|---|---|\r\n|海鹽|0058|  "
        response = "收到，還沒寄。"
        self.start(raw)
        self.assertEqual(self.ask()["hits"], [])
        payload = dict(
            self.args,
            turn_id="1",
            tool_name="terminal",
            tool_call_id="call-A",
            args={"command": "NO-COMMAND"},
            result="NO-OUTPUT",
            status="failed",
            error_message="NO-ERROR",
        )
        self.host.fire_hook("post_tool_call", payload)
        self.end(response)
        self.start("查上一輪", "2")
        packet = self.ask()
        self.assertEqual(packet["use"], "candidates_only")
        sid = packet["hits"][0]["sid"]
        self.assertIsInstance(sid, str)
        self.assertEqual(self.ask("trace", sid=sid)["text"], raw)
        self.assertEqual(
            self.ask("tables", sid=sid)["tables"][0]["rows"][0]["cells"], ["海鹽", "0058"]
        )
        rows = self.ask("episode", sid=sid)["events"]
        self.assertEqual([r["kind"] for r in rows], ["user", "tool_result", "assistant"])
        self.assertEqual(rows[1]["status"], "failed")
        self.assertEqual(rows[1]["coverage"], "metadata")
        self.assertEqual(self.ask("trace", sid=rows[2]["sid"])["text"], response)
        for canary in ("NO-COMMAND", "NO-OUTPUT", "NO-ERROR", "HISTORY-HIDDEN"):
            self.assertNotIn(canary, json.dumps(rows))
            self.assertFalse(self.ask(query=canary)["hits"])
        self.assertEqual(self.worker.count - start_count, 1)
        self.end("已查閱。", "2")
        self.assertEqual(self.ask()["status"], "unavailable")

    def test_no_task_fallback_or_snapshot_change(self):
        self.start("彩雲先用這批。")
        self.assertEqual(self.ask(task="unrelated")["status"], "unavailable")
        self.start("另一個任務也提到彩雲。", "2", task_id="parallel")
        self.assertEqual(self.ask(task=None)["status"], "unavailable")
        self.assertEqual(self.ask()["hits"], [])
        previous = self.ask(task="parallel")["hits"]
        self.assertEqual(len(previous), 1)
        self.assertEqual(self.ask("trace", sid=previous[0]["sid"])["status"], "unavailable")
        self.assertEqual(self.ask("episode")["status"], "invalid")

    def test_no_backfill_or_remote(self):
        with patch.object(self.worker, "ask", wraps=self.worker.ask) as calls:
            for platform in ("cli", "api_server", "web", "webchat", "telegram", "subagent"):
                self.start("彩雲", platform, platform=platform, sender_id="sender")
            self.start("彩雲", "child", parent_session_id="main")
            self.start("彩雲", "fork", parent_session_id="main", platform="subagent")
            self.start("彩雲", "", platform="desktop")
            self.start('{"request": "彩雲"}', "json")
            self.start("不要記住這個彩雲箱號", "skip")
            self.start("/private 彩雲", "private")
            self.plugin.hooks.set_work_focus(self.session, None, platform="desktop", retain=False)
            self.start("彩雲", "optout")
            self.assertFalse(calls.called)
            self.assertEqual(self.ask()["status"], "unavailable")

    def test_pause_during_turn(self):
        for marker in ("context-paused", "passive-paused", "experience5.enabled"):
            self.start("彩雲", marker)
            path = self.data / marker
            path.unlink() if marker == "experience5.enabled" else path.touch()
            with patch.object(self.worker, "ask", wraps=self.worker.ask) as calls:
                self.assertEqual(self.ask()["status"], "unavailable")
                self.end("不用補寫這段", marker)
                self.start("新的一輪", marker + "2")
                self.end("還在暫停", marker + "2")
                self.assertFalse(calls.called)
            path.touch() if marker == "experience5.enabled" else path.unlink()
        self.start("檢查範圍", "final")
        self.assertEqual(self.ask(query="不用補寫")["hits"], [])
        self.assertEqual(self.ask(query="還在暫停")["hits"], [])

    def test_no_json_change(self):
        self.start("彩雲這輪用機器格式")
        raw = '{"unique":"UNCHANGED-A1"}'
        event = dict(
            session_id=self.session,
            model="offline",
            platform="desktop",
            turn_id="1",
            response_text=raw,
        )
        self.assertEqual(self.host.fire_hook("transform_llm_output", event), [None])
        self.end(raw)
        self.start("查詢", "2")
        self.assertEqual(self.ask(query="UNCHANGED-A1")["hits"], [])

    def test_workspace_and_owner(self):
        original = self.session

        def use(sid, turn, sender, where):
            self.host = self.new_host(sid)
            focus = dict(workspace=where, object_id="O-101", field="label", version="v1")
            self.assertTrue(
                self.plugin.hooks.set_work_focus(sid, focus, platform="desktop", sender_id=sender)
            )
            self.start(
                "彩雲送到三號口" if turn == "1" else "查舊決定",
                turn,
                sender_id=sender,
                session_id=sid,
            )

        use(original, "1", "person", "sheet-a")
        self.end("收到")
        use(original + "-next", "2", "person", "sheet-a")
        packet = self.ask()
        sid = packet["hits"][0]["sid"]
        self.end("收到", "2", session_id=original + "-next")
        for turn, person, sheet in (("3", "someone", "sheet-a"), ("4", "person", "sheet-b")):
            use(original, turn, person, sheet)
            self.assertEqual(self.ask(project="sheet-a")["hits"], [])
            self.assertEqual(self.ask("trace", sid=sid)["status"], "unavailable")
            self.end("收到", turn)
        use(original + "-none", "1", "", "sheet-a")
        self.end("收到", "1", session_id=original + "-none")
        use(original + "-other", "2", "", "sheet-a")
        self.assertEqual(self.ask()["hits"], [])

    def test_interruption_profile_change_and_worker_error(self):
        with patch.object(self.worker, "ask", side_effect=TimeoutError()):
            self.start("彩雲暫時連不上")
            self.assertEqual(self.ask()["status"], "unavailable")
            self.end("繼續工作")
        self.start("彩雲換地方", "2")
        self.host.fire_hook("on_session_end", dict(self.args, turn_id="2", interrupted=True))
        self.assertEqual(self.ask()["status"], "unavailable")
        self.end("中斷後勿取用", "2")
        self.start("改另一個工作環境", "3")
        with patch.dict(os.environ, HERMES_HOME=str(self.root / "another")):
            self.assertEqual(self.ask()["status"], "unavailable")
        self.assertEqual(self.ask()["status"], "unavailable")


if __name__ == "__main__":
    unittest.main(verbosity=2)
