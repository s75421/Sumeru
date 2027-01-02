"""Validity projection. No model, directory walks, deletes or paths supplied by receipts.

The optional adapters are local code, separate from the lifetime protocol.
A View is scoped to one projection. A missing record never means a job succeeded.
"""

import hashlib
import json
import re
import stat
import time
from datetime import datetime
from pathlib import Path

STATES = frozenset(
    (
        "",
        "active",
        "lesson",
        "temporary",
        "disputed",
        "disproved",
        "retired",
        "closed",
        "superseded",
    )
)
INACTIVE = STATES - {"", "active", "lesson", "temporary"}
# Only a registered namespace with a globally unique, full reference can be
# tested in unstructured text. Short keys must be bound to tool and workspace.
ID32 = re.compile(r"(?<![0-9a-zA-Z])[0-9a-fA-F]{32}(?![0-9a-zA-Z])")


MAX_FILES = 48
MAX_SIZE = 16384


def instant(value):
    if not isinstance(value, str) or not 10 <= len(value) <= 64:
        raise ValueError("timezone-aware expiry required")
    t = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if t.tzinfo is None or t.utcoffset() is None:
        raise ValueError("timezone-aware expiry required")
    return t.timestamp()


def lifetime(meta, now=None):
    life = meta.get("life", "")
    if not isinstance(life, str) or life not in STATES:
        return "uncertain"
    if life in INACTIVE:
        return life
    until = meta.get("expires_at", "")
    if until != "" or life == "temporary":
        try:
            if instant(until) <= (time.time() if now is None else now):
                return "expired"
        except (ValueError, OSError, OverflowError, TypeError):
            return "uncertain"
    return ""


def unique(items):
    if len(items) != len(dict(items)):
        raise ValueError("duplicate field")
    return dict(items)


def safe_stat(p, *, directory=False):
    s = p.lstat()
    if getattr(s, "st_file_attributes", 0) & getattr(
        stat, "FILE_ATTRIBUTE_REPARSE_POINT", 1024
    ) or (
        not stat.S_ISDIR(s.st_mode)
        if directory
        else not stat.S_ISREG(s.st_mode) or s.st_nlink != 1 or s.st_size > MAX_SIZE
    ):
        raise ValueError("unsuitable source")
    return s.st_dev, s.st_ino, s.st_mtime_ns, s.st_size


class Records:
    """Optional trusted host registry. Hashed names bind all three fields."""

    def __init__(self, root):
        self.root = Path(root)

    def key(self, ref, tool, workspace):
        fields = [tool, workspace, ref]
        blob = json.dumps(fields, ensure_ascii=False, separators=(",", ":")).encode("utf8")
        return hashlib.sha256(blob).hexdigest()

    def read(self, row, ref, tool, workspace, now):
        if (row.get("tool"), row.get("workspace"), row.get("object")) != (tool, workspace, ref):
            return "uncertain"
        if not row.get("source") or "life" not in row:
            return "uncertain"
        return lifetime(row, now)


class View:
    def __init__(self, *, root=None, sources=None, now=None):
        self.now = now
        self.sources = sources or {}
        self.local = Records(root) if root is not None else None
        self.cache = {}
        self.roots = {}
        self.probes = 0

    def _read(self, src, key, ref, tool, workspace):
        root = src.root
        if root not in self.roots:
            try:
                if not root.is_absolute() or ".." in root.parts:
                    raise ValueError("source path")
                for part in (root, *root.parents):
                    safe_stat(part, directory=True)
                self.roots[root] = True
            except (ValueError, OSError):
                self.roots[root] = False
        if not self.roots[root]:
            return "uncertain"
        path = root / (key + ".json")
        try:
            before = safe_stat(path)
        except FileNotFoundError:
            # The binding exists and has no record for this key.
            return "" if root.is_dir() else "uncertain"
        with path.open("rb") as f:
            data = f.read(MAX_SIZE + 1)
        if len(data) != before[-1] or before != safe_stat(path):
            return "uncertain"
        row = json.loads(data, object_pairs_hook=unique)
        if not isinstance(row, dict):
            return "uncertain"
        return src.read(row, ref, tool, workspace, self.now)

    def reason(self, ref, tool, workspace=""):
        if not (
            isinstance(tool, str) and isinstance(ref, str) and ref and isinstance(workspace, str)
        ):
            return ""
        src = self.sources.get(tool, self.local)
        if not src:
            return ""
        key = src.key(ref, tool, workspace)
        if not key:
            return ""
        slot = (src, key)
        if slot not in self.cache:
            if self.probes >= MAX_FILES:
                return "uncertain"
            self.probes += 1
            try:
                self.cache[slot] = self._read(src, key, ref, tool, workspace)
            except (OSError, ValueError, TypeError, RecursionError, OverflowError):
                self.cache[slot] = "uncertain"
        return self.cache[slot]

    def meta_reason(self, meta):
        why = lifetime(meta, self.now)
        if why or meta.get("life") == "lesson":
            return why
        return self.reason(meta.get("object"), meta.get("tool"), meta.get("scope", ""))

    def text_reason(self, text):
        if not self.local or not isinstance(text, str) or len(text) < 32:
            return ""
        for m in ID32.finditer(text):
            why = self.reason(m[0], "")
            # An unattached GUID is not necessarily a ticket. Uncertainty
            # can suppress a typed work state, never unrelated free text.
            if why and why != "uncertain":
                return why
        return ""
