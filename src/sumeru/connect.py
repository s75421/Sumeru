"""Opt-in, per-profile Hermes connection. No global environment or gateway changes."""

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

from .config import data_home

NAME = "sumeru-recall"
LINK = "sumeru-link.json"


def candidates():
    roots = []
    for key, extra in (("HERMES_HOME", ""), ("LOCALAPPDATA", "hermes")):
        if os.environ.get(key):
            roots.append(Path(os.environ[key]) / extra)
    roots.append(Path.home() / ".hermes")
    found = []
    for path in roots:
        root = path.resolve()
        for item in [root, *sorted((root / "profiles").glob("*"))]:
            if item not in found and ((item / "config.yaml").is_file() or (item / LINK).is_file()):
                found.append(item)
    return found


def interpreter(profile):
    roots = [profile]
    if profile.parent.name == "profiles":
        roots.append(profile.parent.parent)
    if os.environ.get("LOCALAPPDATA"):
        roots.append(Path(os.environ["LOCALAPPDATA"]) / "hermes")
    roots.append(Path.home() / ".hermes")
    for root in roots:
        for base in (root / "hermes-agent", root):
            for env in ("venv", ".venv"):
                path = base / env / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
                if path.is_file():
                    return path.absolute()


def runtime():
    exe = Path(sys.executable).absolute()
    return exe.with_name("python.exe") if exe.name.lower() == "pythonw.exe" else exe


def source():
    for root in (runtime().parent.parent, Path(__file__).resolve().parents[2]):
        folder = root / "integrations" / "hermes" / NAME
        if (folder / "sdk.py").is_file() and (folder / "plugin.yaml").is_file():
            return folder
    raise FileNotFoundError("Adapter missing. Use the Windows setup or the complete source tree.")


def read(path):
    return path.read_bytes() if path.exists() else None


def atomic(path, content):
    if content is None:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + "." + uuid.uuid4().hex)
    tmp.write_bytes(content)
    os.replace(tmp, path)


def record(obj):
    return json.dumps(obj, ensure_ascii=False, indent=2).encode("utf8")


def fingerprint(root):
    return {
        str(f.relative_to(root)): hashlib.sha256(f.read_bytes()).hexdigest()
        for f in sorted(root.rglob("*"))
        if f.is_file() and "__pycache__" not in f.parts
    }


