"""Enforce the dependency direction and check every internal import in the wheel."""

import ast
import importlib
import importlib.util
import sys
import unittest
from pathlib import Path

import sumeru


class ArchitectureTests(unittest.TestCase):
    def test_runtime_boundaries(self):
        root = Path(sumeru.__file__).parent
        for path in root.rglob("*.py"):
            rel = path.relative_to(root)
            with self.subTest(module=str(rel)):
                package = ".".join(("sumeru", *rel.parent.parts))
                for node in ast.walk(ast.parse(path.read_text("utf8"))):
                    if isinstance(node, ast.Import):
                        for alias in node.names:
                            self.assertNotRegex(
                                alias.name, r"^(?:sumeru(?:\d+|_next|_v01)|hermes_cli)(?:\.|$)"
                            )
                    if not isinstance(node, ast.ImportFrom):
                        continue
                    mod = importlib.util.resolve_name(
                        "." * node.level + (node.module or ""), package
                    )
                    self.assertNotRegex(mod, r"^(?:sumeru(?:\d+|_next|_v01)|hermes_cli)(?:\.|$)")
                    if not (mod == "sumeru" or mod.startswith("sumeru.")):
                        continue
                    if rel.parts[0] == "vault":
                        self.assertTrue(
                            mod.startswith("sumeru.vault")
                            or mod in {"sumeru.config", "sumeru._version"},
                            mod,
                        )
                    # The ONNX engine is the only module with non-stdlib dependencies.
                    if mod == "sumeru.vault.encoder" or mod == "sumeru.gui":
                        self.assertIsNotNone(importlib.util.find_spec(mod))
                        continue
                    target = importlib.import_module(mod)
                    for alias in node.names:
                        if not hasattr(target, alias.name):
                            importlib.import_module(mod + "." + alias.name)

    def test_base_does_not_import_optional_engines(self):
        import subprocess

        code = "import sumeru,sys; assert not {'numpy','onnxruntime','tkinter','hermes_cli'}.intersection(sys.modules)"
        subprocess.run([sys.executable, "-I", "-c", code], check=True)
