"""Isolated UTF-8 worker transport and installation paths."""

import atexit
import hashlib
import json
import logging
import os
import queue
import subprocess
import sys
import threading
from pathlib import Path

BASE = Path(os.environ.get("SUMERU_HOME") or Path.home() / ".sumeru").expanduser().resolve()
PY = os.environ.get("SUMERU_PYTHON") or sys.executable


PROFILE = Path(__file__).resolve().parents[2]
LINK = PROFILE / "sumeru-link.json"
if Path(__file__).resolve().parent.parent.name == "plugins" and LINK.is_file():
    settings = json.loads(LINK.read_text(encoding="utf-8"))
    if settings.get("schema") != 1:
        raise ValueError("Unknown Sumeru link format")
    BASE = Path(settings["home"])
    PY = Path(settings["python"])
    if not BASE.is_absolute() or not PY.is_absolute() or not PY.is_file():
        raise ValueError("Sumeru runtime missing. Reconnect in the desktop app.")


def dump(x):
    return json.dumps(x, ensure_ascii=False, separators=(",", ":"))


DATA = BASE / "standalone/memory3"
LOG = logging.getLogger(__name__)


def sha(x):
    return hashlib.sha256(x.encode("utf8")).hexdigest()


def environment():
    env = dict(os.environ)
    env.pop("SUMERU_HERMES_PROFILE", None)
    if Path(__file__).resolve().parent.parent.name == "plugins" and LINK.is_file():
        env.update(
            SUMERU_HERMES_PROFILE=str(PROFILE),
            SUMERU_HOME=str(BASE),
            SUMERU_MODELS=str(BASE / "standalone" / "models"),
            SUMERU_LIBRARY=str(BASE / "library"),
        )
    return env


class Client:
    def __init__(self, module="sumeru.bridge", *, retry=True):
        self.module = module
        self.retry = retry
        self.lock = threading.RLock()
        self.proc = None
        self.count = 0

    def close(self):
        with self.lock:
            proc = self.proc
            self.proc = None
            if not proc:
                return
            try:
                proc.stdin.close()
                proc.wait(timeout=0.8)
            except Exception:
                try:
                    proc.kill()
                    proc.wait(timeout=1)
                except Exception:
                    pass
            try:
                proc.stdout.close()
            except Exception:
                pass

    def ask(self, line, timeout):
        if not self.lock.acquire(timeout=timeout):
            raise TimeoutError()
        try:
            try:
                if not self.proc or self.proc.poll() is not None:
                    self.close()
                    self.proc = subprocess.Popen(
                        [str(PY), "-B", "-I", "-X", "utf8", "-m", self.module, "--pipe"],
                        stdin=subprocess.PIPE,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.DEVNULL,
                        env=environment(),
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                        bufsize=65536,
                    )
                    self.count += 1
                proc = self.proc
                result = queue.Queue(maxsize=1)

                def exchange():
                    try:
                        wire = memoryview(line + b"\n")
                        while wire:
                            n = proc.stdin.write(wire)
                            if not n:
                                raise EOFError()
                            wire = wire[n:]
                        proc.stdin.flush()
                        result.put(proc.stdout.readline())
                    except Exception:
                        result.put(b"")

                threading.Thread(target=exchange, daemon=True).start()
                raw = result.get(timeout=timeout)
                if not raw:
                    raise EOFError()
                return json.loads(raw)
            except Exception:
                if self.proc and self.proc.poll() is None:
                    try:
                        self.proc.kill()
                    except Exception:
                        pass
                self.close()
                if not self.retry:
                    raise
                # Each observation has a stable key. Read operations may always be retried.
                once = subprocess.run(
                    [str(PY), "-B", "-I", "-X", "utf8", "-m", self.module],
                    input=line,
                    capture_output=True,
                    timeout=timeout,
                    env=environment(),
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                if once.returncode:
                    raise RuntimeError("worker failed")
                return json.loads(once.stdout)
        finally:
            self.lock.release()


CLIENT = Client()
atexit.register(CLIENT.close)


def run(payload):
    packet = CLIENT.ask(
        dump(dict(payload, data=str(DATA))).encode("utf8"),
        5 if "event" in payload or "timeline" in payload else 24,
    )
    if packet.get("evidence_issue"):
        LOG.warning("Sumeru evidence unavailable %s", packet["evidence_issue"])
    if packet.get("error") or packet.get("continuity_error"):
        LOG.warning("Sumeru operation incomplete %s", packet.get("error", "continuity"))
    return packet