def call(python, home, *command):
    env = dict(
        os.environ,
        HERMES_HOME=str(home),
        HERMES_DISABLE_LAZY_INSTALLS="1",
        PYTHONUTF8="1",
        PYTHONDONTWRITEBYTECODE="1",
    )
    for key in (
        "HERMES_PROFILE",
        "HERMES_PROFILE_NAME",
        "SUMERU_HOME",
        "SUMERU_PYTHON",
        "SUMERU_MODELS",
        "SUMERU_LIBRARY",
    ):
        env.pop(key, None)
    proc = subprocess.run(
        [str(python), "-I", "-B", "-X", "utf8", *command],
        cwd=home,
        env=env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        timeout=75,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if proc.returncode:
        message = (proc.stderr or proc.stdout).decode("utf8", "replace").strip().splitlines()
        raise RuntimeError("Hermes: " + (message[-1][:220] if message else str(proc.returncode)))
    return proc.stdout


PROBE = r"""
import hermes_bootstrap, sys, pathlib, json
from hermes_cli.plugins import discover_plugins
from tools.registry import registry
discover_plugins()
profile=pathlib.Path(sys.argv[1])
entry=registry.get_entry("sumeru_recall")
if not entry: raise RuntimeError("sumeru_recall missing in the selected Hermes profile")
m=next((v for n,v in list(sys.modules.items()) if n.endswith(".client") and hasattr(v,"CLIENT")
 and pathlib.Path(v.__file__).resolve().parent==profile/"plugins"/"sumeru-recall"),None)
if not m or m.BASE!=pathlib.Path(sys.argv[2]) or pathlib.Path(m.PY)!=pathlib.Path(sys.argv[3]):
 raise RuntimeError("Profile or Sumeru runtime mismatch")
try:
 result=json.loads(registry.dispatch("sumeru_recall",dict(needed_fact="sort",concept=dict(op="sort",table="代號,金額\nT,25\nA,4",source="demo",key="代號",field="金額"))))
 if result.get("回執",{}).get("value")!=["A","T"]: raise RuntimeError("Unexpected worker result")
 print("SUMERU_41_OK")
finally: m.CLIENT.close()
"""


def verify(home, python):
    check = call(python, home, "-c", PROBE, str(home), str(data_home()), str(runtime()))
    if b"SUMERU_41_OK" not in check.splitlines():
        raise RuntimeError("Hermes did not confirm the worker.")
    return "OK"


def config_update(home, python, src, before, enable):
    # Use Hermes' own CLI in a disposable profile. Commit only the resulting config.
    with tempfile.TemporaryDirectory(prefix="sumeru-link-") as temp:
        stage = Path(temp)
        shutil.copytree(
            src, stage / "plugins" / NAME, ignore=shutil.ignore_patterns("__pycache__", "*.pyc")
        )
        cfg = stage / "config.yaml"
        atomic(cfg, before)
        flags = ["enable", NAME, "--no-allow-tool-override"] if enable else ["disable", NAME]
        call(python, stage, "-m", "hermes_cli.main", "plugins", *flags)
        after = cfg.read_bytes()
        if not after:
            raise RuntimeError("Empty Hermes configuration")
        return after


def statefile(home):
    return (
        data_home()
        / "connections"
        / (hashlib.sha256(str(home).casefold().encode()).hexdigest() + ".json")
    )


def connect(home, python, replace=False):
    home = Path(home).resolve()
    if not python or not Path(python).is_file():
        raise FileNotFoundError("Select the Hermes Python interpreter.")
    python = Path(python).absolute()
    plug = home / "plugins" / NAME
    cfg = home / "config.yaml"
    link = home / LINK
    state = statefile(home)
    if state.exists():
        return verify(home, python)
    if (
        not cfg.is_file()
        or cfg.is_symlink()
        or plug.is_symlink()
        or (link.exists() and not (replace and plug.is_dir() and link.is_file()))
        or link.is_symlink()
    ):
        raise RuntimeError("Check config.yaml, existing link or symbolic links in this profile.")
    if plug.exists() and (not replace or not plug.is_dir()):
        raise FileExistsError("Existing adapter. Confirm backup before connecting.")
    prior = read(link)
    if prior is not None:
        previous = json.loads(prior)
        if (
            not isinstance(previous, dict)
            or previous.get("schema") != 1
            or not all(
                isinstance(previous.get(k), str) and previous[k] for k in ("home", "python", "id")
            )
            or uuid.UUID(hex=previous["id"]).hex != previous["id"]
        ):
            raise RuntimeError("Unknown adapter link. Check the selected profile.")
    src = source()
    before = cfg.read_bytes()
    after = config_update(home, python, src, before, True)
    key = uuid.uuid4().hex
    folder = home / ".sumeru-backups" / key
    folder.mkdir(parents=True)
    atomic(folder / "config.before", before)
    atomic(folder / "config.enabled", after)
    payload = record(dict(schema=1, id=key, python=str(runtime()), home=str(data_home())))
    atomic(folder / "link", payload)
    if prior is not None:
        atomic(folder / "link.before", prior)
    incoming = folder / "new"
    shutil.copytree(src, incoming, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    meta = dict(profile=str(home), hermes=str(python), id=key, files=fingerprint(incoming))
    plug.parent.mkdir(parents=True, exist_ok=True)
    if cfg.read_bytes() != before or read(link) != prior:
        raise RuntimeError("Hermes changed. Please retry.")
    if plug.exists():
        if not replace:
            raise FileExistsError(plug)
        os.replace(plug, folder / "previous")
    try:
        os.replace(incoming, plug)
        atomic(link, payload)
        atomic(cfg, after)
        verify(home, python)
        atomic(state, record(meta))
    except Exception:
        if read(cfg) == after:
            atomic(cfg, before)
        if read(link) == payload:
            atomic(link, prior)
        if not incoming.exists() and plug.exists():
            os.replace(plug, folder / "failed")
        if (folder / "previous").exists():
            os.replace(folder / "previous", plug)
        raise
    return "OK"


def disconnect(home):
    home = Path(home).resolve()
    state = statefile(home)
    meta = json.loads(state.read_bytes())
    token = uuid.UUID(hex=meta["id"]).hex
    folder = home / ".sumeru-backups" / token
    plug = home / "plugins" / NAME
    link = home / LINK
    cfg = home / "config.yaml"
    if (
        meta["profile"] != str(home)
        or read(link) != (folder / "link").read_bytes()
        or cfg.is_symlink()
        or plug.is_symlink()
        or fingerprint(plug) != meta["files"]
    ):
        raise RuntimeError("Profile, adapter or link changed. Backup: " + str(folder))
    current = cfg.read_bytes()
    old = (folder / "config.before").read_bytes()
    enabled = (folder / "config.enabled").read_bytes()
    if current == enabled:
        target = old
    elif old == enabled:
        target = current
    elif (folder / "previous").exists():
        raise RuntimeError("Configuration changed since replacing a plugin. Backup: " + str(folder))
    else:
        target = config_update(home, meta["hermes"], plug, current, False)
    if current != cfg.read_bytes():
        raise RuntimeError("Hermes changed. Please retry.")
    atomic(folder / "config.at-detach", current)
    os.replace(plug, folder / "detached")
    try:
        if (folder / "previous").exists():
            os.replace(folder / "previous", plug)
        atomic(cfg, target)
        os.replace(link, folder / "detached-link")
        if (folder / "link.before").is_file():
            atomic(link, (folder / "link.before").read_bytes())
        state.unlink()
    except Exception:
        if (folder / "detached-link").exists():
            os.replace(folder / "detached-link", link)
        if read(cfg) == target:
            atomic(cfg, current)
        if plug.exists():
            os.replace(plug, folder / "previous")
        os.replace(folder / "detached", plug)
        raise
    return "OK"
