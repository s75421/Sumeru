"""Local, scoped records of matched interventions and reviewer controls.

An application supplies observations and stable receipt references. Nothing in
this module runs a model, changes a prompt, or promotes an outcome to a fact.
"""

from __future__ import annotations

import json
import math
import sqlite3
from contextlib import contextmanager
from pathlib import Path

_APP_ID = 0x53455831
_CONTROLS = ("known", "repeat", "reverse")


def _text(s, name, size=512):
    if not isinstance(s, str) or not s.strip() or "\0" in s or len(s.encode()) > size:
        raise ValueError(f"invalid {name}")
    return s


def _window(limit, upper=8192):
    if type(limit) is not int or not 1 <= limit <= upper:
        raise ValueError(f"limit must be 1 through {upper}")


def _arm(value, model, reviewer):
    required = {"input", "output", "ok"}
    allowed = required | {"ms", "tokens", "model", "reviewer", "memory"}
    if not isinstance(value, dict) or not required <= value.keys() <= allowed:
        raise ValueError("expected input, output, ok and optional run metadata")
    for key in ("input", "output", "memory"):
        if key in value:
            _text(value[key], key, 2048)
    if value.get("model", model) != model or value.get("reviewer", reviewer) != reviewer:
        raise ValueError("model and reviewer versions must agree with the study scope")
    if value["ok"] is not None and type(value["ok"]) is not bool:
        raise ValueError("ok must be True, False or None")
    for key, valid in (("tokens", (int,)), ("ms", (int, float))):
        if key in value:
            n = value[key]
            if type(n) not in valid or not 0 <= n <= 2**53 - 1 or not math.isfinite(n):
                raise ValueError(f"invalid {key}")
    return value


