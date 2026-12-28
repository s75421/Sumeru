"""Local inventory only. No plugin imports, network requests, database or .env access."""

import argparse
import json
import re
import sys
from pathlib import Path

try:
    import yaml
except ModuleNotFoundError:
    sys.exit(
        "Optional inventory needs a Python environment with PyYAML. No changes made."
    )


def names(x):
    if not isinstance(x, list):
        return []
    return [
        s for s in x if isinstance(s, str) and re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", s)
    ]


def read(p):
    if p.is_symlink() or not p.is_file() or p.stat().st_size > 2_000_000:
        raise ValueError("unsupported input")

    v = yaml.safe_load(p.read_bytes())
    if not isinstance(v, dict):
        raise TypeError("expected YAML map")
    return v


def inspect(home):
    config = read(home / "config.yaml")
    defs = config.get("plugins") or {}
    active = set(names(defs.get("enabled"))) - set(names(defs.get("disabled")))
    adapters = sorted(n for n in active if n.startswith("sumeru-"))
    report = {"configured_sumeru": adapters, "warnings": [], "declared_overlaps": {}}
    if len(adapters) > 1:
        report["warnings"].append(
            "Multiple Sumeru entries. Check for stale routing before making changes."
        )
    if (
        "sumeru-recall" in active
        and not (home / "plugins/sumeru-recall/plugin.yaml").is_file()
    ):
        report["warnings"].append(
            "Configured adapter is missing from the profile plugin folder."
        )
    for section, key in (("context", "engine"), ("memory", "provider")):
        value = (config.get(section) or {}).get(key)
        report[section] = value if names([value]) else "unspecified or custom"
    if report["context"] == "lcm":
        report["warnings"].append(
            "Test compaction and continuation in a disposable profile."
        )
    if report["memory"] == "chronicle":
        report["warnings"].append(
            "Compare the actual prefetch with the other retrieved quotes."
        )
    hooks = {
        "pre_llm_call",
        "post_llm_call",
        "post_compaction",
        "transform_llm_output",
        "transform_tool_result",
        "subagent_start",
        "subagent_stop",
        "post_tool_call",
    }
    unknown = 0
    for plugin in sorted(active):
        if plugin in (".", ".."):
            continue
        p = home / "plugins" / plugin / "plugin.yaml"
        if not p.resolve().is_relative_to((home / "plugins").resolve()):
            unknown += 1
            continue
        try:
            data = read(p)
        except (
            OSError,
            ValueError,
            TypeError,
            AttributeError,
            RecursionError,
            yaml.YAMLError,
        ):
            unknown += 1
            continue
        for key in hooks.intersection(names(data.get("provides_hooks"))):
            report["declared_overlaps"].setdefault(key, []).append(plugin)
    report["declared_overlaps"] = {
        k: v for k, v in sorted(report["declared_overlaps"].items()) if len(v) > 1
    }
    report["unreadable_or_external_manifests"] = unknown
    report["scope"] = (
        "Explicit local plugin declarations only. Shared hooks do not establish a conflict. Absence does not establish safety."
    )
    return report


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("profile", type=Path)
    try:
        print(
            json.dumps(inspect(p.parse_args().profile.expanduser().resolve()), indent=2)
        )
    except ModuleNotFoundError:
        sys.exit(
            "Optional inventory needs a Python environment with PyYAML. No changes made."
        )
    except (
        OSError,
        ValueError,
        TypeError,
        AttributeError,
        RecursionError,
        yaml.YAMLError,
    ):
        sys.exit(
            "Cannot inventory this profile. Check config.yaml locally. No changes made."
        )
