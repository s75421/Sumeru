"""Field-scoped evidence revisions. Opt-in and separate from the source vault.
Authority is supplied by trusted host code, never by data from a model.
"""

import hashlib
import json
import re
import sqlite3
import time
import uuid
from contextlib import closing, contextmanager
from pathlib import Path

SCHEMA = (
    "CREATE TABLE IF NOT EXISTS binding(scope TEXT PRIMARY KEY, vault TEXT NOT NULL)",
    """CREATE TABLE IF NOT EXISTS entries(
    serial INTEGER PRIMARY KEY, ref TEXT NOT NULL UNIQUE, k TEXT NOT NULL, work TEXT NOT NULL,
    job TEXT NOT NULL, parent TEXT NOT NULL, action TEXT NOT NULL, state TEXT NOT NULL,
    body BLOB, reviewer TEXT NOT NULL, at INTEGER NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS prior ON entries(k,serial)",
    "CREATE INDEX IF NOT EXISTS promoted ON entries(k,serial DESC) WHERE state!='support' AND (action!='observe' OR parent='')",
    "CREATE TABLE IF NOT EXISTS heads(k TEXT PRIMARY KEY, ref TEXT NOT NULL, job TEXT NOT NULL)",
    "CREATE INDEX IF NOT EXISTS registered ON heads(job)",
    "CREATE TABLE IF NOT EXISTS edges(src TEXT,dst TEXT,PRIMARY KEY(src,dst))",
    "CREATE TABLE IF NOT EXISTS retries(id TEXT PRIMARY KEY, intent TEXT NOT NULL, ref TEXT NOT NULL)",
    "CREATE INDEX IF NOT EXISTS by_intent ON retries(intent)",
    "CREATE TABLE IF NOT EXISTS receipt(ref TEXT,kind TEXT,consumer TEXT,evidence TEXT,PRIMARY KEY(ref,kind,consumer,evidence))",
)
GOOD = {"confirmed", "approved"}
DEAD = {"withdrawn", "forgotten"}
BOUND = 96


def check(test, reason="invalid"):
    if not test:
        raise ValueError(reason)


def canonical(data):
    return json.dumps(
        data, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":")
    ).encode("utf-8")


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def digest(data):
    return sha(canonical(data))


def unpack(data):
    def distinct(items):
        obj = dict(items)
        check(len(obj) == len(items), "duplicate")
        return obj

    check(len(data) <= 16384, "oversize")
    return json.loads(data, object_pairs_hook=distinct)


def word(x, size=160):
    return (
        type(x) is str
        and 0 < len(x) <= size
        and x == x.strip()
        and all(ch.isprintable() for ch in x)
    )


def token(x):
    return type(x) is str and re.fullmatch("[0-9a-f]{64}", x) is not None


def identity(key):
    check(type(key) is dict and set(key) == {"job", "batch", "item", "source", "region", "field"})
    check(all(word(v) for v in key.values()) and token(key["source"]))
    return digest(key), digest([key["job"], key["batch"]]), digest(key["job"])


def validate(d):
    check(
        type(d) is dict
        and set(d)
        == {"vault", "address", "base", "action", "origin", "value", "evidence", "uses", "request"}
    )
    identity(d["address"])
    check(token(d["vault"]) and (d["base"] == "" or token(d["base"])))
    check(word(d["request"]) and token(d["evidence"]))
    check(d["origin"] in ("model", "tool", "operator", "measurement", "document"))
    check(type(d["uses"]) is list and len(d["uses"]) <= 12 and all(map(token, d["uses"])))
    check(len(set(d["uses"])) == len(d["uses"]))
    op = d["action"]
    check(op in ("observe", "confirm", "dispute", "resolve", "approve", "withdraw", "forget"))
    check(word(d["value"], 2048) if op not in ("withdraw", "forget") else d["value"] == "")
    if op not in ("confirm", "resolve", "approve"):
        check(not d["uses"])
    if op == "observe":
        check(d["origin"] in ("model", "tool", "document"), "untrusted origin")
    else:
        check(d["base"] and d["origin"] in ("operator", "measurement"), "review required")


def authority(verify, raw):
    check(callable(verify), "review required")
    actor = verify(raw)
    check(word(actor), "unverified")
    return actor


class Ledger:
    """One SQLite file per host-bound scope. No fallbacks to prose or other stores."""

    def __init__(self, home, scope, stopped):
        check(callable(stopped) and scope)
        self.stop = stopped
        self.scope = digest(["local-revisions-v1", scope])
        self.path = Path(home) / "revisions505" / (self.scope + ".sqlite3")

    @contextmanager
    def _db(self, write=False, create=False):
        check(not self.stop(), "withheld")
        p = self.path
        check(
            not p.is_symlink()
            and not p.parent.is_symlink()
            and p.parent.resolve() == p.parent.parent.resolve() / p.parent.name,
            "redirect",
        )
        if create:
            p.parent.mkdir(parents=True, exist_ok=True)
        elif not p.is_file():
            raise FileNotFoundError("no registry")
        mode = "rwc" if create else "rw" if write else "ro"
        with closing(
            sqlite3.connect(
                p.absolute().as_uri() + "?mode=" + mode,
                uri=True,
                isolation_level=None,
                timeout=0.055,
            )
        ) as conn:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA trusted_schema=OFF")
            conn.execute("PRAGMA secure_delete=ON")
            conn.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            try:
                if create:
                    for sql in SCHEMA:
                        conn.execute(sql)
                    if not conn.execute("SELECT 1 FROM binding").fetchone():
                        conn.execute(
                            "INSERT INTO binding VALUES(?,?)",
                            (self.scope, digest([self.scope, uuid.uuid4().hex])),
                        )
                rows = conn.execute("SELECT * FROM binding LIMIT 2").fetchall()
                check(len(rows) == 1 and rows[0]["scope"] == self.scope, "foreign registry")
                yield conn, rows[0]["vault"]
                check(not self.stop(), "withheld")
                conn.commit()
            except BaseException:
                conn.rollback()
                raise

    def _head(self, c, k):
        row = c.execute("SELECT ref,job FROM heads WHERE k=?", (k,)).fetchone()
        # A materialized head is a cache. Never trust pointers alone, even to valid receipts.
        last = c.execute(
            "SELECT ref FROM entries WHERE k=? AND state!='support' AND "
            "(action!='observe' OR parent='') ORDER BY serial DESC LIMIT 1",
            (k,),
        ).fetchone()
        if row is None and last is None:
            check(
                c.execute("SELECT 1 FROM entries WHERE k=? LIMIT 1", (k,)).fetchone() is None,
                "missing origin",
            )
            return ""
        check(row and last and row["ref"] == last["ref"], "damaged head")
        e = self._entry(c, row["ref"])
        check(e["k"] == k and row["job"] == e["job"], "wrong head")
        return row["ref"]

    @staticmethod
    def _entry(c, ref):
        e = c.execute("SELECT * FROM entries WHERE ref=?", (ref,)).fetchone()
        check(e is not None, "missing evidence")
        if e["body"] is not None:
            check(digest([sha(e["body"]), e["reviewer"], e["state"]]) == ref, "damaged receipt")
            body = unpack(e["body"])
            check(
                body["vault"] == c.execute("SELECT vault FROM binding").fetchone()[0],
                "vault changed",
            )
            check(
                identity(body["address"]) == (e["k"], e["work"], e["job"])
                and body["base"] == e["parent"]
                and body["action"] == e["action"],
                "damaged binding",
            )
        else:
            check(
                c.execute(
                    "SELECT 1 FROM entries WHERE k=? AND state='forgotten' AND action='forget'",
                    (e["k"],),
                ).fetchone()
                is not None,
                "lost body",
            )
        return e

    def begin(self, address):
        k, _, _ = identity(address)
        with self._db(True, True) as (c, vault):
            return dict(vault=vault, address=dict(address), base=self._head(c, k))

    def _valid(self, c, ref, work, *, archive=False, _snapshot=None, _lineage=None):
        # Caller may reuse lookups only inside one immutable read transaction.
        # Never memoize a verdict: a descendant's own head can stay unchanged.
        entries, heads = _snapshot if _snapshot is not None else ({}, {})

        def entry(r):
            if r not in entries:
                value = self._entry(c, r)
                if len(entries) < BOUND:
                    entries[r] = value
                return value
            return entries[r]

        todo, seen = [ref], set()
        result = "ok"
        while todo:
            r = todo.pop()
            if r in seen:
                continue
            if len(seen) >= BOUND:
                return "incomplete"
            seen.add(r)
            e = entry(r)
            check(e["work"] == work, "foreign dependency")
            k = e["k"]
            if _lineage is not None:
                target, dependencies = _lineage
                check(k != target, "cyclic dependency")
                dependencies.add(r)
                check(len(dependencies) < BOUND, "bounded dependency check")
            tip = heads[k] if k in heads else self._head(c, k)
            if len(heads) < BOUND:
                heads[k] = tip
            if not tip or entry(tip)["state"] in DEAD or not e["body"]:
                return "retired"
            if not archive and (tip != r or e["state"] not in GOOD):
                result = "recheck"
            todo.extend(unpack(e["body"])["uses"])
        return result

    def prepare_derived(self, target, sources, *, request):
        """Trusted host projection, not a review. Copy a value or require agreement.

        The host binds the semantic field (including unit) and target. Compute
        value, lineage and evidence together, never infer a dependency from
        equal text, a retrieved candidate or a model's attribution. The normal
        commit path still requires independent review and atomically checks
        that none of the parents changed in the meantime.
        """
        check(type(sources) is list and 1 <= len(sources) <= 12, "source count")
        target, sources = unpack(canonical([target, sources]))
        k, work, _ = identity(target)
        refs, values, snap = [], [], ({}, {})
        lineage = (k, set())
        with self._db() as (c, vault):
            base = self._head(c, k)
            check(
                base and self._entry(c, base)["state"] in ("pending", "confirmed"),
                "target not ready",
            )
            for source in sources:
                src, scope, _ = identity(source)
                check(
                    scope == work and src != k and source["field"] == target["field"],
                    "incompatible source",
                )
                ref = self._head(c, src)
                check(
                    ref and self._valid(c, ref, work, _snapshot=snap, _lineage=lineage) == "ok",
                    "source unavailable",
                )
                check(ref not in refs, "duplicate source")
                refs.append(ref)
                values.append(unpack(self._entry(c, ref)["body"])["value"])
            check(len(set(values)) == 1, "disagreement")
            op = "copy" if len(refs) == 1 else "agreement"
            refs.sort()  # Agreement is independent of the order of inputs.
            d = dict(
                vault=vault,
                address=target,
                base=base,
                action="confirm",
                origin="operator",
                value=values[0],
                request=request,
                uses=refs,
                evidence=digest(["projection506", op, k, refs, values[0]]),
            )
            validate(unpack(canonical(d)))
            return d

    def commit(self, request, *, verify=None):
        # Freeze once. A verifier can neither replace the caller's data nor race the head check.
        raw = canonical(request)
        d = unpack(raw)
        validate(d)
        op = d["action"]
        reviewer = "" if op == "observe" else authority(verify, raw)
        req = d.pop("request")
        body = canonical(d)
        intent = digest([sha(body), reviewer])
        k, work, job = identity(d["address"])
        with self._db(True) as (c, vault):
            check(d["vault"] == vault, "wrong vault")
            prior = c.execute("SELECT * FROM retries WHERE id=?", (digest(req),)).fetchone()
            if prior:
                check(prior["intent"] == intent, "id collision")
            else:
                prior = c.execute(
                    "SELECT * FROM retries WHERE intent=? LIMIT 1", (intent,)
                ).fetchone()
            tip = self._head(c, k)
            if prior:
                ref = prior["ref"]
                self._entry(c, ref)
                c.execute("INSERT OR IGNORE INTO retries VALUES(?,?,?)", (digest(req), intent, ref))
                return dict(result="duplicate", revision=ref, base=tip, current=tip == ref)
            old = self._entry(c, tip) if tip else None
            current = old["state"] if old else "empty"
            check(current != "forgotten" and (current != "withdrawn" or op == "forget"), "retired")
            parent = self._entry(c, d["base"]) if d["base"] else None
            if parent:
                check(parent["k"] == k and parent["body"] is not None, "wrong field")
            decisions = ("confirm", "resolve", "dispute")
            sibling = (
                op in decisions
                and old
                and old["action"] in decisions
                and old["parent"] == d["base"]
                and current in ("confirmed", "disputed")
            )
            check(d["base"] == tip or sibling, "stale")
            check(current != "approved" or op in ("withdraw", "forget"), "sealed")
            if op == "confirm":
                check(parent["state"] in ("pending", "confirmed"), "resolve dispute first")
            if op == "resolve":
                check(parent["state"] == "disputed", "no dispute")
            if op == "approve":
                check(current == "confirmed", "confirm first")
                prev = unpack(old["body"])
                check((d["value"], d["uses"]) == (prev["value"], prev["uses"]), "approval mismatch")
            for dep in d["uses"]:
                check(self._entry(c, dep)["k"] != k, "self reference")
                check(self._valid(c, dep, work) == "ok", "stale dependency")
            state = dict(
                observe="pending",
                confirm="confirmed",
                dispute="disputed",
                resolve="confirmed",
                approve="approved",
                withdraw="withdrawn",
                forget="forgotten",
            )[op]
            if sibling:
                prev = unpack(old["body"])
                if op != old["action"] or (d["value"], d["uses"]) != (prev["value"], prev["uses"]):
                    state = "disputed"
                else:
                    state = "support"
            ref = digest([sha(body), reviewer, state])
            c.execute(
                "INSERT INTO entries(ref,k,work,job,parent,action,state,body,reviewer,at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?)",
                (ref, k, work, job, d["base"], op, state, body, reviewer, time.time_ns() // 1000),
            )
            c.execute("INSERT INTO retries VALUES(?,?,?)", (digest(req), intent, ref))
            for dep in d["uses"]:
                c.execute("INSERT INTO edges VALUES(?,?)", (dep, ref))
            if state != "support" and (op != "observe" or not tip):
                c.execute("INSERT OR REPLACE INTO heads VALUES(?,?,?)", (k, ref, job))
                tip = ref
            if op == "forget":
                c.execute("UPDATE entries SET body=NULL,reviewer='' WHERE k=?", (k,))
            if state in GOOD:
                check(self._valid(c, ref, work) == "ok", "bounded dependency check")
            return dict(result=state, revision=ref, base=tip, current=tip == ref)

    def read(self, address, *, purpose="work", revision=None, before=None, limit=12):
        check(purpose in ("work", "source", "history") and type(limit) is int and 1 <= limit <= 32)
        check(
            before is None or (type(before) is int and 0 < before < 2**63 and purpose == "history")
        )
        check(revision is None or (token(revision) and purpose == "history"))
        k, work, _ = identity(address)
        if not self.path.exists():
            check(not self.stop(), "withheld")
            return dict(state="missing")
        with self._db() as (c, vault):
            ref = self._head(c, k)
            if not ref:
                return dict(state="missing")
            e = self._entry(c, ref)
            out = dict(state=e["state"], revision=ref, vault=vault, automatic_action=False)
            if e["state"] in DEAD:
                return out
            if purpose == "history":
                q = "SELECT ref FROM entries WHERE k=? AND serial<?"
                args = [k, before or 2**63 - 1]
                if revision:
                    q += " AND ref=?"
                    args.append(revision)
                rows = c.execute(q + " ORDER BY serial DESC LIMIT ?", (*args, limit + 1)).fetchall()
                items = []
                for row in rows[:limit]:
                    item = self._entry(c, row[0])
                    status = self._valid(c, row[0], work, archive=True)
                    entry = dict(
                        serial=item["serial"],
                        at_us=item["at"],
                        revision=item["ref"],
                        state=item["state"],
                        current=item["ref"] == ref,
                        availability=status,
                    )
                    if status == "ok":
                        data = unpack(item["body"])
                        entry.update(
                            {
                                a: data[a]
                                for a in ("value", "origin", "evidence", "base", "uses", "action")
                            }
                        )
                        entry["reviewer"] = item["reviewer"]
                    items.append(entry)
                return dict(out, history=items, more=len(rows) > limit, historical=True)
            if purpose == "source":
                return dict(out, source=address["source"], region=address["region"])
            if e["state"] in GOOD:
                validity = self._valid(c, ref, work)
                if validity != "ok":
                    return dict(out, state=validity)
                data = unpack(e["body"])
                out.update(
                    value=data["value"],
                    evidence=data["evidence"],
                    origin=data["origin"],
                    reviewer=e["reviewer"],
                )
            return out

    def record_use(self, ref, phase, consumer, evidence, *, verify):
        check(token(ref) and phase in ("found", "shown", "used", "accepted"))
        check(token(consumer) and token(evidence))
        with self._db() as (c, vault):
            msg = canonical(
                dict(vault=vault, ref=ref, phase=phase, consumer=consumer, evidence=evidence)
            )
        authority(verify, msg)
        with self._db(True) as (c, now):
            check(now == vault, "wrong vault")
            e = self._entry(c, ref)
            # Retrieval/display receipts may describe earlier, unconfirmed observations.
            # These receipts do not promote them, and never create invalidation edges.
            check(
                self._valid(c, ref, e["work"], archive=phase in ("found", "shown")) == "ok",
                "not eligible",
            )
            return bool(
                c.execute(
                    "INSERT OR IGNORE INTO receipt VALUES(?,?,?,?)",
                    (ref, phase, consumer, evidence),
                ).rowcount
            )

    def impact(self, ref):
        check(token(ref))
        with self._db() as (c, vault):
            root = self._entry(c, ref)
            todo = [ref]
            seen = set()
            notices = []
            affected = []
            snapshot = ({}, {})
            truncated = False
            while todo:
                r = todo.pop()
                if r in seen:
                    continue
                if len(seen) >= BOUND:
                    truncated = True
                    break
                seen.add(r)
                e = self._entry(c, r)
                check(e["work"] == root["work"], "foreign dependency")
                if r != ref and self._head(c, e["k"]) == r:
                    affected.append(
                        dict(revision=r, state=self._valid(c, r, e["work"], _snapshot=snapshot))
                    )
                left = BOUND - len(notices)
                records = c.execute(
                    "SELECT * FROM receipt WHERE ref=? LIMIT ?", (r, left + 1)
                ).fetchall()
                notices.extend(dict(row) for row in records[:left])
                truncated |= len(records) > left
                deps = c.execute(
                    "SELECT dst FROM edges WHERE src=? LIMIT ?", (r, BOUND + 1)
                ).fetchall()
                truncated |= len(deps) > BOUND
                todo.extend(row[0] for row in deps[:BOUND])
            return dict(
                registered_descendants=affected,
                events=notices,
                truncated=truncated,
                coverage="registered_only",
                unknown_uses_possible=True,
            )

    def alert(self, job):
        # A bare job number is never enough for values or even a field lookup.
        if not word(job) or not self.path.is_file() or self.stop():
            return None
        with self._db() as (c, _):
            rows = c.execute("SELECT k,ref FROM heads WHERE job=? LIMIT 16", (digest(job),))
            for row in rows:
                head = self._head(c, row["k"])
                entry = self._entry(c, head)
                if entry["state"] == "disputed" or (
                    entry["state"] in GOOD and self._valid(c, head, entry["work"]) == "ok"
                ):
                    return "有分欄核對紀錄，請用原件版本和批次查有效值。勿將歷史回條當現況。"