class Experience:
    """Open a separate SQLite journal, using one instance per thread and scope."""

    def __init__(self, path, *, actor: str, workspace: str, model: str, reviewer: str):
        keys = (
            _text(actor, "actor"),
            _text(workspace, "workspace", 2048),
            _text(model, "model"),
            _text(reviewer, "reviewer"),
        )
        self._model = model
        self._reviewer = reviewer
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        db = self._db = sqlite3.connect(path, isolation_level=None, timeout=5)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA cache_size=-1024")
            db.execute("PRAGMA synchronous=FULL")
            if not db.execute("PRAGMA application_id").fetchone()[0]:
                self._initialize()
            if (
                db.execute("PRAGMA application_id").fetchone()[0] != _APP_ID
                or db.execute("PRAGMA user_version").fetchone()[0] != 1
            ):
                raise ValueError("expected a Sumeru experience database")
            db.execute("PRAGMA journal_mode=WAL")
            sql = "SELECT id FROM scopes WHERE actor=? AND workspace=? AND model=? AND reviewer=?"
            row = db.execute(sql, keys).fetchone()
            if row is None:
                db.execute("INSERT OR IGNORE INTO scopes VALUES(NULL,?,?,?,?)", keys)
                row = db.execute(sql, keys).fetchone()
            self._scope = row[0]
        except BaseException:
            db.close()
            raise

    def _initialize(self):
        with self.batch():
            db = self._db
            if db.execute("PRAGMA application_id").fetchone()[0]:
                return
            if (
                db.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone()
                or db.execute("PRAGMA user_version").fetchone()[0]
            ):
                raise ValueError("expected an empty experience database")
            db.execute("""CREATE TABLE scopes (
                id INTEGER PRIMARY KEY, actor TEXT NOT NULL, workspace TEXT NOT NULL,
                model TEXT NOT NULL, reviewer TEXT NOT NULL,
                UNIQUE(actor,workspace,model,reviewer))""")
            db.execute("""CREATE TABLE observations (
                seq INTEGER PRIMARY KEY, scope INTEGER NOT NULL, name TEXT NOT NULL,
                context TEXT NOT NULL, intervention TEXT NOT NULL, payload TEXT NOT NULL,
                UNIQUE(scope,name))""")
            db.execute("CREATE INDEX study ON observations(scope,context,intervention,seq)")
            db.execute("CREATE INDEX stream ON observations(scope,seq)")
            db.execute(f"PRAGMA application_id={_APP_ID}")
            db.execute("PRAGMA user_version=1")

    def __enter__(self):
        return self

    def close(self):
        self._db.close()

    def __exit__(self, *args):
        self.close()

    @contextmanager
    def _transaction(self, write):
        if self._db.in_transaction:
            yield self
            return
        self._db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        try:
            yield self
            self._db.execute("COMMIT")
        except BaseException:
            if self._db.in_transaction:
                self._db.execute("ROLLBACK")
            raise

    @contextmanager
    def batch(self):
        """Group inserts atomically and pay one commit per block."""
        if self._db.in_transaction:
            raise ValueError("nested batches are not supported")
        with self._transaction(True):
            yield self

    def _append(self, name, context, intervention, source, **record):
        _text(name, "observation ID")
        _text(context, "context")
        record["source"] = _text(source, "source", 2048)
        data = json.dumps(record, separators=(",", ":"), ensure_ascii=False, sort_keys=True)
        args = self._scope, name, context, intervention, data
        with self._transaction(True):
            old = self._db.execute(
                "SELECT seq,context,intervention,payload FROM observations WHERE scope=? AND name=?",
                args[:2],
            ).fetchone()
            if old is not None:
                if old[1:] != args[2:]:
                    raise ValueError("conflicting observation ID")
                return old[0]
            return self._db.execute(
                "INSERT INTO observations VALUES(NULL,?,?,?,?,?)", args
            ).lastrowid

    def pair(self, name, *, task, context, intervention, before, after, source):
        """Record two observed runs of the same input. None means unverified."""
        _text(intervention, "intervention")
        _text(task, "task")
        for arm in (before, after):
            _arm(arm, self._model, self._reviewer)
        if before["input"] != after["input"]:
            raise ValueError("paired input versions differ")
        return self._append(
            name, context, intervention, source, kind="pair", task=task, before=before, after=after
        )

    def check(self, name, *, context, kind, first, second, source):
        """Record grade vs key, repeated grade, or winners normalized to item IDs."""
        if kind not in _CONTROLS:
            raise ValueError("expected known, repeat or reverse")
        if type(first) in (int, float) and type(second) in (int, float):
            if any(not abs(n) <= 2**53 - 1 for n in (first, second)):
                raise ValueError("invalid score")
        elif type(first) is not bool or type(second) is not bool:
            _text(first, "outcome")
            _text(second, "outcome")
        return self._append(name, context, "", source, kind=kind, first=first, second=second)

    @staticmethod
    def _event(row):
        return dict(
            seq=row["seq"],
            name=row["name"],
            context=row["context"],
            intervention=row["intervention"] or None,
            **json.loads(row["payload"]),
        )

    def get(self, name):
        """Look up one report example and its evidence reference in the same scope."""
        row = self._db.execute(
            "SELECT * FROM observations WHERE scope=? AND name=?",
            (self._scope, _text(name, "observation ID")),
        ).fetchone()
        return self._event(row) if row else None

    def events(self, *, after=0, limit=20):
        """Page through this scope in observation order."""
        _window(limit, 100)
        if type(after) is not int or not 0 <= after < 2**63:
            raise ValueError("invalid cursor")
        rows = self._db.execute(
            "SELECT * FROM observations WHERE scope=? AND seq>? ORDER BY seq LIMIT ?",
            (self._scope, after, limit),
        )
        return [self._event(row) for row in rows]

    def _recent(self, context, intervention, limit):
        _text(context, "context")
        _window(limit)
        return self._db.execute(
            """SELECT name,payload FROM observations
               WHERE scope=? AND context=? AND intervention=? ORDER BY seq DESC LIMIT ?""",
            (self._scope, context, intervention, limit + 1),
        )

    def reliability(self, *, context, limit=1024):
        """Keep accuracy separate from repeat and order consistency."""
        out = {k: {"total": 0, "agree": 0} for k in _CONTROLS}
        labels = set()
        failures = []
        repeat_deltas = []
        truncated = False
        for i, row in enumerate(self._recent(context, "", limit)):
            if i == limit:
                truncated = True
                break
            event = json.loads(row["payload"])
            kind = event["kind"]
            out[kind]["total"] += 1
            if kind == "known":
                labels.add(event["second"])
            if kind == "repeat" and type(event["first"]) in (int, float):
                repeat_deltas.append(abs(event["first"] - event["second"]))
            if event["first"] == event["second"]:
                out[kind]["agree"] += 1
            else:
                failures.append(row["name"])
        return dict(
            **out,
            known_labels=len(labels),
            numeric_repeats=len(repeat_deltas),
            max_repeat_delta=max(repeat_deltas, default=None),
            disagreements=len(failures),
            examples=failures[:5],
            truncated=truncated,
        )

    def report(self, *, context, intervention, limit=1024):
        """Summarize recent matched observations. Advice never executes an action."""
        _text(intervention, "intervention")
        out = dict.fromkeys(
            ("pairs", "helped", "hurt", "both_pass", "both_fail", "unknown", "inconsistent"), 0
        )
        tasks, inputs, helped, hurt, helped_inputs = set(), set(), set(), set(), set()
        statuses = {}
        deltas = {"ms": [], "tokens": []}
        examples = {"helped": [], "hurt": [], "unknown": []}
        out["truncated"] = False
        with self._transaction(False):
            out["reviewer"] = self.reliability(context=context, limit=limit)
            for i, row in enumerate(self._recent(context, intervention, limit)):
                if i == limit:
                    out["truncated"] = True
                    break
                event = json.loads(row["payload"])
                a, b = event["before"], event["after"]
                out["pairs"] += 1
                tasks.add(event["task"])
                inputs.add(a["input"])
                for metric, values in deltas.items():
                    if metric in a and metric in b:
                        values.append(b[metric] - a[metric])
                if a["ok"] is None or b["ok"] is None:
                    result = "unknown"
                elif a["ok"] == b["ok"]:
                    result = "both_pass" if a["ok"] else "both_fail"
                elif a["output"] == b["output"]:
                    result = "unknown"
                    out["inconsistent"] += 1
                else:
                    result = "helped" if b["ok"] else "hurt"
                    if result == "helped":
                        helped.add(event["task"])
                        helped_inputs.add(a["input"])
                    else:
                        hurt.add(event["task"])
                if result != "unknown":
                    statuses.setdefault(a["input"], set()).add(result)
                out[result] += 1
                if result in examples and len(examples[result]) < 5:
                    examples[result].append(row["name"])
        out.update(
            tasks=len(tasks),
            inputs=len(inputs),
            helped_tasks=len(helped),
            hurt_tasks=len(hurt),
            helped_inputs=len(helped_inputs),
            unstable_inputs=sum(len(results) > 1 for results in statuses.values()),
        )
        for key, values in deltas.items():
            out[key + "_pairs"] = len(values)
            out[key + "_delta"] = sum(values) if values else None
        out["examples"] = examples
        out["recommendation"] = _recommend(out)
        return out


def _recommend(result):
    reviewer = result["reviewer"]
    if not result["pairs"]:
        return "untested"
    if result["hurt"]:
        return "review_harm"
    if result["inconsistent"] or reviewer["disagreements"]:
        return "check_reviewer"
    if reviewer["truncated"] or reviewer["known_labels"] < 2 or not reviewer["repeat"]["total"]:
        return "collect_controls"
    diversity = min(result["helped_tasks"], result["helped_inputs"])
    if result["truncated"] or result["unknown"] or result["unstable_inputs"] or diversity < 3:
        return "replicate"
    return "candidate"
