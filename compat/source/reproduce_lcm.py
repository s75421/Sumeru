"""Offline LCM 0.20.0 cursor probe. Python 3.11+.

Run in a fresh process: python -I -B -S reproduce_lcm.py PATH_TO_HERMES_LCM

Exercises the actual LCM engine and SQLite store. The host interface and
summarizer are fixtures. No Hermes install, live conversation or model required.
Exit 0 = exact round trip. Exit 1 = mismatch. Exit 2 = unsupported/inconclusive.
"""

import argparse
import copy
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import types


ENGINES = {
    "df91ca4e37d204e95e1646e2f5944008d0f96b765b13ad3241ad917c88c41259": "upstream",
    "d859afc27acc3672f00847abc18b372046b1259bddaa65da8f975cd3c2728867": "optional-patch",
}
# SHA256 of the concatenation of name + NUL + binary SHA256, sorted by
# filename, for the other 42 top-level .py files at upstream tag v0.20.0.
SUPPORT = "bf69adddc558186b239ffdf4c91f5ce89205eb061dd40448514fb0ce115b355f"


def copy_verified(src, dest):
    digest = hashlib.sha256()
    variant = None
    for file in sorted(src.glob("*.py"), key=lambda p: p.name):
        if file.is_symlink() or not file.is_file():
            raise ValueError("Use a clean checkout containing ordinary Python files.")
        data = file.read_bytes().replace(b"\r\n", b"\n")
        code = hashlib.sha256(data)
        if file.name == "engine.py":
            variant = ENGINES.get(code.hexdigest())
        else:
            digest.update(file.name.encode("utf8") + b"\0" + code.digest())
        (dest / file.name).write_bytes(data)
    if variant is None or digest.hexdigest() != SUPPORT:
        raise ValueError("Unsupported source. Use a clean v0.20.0 tree or the exact optional patch.")
    return variant


def isolate(root):
    # Test-process-only guards against accidental external effects.
    for key in list(os.environ):
        if key.upper() not in {"PATH", "SYSTEMROOT", "WINDIR", "SYSTEMDRIVE", "PATHEXT"}:
            del os.environ[key]
    for key in ("HOME", "USERPROFILE", "LOCALAPPDATA", "APPDATA", "TMPDIR",
                "TEMP", "TMP", "HERMES_HOME", "XDG_CONFIG_HOME", "XDG_CACHE_HOME"):
        os.environ[key] = str(root)
    os.environ["HERMES_DISABLE_LAZY_INSTALLS"] = "1"
    os.environ["HF_HUB_OFFLINE"] = "1"
    tempfile.tempdir = str(root)
    sys.dont_write_bytecode = True

    def guard(event, args):
        if event.startswith(("socket.", "subprocess.", "os.exec", "os.spawn",
                             "os.posix_spawn", "os.startfile", "os.system", "os.fork")):
            raise OSError("External action disabled inside the offline probe.")
        if event == "sqlite3.connect" and str(args[0]) != ":memory:":
            if not Path(args[0]).resolve().is_relative_to(root):
                raise OSError("Database outside temporary directory.")
        if event == "open" and isinstance(args[0], (str, bytes)):
            write = args[2] & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND)
            if write and not Path(os.fsdecode(args[0])).resolve().is_relative_to(root):
                raise OSError("Unexpected write outside temporary directory.")

    sys.addaudithook(guard)
    sys.path.insert(0, str(root))
    # Only the abstract host base class is needed for this direct lifecycle test.
    agent = types.ModuleType("agent")
    agent.__path__ = []
    agent.context_engine = types.ModuleType("agent.context_engine")
    agent.context_engine.ContextEngine = object
    sys.modules["agent"] = agent
    sys.modules["agent.context_engine"] = agent.context_engine


def trial(root, rotate):
    from hermes_lcm import engine, tokens
    from hermes_lcm.config import LCMConfig

    tokens._encoder_ready = True
    tokens._encoder = None
    engine.summarize_with_escalation = lambda **kw: (
        "Fixed digest.\nExpand for details about: fixture", 1
    )
    db = root / ("rotate.db" if rotate else "same.db")
    config = LCMConfig(database_path=str(db), fresh_tail_count=4, leaf_chunk_tokens=500)
    instance = engine.LCMEngine(config=config, hermes_home=str(root))
    sid = "example"
    child = "example-next" if rotate else sid

    def stored(session):
        conn = sqlite3.connect(db)
        try:
            return conn.execute(
                "SELECT role,content FROM messages WHERE session_id=? ORDER BY store_id",
                (session,),
            ).fetchall()
        finally:
            conn.close()

    try:
        instance.on_session_start(sid, platform="cli", context_length=96000, conversation_id=sid)
        old = [{"role": "system", "content": "System."}]
        for i in range(15):
            for role in ("user", "assistant"):
                old.append({"role": role, "content": f"{role}-{i} " + "context " * 100})
        old[13:15] = copy.deepcopy(old[7:9])  # genuine repetition, keep both
        active = instance.compress(old, current_tokens=29000)
        if not 0 < len(active) < len(old):
            raise RuntimeError("Compaction did not shorten the input.")
        # Mirror a host flushing a copy of the pre-compression transcript.
        instance.on_session_end(sid, copy.deepcopy(old))
        first = stored(sid)
        instance.on_session_start(
            child, platform="cli", context_length=96000, conversation_id=sid,
            boundary_reason="compression", old_session_id=sid,
        )
        extra = []
        for _ in range(9):
            extra += [{"role": "user", "content": "Same instruction again."},
                      {"role": "assistant", "content": "Acknowledged."}]
            instance.ingest(active + extra)
            instance.ingest(copy.deepcopy(active + extra))
        final = stored(sid) + (stored(child) if rotate else [])
        expected = [(message["role"], message["content"]) for message in old + extra]
        return {
            "boundary": "rotation" if rotate else "in-place",
            "original": len(old), "compressed": len(active), "after_flush": len(first),
            "expected_final": len(expected), "actual_final": len(final),
            "exact_order_and_content": first == expected[:len(old)] and final == expected,
        }
    finally:
        instance.shutdown()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("lcm_source", type=Path)
    src = parser.parse_args().lcm_source.resolve(strict=True)
    if sys.version_info < (3, 11) or not sys.flags.isolated or not sys.flags.no_site:
        raise ValueError("Run with Python 3.11+ and -I -B -S in a new process.")
    cwd = Path.cwd()
    with tempfile.TemporaryDirectory(prefix="lcm-cursor-") as tmp:
        root = Path(tmp).resolve()
        package = root / "hermes_lcm"
        package.mkdir()
        version = copy_verified(src, package)
        try:
            os.chdir(root)
            isolate(root)
            rows = [trial(root, rotate) for rotate in (False, True)]
        finally:
            os.chdir(cwd)
    print(json.dumps({"variant": version, "trials": rows}, indent=2))
    return int(not all(r["exact_order_and_content"] for r in rows))


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print("Inconclusive:", type(exc).__name__, exc, file=sys.stderr)
        raise SystemExit(2)
