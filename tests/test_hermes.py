"""Use the real adapter and worker, with a temporary host registration context."""

import importlib.util
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from sumeru import Memory

PLUGIN = Path(__file__).resolve().parents[1] / "integrations/hermes/sumeru-recall"


class Host:
    def __init__(self):
        self.hooks = {}
        self.tools = {}

    def register_tool(self, **kwargs):
        self.tools[kwargs["name"]] = kwargs["handler"]

    def register_hook(self, name, callback):
        self.hooks.setdefault(name, []).append(callback)

    def on_unload(self, callback):
        self.stop = callback


class AdapterTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        env = patch.dict(
            os.environ,
            SUMERU_HOME=str(self.home),
            SUMERU_PYTHON=sys.executable,
            SUMERU_MODELS=str(self.home / "models"),
        )
        env.start()
        self.addCleanup(env.stop)
        name = "sumeru_test_" + uuid4().hex
        spec = importlib.util.spec_from_file_location(
            name, PLUGIN / "host.py", submodule_search_locations=[str(PLUGIN)]
        )
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module

        def remove_modules():
            for key in list(sys.modules):
                if key == name or key.startswith(name + "."):
                    sys.modules.pop(key)

        self.addCleanup(remove_modules)
        spec.loader.exec_module(module)
        self.host = Host()
        module.register_legacy(self.host)
        self.addCleanup(self.host.stop)
        self.worker = sys.modules[name + ".client"]

    def test_manifest_and_sort(self):
        declared = (PLUGIN / "plugin.yaml").read_text("utf8").split("provides_hooks:")[1]
        self.assertEqual(
            set(self.host.hooks),
            {s.strip()[2:] for s in declared.splitlines() if s.strip().startswith("- ")},
        )
        request = dict(
            op="sort", table="代號,金額\nT,25\nA,4", source="打樣", key="代號", field="金額"
        )
        result = json.loads(
            self.host.tools["sumeru_recall"](dict(needed_fact="排序", concept=request))
        )
        self.assertEqual(result["回執"]["value"], ["A", "T"])

        def run(**args):
            return self.worker.run(dict(concept=args))

        template = run(op="compile_template", request=request, receipt=result["回執"])
        self.assertTrue(template["ok"])
        material = dict(source="下一批", table="金額,代號\n4,U\n2,F")
        r = run(
            op="apply_template",
            material=material,
            template=template,
            expected_digest=template["digest"],
        )
        self.assertEqual(r["回執"]["value"], ["F", "U"])
        self.assertFalse(run(**dict(request, table="代號,金額\nA,2\nA,4"))["ok"])

    def test_compaction_and_explicit_omission(self):
        hooks = self.host.hooks

        def ask(session, txt):
            i = uuid4().hex
            answer = (
                hooks["pre_llm_call"][0](
                    session_id=session,
                    task_id=i,
                    turn_id=i,
                    user_message=txt,
                    platform="cli",
                    sender_id="demo",
                    model="test-A",
                )
                or {}
            )
            hooks["post_llm_call"][0](session, i, assistant_response="")
            return answer.get("context", "")

        ask("s1", "舊表，代碼和箱號。\nA-4841 0101\nA-484 0333")
        ask("s1", "新表，代碼和箱號。\nA-484 1234")
        ask("s1", "新表取消，整份作廢，先不要出貨。")
        hooks["post_compaction"][0](session_id="s2", old_session_id="s1")
        self.assertIn("作廢", ask("s2", "新表 A-484 的箱號是多少？"))
        ask("s2", "不要記 97431102")
        self.assertNotIn("97431102", ask("s2", "我說過什麼編號？"))
        self.host.stop()
        with Memory(next(self.home.glob("standalone/memory3/passive/cli*.sqlite3"))) as m:
            self.assertGreaterEqual(m.store.one("select count(*) from seal38"), 4)
            self.assertFalse(
                m.store.one("select count(*) from agent37 where body like '%97431102%'")
            )
