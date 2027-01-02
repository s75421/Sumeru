"""Passive call coverage. No SDK, tool dispatch, model, or work-state changes.

An event is [start|return, request, call, tool, args] or [end]. Only equality
within a case matters. -1 denotes a missing request/call or unchecked arguments.
Replay uses the identical transition function, with no external side effects.
"""

import hashlib
import json
import queue
import re
import sqlite3
import threading
import time
from collections import Counter
from contextlib import closing
from pathlib import Path


def fingerprint(value):
    """Bound both preflight traversal and canonicalization of plain SDK JSON."""
    remaining = 8192
    nodes = 256

    def visit(v, depth):
        nonlocal remaining, nodes
        nodes -= 1
        if nodes < 0 or depth > 10:
            return False
        t = type(v)
        if t is str:
            remaining -= len(v)
            return remaining >= 0
        if t is dict:
            return len(v) * 2 <= nodes and all(
                type(k) is str and visit(k, depth + 1) and visit(x, depth + 1) for k, x in v.items()
            )
        if t is list:
            return len(v) <= nodes and all(visit(x, depth + 1) for x in v)
        return v is None or t in (bool, float) or (t is int and v.bit_length() <= 512)

    if type(value) is not dict or not visit(value, 0):
        return -1
    return hashlib.blake2s(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode(), digest_size=16
    ).digest()


def _aliases(trace):
    aliases = [{}, {}, {}, {}]
    return [
        [e[0]] + [-1 if v == -1 else d.setdefault(v, len(d)) for d, v in zip(aliases, e[1:5])]
        if e[0] != "end"
        else ["end"]
        for e in trace
    ]


def _conflict(a, b):
    return a[3] != b[3] or (a[4] != -1 and b[4] != -1 and a[4] != b[4])


# A live tuple has two transient fields after the public event. Avoid creating
# a separate instance dictionary for every start and return in a busy turn.
_POSITION = -2
_ISSUES = -1


