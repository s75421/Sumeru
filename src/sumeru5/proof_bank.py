"""Local evidence ledger. Each result concerns exactly one predicate, never the whole task.
No knowledge of domain, language or model. Source adapters supply sealed observations.
"""

import hashlib
import json
import re
import sqlite3
import time
from collections import defaultdict
from contextlib import closing, contextmanager
from pathlib import Path


def canonical(x):
    return json.dumps(x, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def digest(x):
    return hashlib.sha256(x if isinstance(x, bytes) else canonical(x).encode()).hexdigest()


def require(test):
    if not test:
        raise ValueError("invalid evidence or binding")


def pairs(seq):
    d = {}
    for k, v in seq:
        require(k not in d)
        d[k] = v
    return d


def decode(s):
    return json.loads(s, object_pairs_hook=pairs, parse_constant=lambda _: require(False))


def sha(s):
    return type(s) is str and bool(re.fullmatch("[0-9a-f]{64}", s))


def word(x, limit=140):
    return type(x) is str and x.strip() == x and 0 < len(x) <= limit and x.isprintable()


def integer(v):
    return type(v) is int and 0 <= v < 2**63


def clock():
    return time.time_ns() // 1000


KEYS = ("case", "item", "task", "field", "rule", "attempt", "model")
REQ = set(KEYS) | {
    "source",
    "input",
    "stamp",
    "claim",
    "observed",
    "method",
    "witness",
    "location",
    "verdict",
}
OPTIONAL = {"links", "note_code", "label", "media"}


def validate(r):
    require(type(r) is dict and REQ <= r.keys() <= REQ | OPTIONAL)
    require(all(word(r[k]) for k in KEYS) and sha(r["source"]) and sha(r["input"]))
    require(integer(r["stamp"]) and r["stamp"] > 0 and word(r["location"], 512))
    require(type(r["verdict"]) is str and (not r["verdict"] or word(r["verdict"], 48)))
    for k in ("note_code", "label"):
        if k in r:
            require(word(r[k], 96))
    if "media" in r:
        require(sha(r["media"]))
    links = r.get("links", {})
    require(
        type(links) is dict
        and len(links) <= 10
        and all(word(k, 40) and sha(v) for k, v in links.items())
    )
    c, v = r["claim"], r["observed"]

    def good(x):
        return integer(x) or type(x) is bool or word(x, 160)

    require(c is None or good(c))
    require(v is None or good(v))
    if r["method"] == "report":
        require(r["witness"] is None and v is None)
    else:
        require(
            r["method"] in ("artifact", "measurement")
            and sha(r["witness"])
            and r["witness"] != r["source"]
            and v is not None
            and (c is None or type(v) is type(c))
        )
    require(len(canonical(r).encode()) <= 5600)
    return r


def state(r):
    if r["claim"] is None or r["observed"] is None:
        return "unresolved"
    if r["claim"] != r["observed"]:
        return "refuted"
    return "consistent"


def identity(r):
    return digest([r[k] for k in KEYS] + [r["source"], r["input"], r["witness"]])


DDL = """
CREATE TABLE IF NOT EXISTS proof_log(
 seq INTEGER PRIMARY KEY, eid TEXT NOT NULL UNIQUE, job TEXT NOT NULL,
 item TEXT NOT NULL, stamp INTEGER NOT NULL, seen INTEGER NOT NULL, data TEXT NOT NULL, seal TEXT NOT NULL,
 cohort TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS proof_cohort ON proof_log(cohort,stamp DESC,seq DESC);
CREATE INDEX IF NOT EXISTS proof_case ON proof_log(job,item,stamp DESC,seq DESC);
CREATE INDEX IF NOT EXISTS proof_job ON proof_log(job,stamp DESC,seq DESC);
CREATE TABLE IF NOT EXISTS proof_withdrawal(
 eid TEXT PRIMARY KEY, seq INTEGER NOT NULL UNIQUE, at_us INTEGER NOT NULL, reason TEXT NOT NULL, seal TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS proof_counter(id INTEGER PRIMARY KEY, rev INTEGER NOT NULL);
INSERT OR IGNORE INTO proof_counter VALUES(1,0);
"""


class Bank:
    """One file per scope. Replaying the same source cannot resurrect a withdrawn finding."""

    def __init__(self, home, scope):
        self.scope = digest(["local-evidence", scope])
        self.path = Path(home) / "proof-bank" / (self.scope + ".sqlite3")

    @contextmanager
    def open(self, write=False):
        if write:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        require(not self.path.is_symlink() and not self.path.parent.is_symlink())
        with closing(
            sqlite3.connect(
                self.path.absolute().as_uri() + ("?mode=rwc" if write else "?mode=ro"),
                uri=True,
                timeout=0.035,
            )
        ) as c:
            c.row_factory = sqlite3.Row
            c.execute("PRAGMA trusted_schema=OFF")
            if (
                write
                and not c.execute("select 1 from sqlite_master where name='proof_log'").fetchone()
            ):
                c.executescript(DDL)
            with c:
                c.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                yield c

    def _next(self, c):
        return c.execute("UPDATE proof_counter SET rev=rev+1 WHERE id=1 RETURNING rev").fetchone()[
            0
        ]

    @staticmethod
    def cohort(r):
        return digest([r[k] for k in ("model", "task", "field", "rule")])

    def _read(self, x):
        r = validate(decode(x["data"]))
        require(
            x["seal"] == digest([self.scope, x["seq"], x["seen"], r])
            and identity(r) == x["eid"]
            and (r["case"], r["item"], r["stamp"]) == (x["job"], x["item"], x["stamp"])
            and x["cohort"] == self.cohort(r)
        )
        return r

    def remember(self, rows):
        require(type(rows) is list and len(rows) <= 4096)
        out = []
        with self.open(True) as c:
            for r in rows:
                eid = identity(validate(r))
                old = c.execute("SELECT * FROM proof_log WHERE eid=?", (eid,)).fetchone()
                if old:
                    prior = self._read(old)
                    # A repeated read of exactly the same immutable artifacts is not another test.
                    require(prior == dict(r, stamp=prior["stamp"]))
                    continue
                seq = self._next(c)
                seen = clock()
                c.execute(
                    "INSERT INTO proof_log VALUES (?,?,?,?,?,?,?,?,?)",
                    (
                        seq,
                        eid,
                        r["case"],
                        r["item"],
                        r["stamp"],
                        seen,
                        canonical(r),
                        digest([self.scope, seq, seen, r]),
                        self.cohort(r),
                    ),
                )
                out.append(eid)
        return out

    def withdraw(self, case, eid, reason):
        require(sha(eid) and word(reason, 160))
        with self.open(True) as c:
            x = c.execute("SELECT * FROM proof_log WHERE eid=? AND job=?", (eid, case)).fetchone()
            require(x is not None)
            self._read(x)
            seq = self._next(c)
            now = clock()
            c.execute(
                "INSERT INTO proof_withdrawal VALUES (?,?,?,?,?)",
                (eid, seq, now, reason, digest([self.scope, eid, seq, now, reason])),
            )
        return seq

    def limits(self, *, model, task, field, rule, at=None, asof=None, case=None):
        """Aggregate only. Do not expose another job's identifiers, judgments or paths."""
        dimensions = dict(model=model, task=task, field=field, rule=rule)
        require(all(word(v) for v in dimensions.values()) and (case is None or word(case)))
        require((at is None or integer(at)) and (asof is None or integer(asof)))
        selection = {} if case is None else {"scope_kind": "case", "selected_case": case}
        if not self.path.exists():
            return dict(snapshot=0, partial=False, observations=[], **selection)
        with self.open() as c:
            top = c.execute("SELECT rev FROM proof_counter WHERE id=1").fetchone()[0]
            rev = top if asof is None else asof
            require(rev <= top)
            rows = c.execute(
                """SELECT e.*,w.seq AS withdrawn,w.at_us,w.reason,w.seal AS removed
                 FROM proof_log e LEFT JOIN proof_withdrawal w ON w.eid=e.eid AND w.seq<=?
                 WHERE e.cohort=? AND e.stamp<=? AND e.seq<=? AND (? IS NULL OR e.job=?)
                 ORDER BY e.stamp DESC,e.seq DESC LIMIT 1025""",
                (rev, self.cohort(dimensions), clock() if at is None else at, rev, case, case),
            ).fetchall()
            samples = []
            for x in rows[:1024]:
                r = self._read(x)
                if x["withdrawn"] is not None:
                    require(
                        x["removed"]
                        == digest([self.scope, x["eid"], x["withdrawn"], x["at_us"], x["reason"]])
                    )
                    continue
                samples.append(dict(r, case="project" if case is None else case, state=state(r)))
            return dict(
                snapshot=rev, partial=len(rows) > 1024, observations=profile(samples), **selection
            )

    def read(
        self,
        case,
        item=None,
        *,
        at=None,
        asof=None,
        audit=False,
        limit=2048,
        _source_ids=None,
        **filters,
    ):
        require(word(case) and (item is None or word(item)))
        require(set(filters) <= {"model", "task", "rule", "field", "input", "attempt"})
        require(all(sha(v) if k == "input" else word(v) for k, v in filters.items()))
        if _source_ids is not None:
            require(
                type(_source_ids) is set and len(_source_ids) <= 4096 and all(map(sha, _source_ids))
            )
        require(integer(limit) and 0 < limit <= 4096)
        require((at is None or integer(at)) and (asof is None or integer(asof)))
        if not self.path.exists():
            return dict(snapshot=0, rows=[], partial=False)
        with self.open() as c:
            top = c.execute("SELECT rev FROM proof_counter WHERE id=1").fetchone()[0]
            rev = top if asof is None else asof
            require(rev <= top)
            until = clock() if at is None else at
            q = """SELECT e.*,w.seq AS withdrawn,w.at_us,w.reason,w.seal AS removed
              FROM proof_log e LEFT JOIN proof_withdrawal w ON w.eid=e.eid AND w.seq<=?
              WHERE e.job=? AND e.stamp<=? AND e.seq<=?"""
            args = [rev, case, until, rev]
            if item is not None:
                q += " AND e.item=?"
                args.append(item)
            if _source_ids is not None:
                # Restrict first so newer unrelated receipts cannot evict this refresh.
                q += " AND e.eid IN (SELECT value FROM json_each(?))"
                args.append(canonical(sorted(_source_ids)))
            for k, v in sorted(filters.items()):
                q += " AND json_extract(e.data,?)=?"
                args.extend(("$." + k, v))
            found = c.execute(
                q + " ORDER BY e.stamp DESC,e.seq DESC LIMIT ?", (*args, limit + 1)
            ).fetchall()
            hits = []
            for x in found[:limit]:
                r = self._read(x)
                result = state(r)
                if x["withdrawn"] is not None:
                    require(
                        x["removed"]
                        == digest([self.scope, x["eid"], x["withdrawn"], x["at_us"], x["reason"]])
                    )
                    if not audit:
                        continue
                    r.update(withdrawn=x["withdrawn"], reason=x["reason"])
                    result = "withdrawn"
                hits.append(dict(r, id=x["eid"], state=result, seq=x["seq"], seen=x["seen"]))
            return dict(snapshot=rev, rows=hits, partial=len(found) > limit)


def profile(rows):
    """No global competence grade. Count distinct evaluated inputs under one exact contract."""
    tests = defaultdict(lambda: defaultdict(set))
    for r in rows:
        if r["state"] == "withdrawn":
            continue
        scope = tuple(r[k] for k in ("case", "model", "task", "field", "rule"))
        tests[scope][r["input"]].add(r["state"])
    out = []
    for group, cases in sorted(tests.items()):
        totals = dict(refuted=0, consistent=0, unresolved=0, disputed=0)
        for verdicts in cases.values():
            totals[next(iter(verdicts)) if len(verdicts) == 1 else "disputed"] += 1
        out.append(dict(zip(("case", "model", "task", "field", "rule"), group), **totals))
    return out


def summarize(batch):
    """Keep adverse evidence and earlier candidates alongside the latest attempt."""
    groups = defaultdict(list)
    for r in batch["rows"]:
        if r["state"] != "withdrawn":
            groups[tuple(r[k] for k in ("case", "item", "task", "field", "rule", "model"))].append(
                r
            )
    result = []
    for key, rs in groups.items():
        order = sorted(rs, key=lambda r: (r["stamp"], r["seq"]), reverse=True)
        latest = order[0]
        earlier = next(
            (
                r
                for r in order[1:]
                if r["input"] != latest["input"]
                and r["observed"] is not None
                and r["observed"] != latest["observed"]
            ),
            None,
        )
        contrary = next((r for r in order if r["state"] == "refuted"), None)
        result.append(
            dict(
                zip(("case", "item", "task", "field", "rule", "model"), key),
                attempts=len(order),
                distinct_inputs=len({r["input"] for r in order}),
                latest=latest["id"],
                last_state=latest["state"],
                last_refutation=contrary and contrary["id"],
                different_input=earlier and earlier["id"],
                can_act=False,
            )
        )
    return result
