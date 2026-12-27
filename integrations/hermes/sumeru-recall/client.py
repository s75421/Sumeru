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


def dump(x):
    return json.dumps(x, ensure_ascii=False, separators=(",", ":"))


DATA = BASE / "standalone/memory3"
LOG = logging.getLogger(__name__)


def sha(x):
    return hashlib.sha256(x.encode("utf8")).hexdigest()


class Client:
    def __init__(self):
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
                        [str(PY), "-B", "-I", "-X", "utf8", "-m", "sumeru.bridge", "--pipe"],
                        stdin=subprocess.PIPE,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.DEVNULL,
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
                # Each observation has a stable key. Read operations may always be retried.
                once = subprocess.run(
                    [str(PY), "-B", "-I", "-X", "utf8", "-m", "sumeru.bridge"],
                    input=line,
                    capture_output=True,
                    timeout=timeout,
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
    if packet.get("error") or packet.get("continuity_error"):
        LOG.warning("Sumeru 4.0 operation incomplete %s", packet.get("error", "continuity"))
    return packet