class Watch:
    """One instance per bound turn. Separate open and recent-finished budgets."""

    def __init__(self, limit=128, collect=True):
        self.limit = limit
        self.collect = collect
        self.open = {}
        self.recent = {}
        self.counts = Counter()
        self.samples = {}
        self.position = 0

    def issue(self, reason, trace):
        self.counts[reason] += 1
        if not self.collect:
            return
        # Eviction is a property of the whole cache, not of an individual
        # pair. Capture it only in its own cache-wide witness.
        if reason != "recent_capacity":
            trace[-1][_ISSUES].append(reason)
        if reason not in self.samples:
            # Keep references to diagnostics only. A second issue on this same
            # event (e.g. unchecked arguments plus conflict) must stay visible.
            observed = [e[_ISSUES] for e in trace]
            if reason == "recent_capacity":
                observed[-1] = observed[-1] + [reason]
            self.samples[reason] = dict(
                schema=510,
                reason=reason,
                limit=self.limit,
                events=_aliases(trace),
                observed=observed,
            )

    def step(self, e):
        op = e[0]
        if op == "end":
            for start in self.open.values():
                self.issue(
                    "missing_return", (start, (*e, self.position, []) if self.collect else e)
                )
            self.open.clear()
            return
        if self.collect:
            e = (*e, self.position, [])
            self.position += 1
        key = e[1:3]
        if e[2] == -1:
            self.issue("missing_call", (e,))
            return "unbound"
        prior = self.open.get(key)
        closed = self.recent.get(key)
        if op == "return":
            # Some hosts omit the request ID on just one side. A compatible
            # receipt is neither proof of pairing nor proof the tool was lost.
            if key[0] == -1 and len(self.open) > int(prior is not None):
                ambiguous = [k for k in self.open if k[1] == key[1] and k != key]
            elif key[0] != -1 and (-1, key[1]) in self.open:
                ambiguous = [(-1, key[1])]
            else:
                ambiguous = []
            if ambiguous:
                trace = (e,)
                if self.collect and (
                    "ambiguous_request" not in self.samples
                    or (e[4] == -1 and "unchecked_args" not in self.samples)
                ):
                    matching = set(ambiguous)
                    matching.add(key)
                    trace = (*[v for k, v in self.open.items() if k in matching], e)
                if e[4] == -1:
                    self.issue("unchecked_args", trace)
                self.issue("ambiguous_request", trace)
                for k in ambiguous:
                    self.open.pop(k, None)
                self.open.pop(key, None)
                return "ambiguous_request"
        if e[4] == -1:
            trace = (e,)
            if self.collect and "unchecked_args" not in self.samples:
                if closed:
                    trace = (*closed, e)
                elif prior:
                    trace = (prior, e)
                elif op == "start" and len(self.open) >= self.limit:
                    trace = (*self.open.values(), e)
            self.issue("unchecked_args", trace)
        if closed:
            if closed[-1][0] == "start" or _conflict(closed[0], closed[-1]):
                # Previously ambiguous start. Never infer an object outcome.
                return "ambiguous"
            if any(_conflict(prev, e) for prev in closed):
                self.issue("conflict", (*closed, e))
            elif op == "return":
                self.issue("duplicate_return", (*closed, e))
                # Keep the first return as well as the first checked comparison.
                # This can extend a pair only once.
                if closed[-1][4] == -1 and e[4] != -1:
                    self.recent[key] = (*closed, e)
            else:
                self.issue("reused_call", (*closed, e))
            return "ambiguous"
        if prior:
            del self.open[key]
            if _conflict(prior, e):
                self.issue("conflict", (prior, e))
                self._remember(key, (prior, e))
                return "ambiguous"
            if op == "start":
                self.issue("duplicate_start", (prior, e))
                self._remember(key, (prior, e))
                return "ambiguous"
            self._remember(key, (prior, e))
            return "paired"
        if op == "return":
            # A blocked tool may legitimately have no start hook.
            self.issue("unpaired_return", (e,))
            self._remember(key, (e,))
            return "unpaired"
        if len(self.open) >= self.limit:
            if self.collect and "start_capacity" not in self.samples:
                self.issue("start_capacity", (*self.open.values(), e))
            else:
                self.issue("start_capacity", (e,))
            return "partial"
        self.open[key] = e
        return "open"

    def _remember(self, key, trace):
        if len(self.recent) >= self.limit:
            if self.collect and "recent_capacity" not in self.samples:
                events = [e for v in self.recent.values() for e in v]
                events.extend(trace)
                events.sort(key=lambda e: e[_POSITION])
                self.issue("recent_capacity", events)
            else:
                self.counts["recent_capacity"] += 1
            del self.recent[next(iter(self.recent))]
        self.recent[key] = trace

    def report(self):
        self.step(("end",))
        if self.counts:
            return dict(counts=dict(self.counts), cases=list(self.samples.values()))


def replay(events, limit=128, *, _emissions=None):
    if type(limit) is not int or not 1 <= limit <= 128 or len(events) > 1024:
        raise ValueError("invalid replay bounds")
    watch = Watch(limit, collect=False)
    for i, event in enumerate(events):
        e = tuple(event)
        if _emissions is not None:
            watch.counts.clear()
        if e == ("end",) and i == len(events) - 1:
            watch.step(e)
        elif (
            len(e) == 5
            and e[0] in ("start", "return")
            and all(type(k) is int and -1 <= k <= 65535 for k in e[1:])
        ):
            watch.step(e)
        else:
            raise ValueError("invalid event")
        if _emissions is not None:
            _emissions.append(list(watch.counts.elements()))
    if _emissions is not None:
        return dict(Counter(r for diagnoses in _emissions for r in diagnoses))
    return dict(watch.counts)


_QUEUE = queue.Queue(32)
_LOCK = threading.Lock()
_WORKER = None
_DB = "passive506.sqlite3"


def rehearse(sample, budget=16):
    """Check a de-identified witness, then try deletions. Never invoke a tool."""
    if type(budget) is not int or not 0 <= budget <= 64:
        raise ValueError("invalid budget")
    reason, limit = sample["reason"], sample["limit"]
    seq = list(sample["events"])
    if "schema" in sample:
        result = dict(sample, reproduced=False, deletion_checked=False)
        result.pop("reduced_events", None)
        if sample["schema"] != 510:
            result["fidelity"] = "legacy_unverified"
            result.setdefault("legacy_reproduced", sample.get("reproduced"))
            return result
        # These are projections of observed calls, not synthetic test inputs.
        # Do not minimize away a real transition even if totals would match.
        actual = []
        counts = replay(seq, limit, _emissions=actual)
        ok = bool(counts.get(reason)) and actual == sample.get("observed")
        return dict(result, reproduced=ok, fidelity="observed_events" if ok else "mismatch")
    signature = replay(seq, limit)
    if not signature.get(reason):
        return dict(sample, schema=506, reproduced=False)
    # Capacity cases are already bounded witnesses and should cost O(n).
    used = i = 0
    if len(seq) <= 32:
        while i < len(seq) and used < budget:
            trial = seq[:i] + seq[i + 1 :]
            used += 1
            if replay(trial, limit) == signature:
                seq, i = trial, 0
            else:
                i += 1
    result = dict(
        sample, schema=506, reproduced=True, fidelity="input_only", deletion_checked=i == len(seq)
    )
    if len(seq) < len(sample["events"]):
        result["reduced_events"] = _aliases(seq)
    return result


def _scope(owner, session, project):
    if not (
        all(type(v) is str and 0 < len(v) <= 512 for v in (owner, session, project))
        and re.fullmatch(r"[a-z0-9_-]{1,20}-[0-9a-f]{24}", owner)
    ):
        return None
    return hashlib.sha256(json.dumps([owner, session, project]).encode()).digest()


def _save(data, scope, rows):
    if (data / "passive-paused").exists():
        return
    with closing(sqlite3.connect(data / _DB, timeout=0.05)) as db, db:
        db.execute("pragma max_page_count=512")
        db.execute("pragma cache_size=-256")
        db.execute(
            "create table if not exists cases(scope blob, sample text, n integer, "
            "last_ns integer, primary key(scope,sample)) without rowid"
        )
        for sample, n in rows:
            db.execute(
                "insert into cases values(?,?,?,?) on conflict(scope,sample) "
                "do update set n=n+excluded.n,last_ns=excluded.last_ns",
                (scope, sample, n, time.time_ns()),
            )
        db.execute(
            "delete from cases where (scope,sample) in (select scope,sample from cases "
            "order by last_ns desc limit -1 offset 96)"
        )
        if (data / "passive-paused").exists():
            db.rollback()


def _drain():
    global _WORKER
    while True:
        try:
            data, scope, rows, count = _QUEUE.get(timeout=1)
        except queue.Empty:
            with _LOCK:
                if _QUEUE.empty():
                    _WORKER = None
                    return
            continue
        try:
            checked = []
            for sample, n in rows:
                case = rehearse(json.loads(sample))
                if not case["reproduced"]:
                    count("diagnostic_unreproduced")
                checked.append((json.dumps(case, separators=(",", ":")), n))
            _save(data, scope, checked)
        except Exception:
            count("diagnostic_unavailable")
        finally:
            _QUEUE.task_done()


def submit(data, owner, session, project, report, count):
    global _WORKER
    scope = _scope(owner, session, project)
    if not scope or (data / "passive-paused").exists():
        return
    # A large ordinary successful call only loses argument comparison coverage.
    if set(report["counts"]) <= {"unchecked_args", "recent_capacity"}:
        return
    rows = [
        (json.dumps(c, separators=(",", ":")), report["counts"][c["reason"]])
        for c in report["cases"]
    ]
    with _LOCK:
        try:
            _QUEUE.put_nowait((data, scope, rows, count))
        except queue.Full:
            count("diagnostic_capacity")
            return
        if not _WORKER or not _WORKER.is_alive():
            _WORKER = threading.Thread(target=_drain, daemon=True, name="Sumeru-coverage")
            _WORKER.start()


def read_cases(data, owner, session, project):
    """Offline local inspection only. No unscoped listing or implicit fallback."""
    scope = _scope(owner, session, project)
    data = Path(data)
    path = data / _DB
    if not scope or (data / "passive-paused").exists() or not path.is_file():
        return []
    with closing(
        sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.05)
    ) as db:
        result = []
        for s, n, ns in db.execute(
            "select sample,n,last_ns from cases where scope=? order by last_ns desc limit 96",
            (scope,),
        ):
            case = json.loads(s)
            case.setdefault("schema", 506)
            checked = rehearse(case, budget=0)
            version = "5.1.0" if case["schema"] == 510 else "5.0.6"
            result.append(dict(checked, count=n, last_ns=ns, version=version))
        return result
