"""Versioned evidence forest. Router terms are disposable. Only verified spans are evidence.

Character positions count Python Unicode code points, byte positions count UTF-8 bytes,
including any BOM or CR in the original. References belong to one scope and revision.
Integrity checks detect inconsistent local state, not an adversary rewriting every hash.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import sqlite3
import time
import unicodedata
from collections import Counter
from contextlib import contextmanager
from pathlib import Path

_FAN = 4
_WIDTH = 640
_FRINGE = 80
_SCHEMA = """
CREATE TABLE IF NOT EXISTS t38_docs(
 id INTEGER PRIMARY KEY, scope TEXT NOT NULL, source TEXT NOT NULL, kind TEXT NOT NULL,
 stamp INTEGER NOT NULL, body BLOB NOT NULL, size INTEGER NOT NULL, sha TEXT NOT NULL,
 top INTEGER NOT NULL, root TEXT NOT NULL, previous TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS t38_ver ON t38_docs(scope,source,id DESC);
CREATE TABLE IF NOT EXISTS t38_nodes(
 id INTEGER PRIMARY KEY, doc INTEGER NOT NULL REFERENCES t38_docs(id),
 level INTEGER NOT NULL, n INTEGER NOT NULL, lo INTEGER NOT NULL, hi INTEGER NOT NULL,
 terms TEXT NOT NULL, seal TEXT NOT NULL, UNIQUE(doc,level,n));
CREATE VIRTUAL TABLE IF NOT EXISTS t38_route USING fts5(terms,tokenize='unicode61 remove_diacritics 0');
"""
_PARTS = re.compile(
    r"[\u3400-\u9fff\uf900-\ufaff\u3040-\u30ff]+|[^\W_\u3400-\u9fff\uf900-\ufaff\u3040-\u30ff]+(?:[._-][a-zA-Z0-9]+)*"
)
# These are bilingual navigation cues only. They never become an inferred claim.
_CUES = (
    ("語義", "語意", "semantic"),
    ("概念", "concept"),
    ("壓縮", "compression", "compaction"),
    ("原文", "原件", "原始資料", "raw"),
    ("來源", "source", "provenance"),
    ("證據", "evidence"),
    ("記憶", "memory"),
    ("執行", "execute", "executable"),
    ("遞迴", "recursive"),
    ("檢索", "搜尋", "retrieval"),
    ("愛馬仕", "hermes"),
    ("須彌界", "須彌芥", "sumeru"),
    ("驗收器", "驗證器", "validator", "validators"),
    ("權重", "weights"),
    ("上游", "upstream"),
    ("例外", "exception", "exceptions"),
    ("失敗", "failure", "failed"),
    ("摘要", "summary"),
    ("文件", "文檔", "document"),
    ("過期", "失效", "stale", "invalid"),
    ("回放", "重播", "replay"),
    ("上傳", "uploaded", "upload"),
    ("下載", "download"),
    ("伺服器", "server"),
    ("可執行", "能跑", "runnable", "executable"),
    ("概念化", "conceptual"),
    ("最早", "首次", "第一個", "first"),
    ("版本", "version", "release"),
    ("保留", "保存", "preserve", "preserved"),
    ("同一", "相同", "same"),
    ("網站", "網頁", "website", "websites"),
    ("模型", "model", "models"),
    ("更正", "改口", "correction", "corrected"),
    ("編號", "識別碼", "identifier"),
    ("修正", "修復", "repair", "fix"),
    ("衝突", "矛盾", "conflict", "collision"),
    ("延遲", "耗時", "latency"),
    ("基線", "對照組", "baseline"),
    ("驗證", "verification"),
    ("不同", "相異", "different"),
    ("錯誤", "出錯", "bug", "error", "wrong"),
    ("更新", "update"),
    ("撤銷", "revoked", "cancelled"),
    ("任務", "作業", "task"),
    ("留言", "回覆", "comment", "reply"),
    ("話題", "討論串", "thread"),
    ("推翻", "反駁", "否證", "falsification", "self-falsification"),
    ("數學", "mathematics"),
    ("物理", "physics"),
    ("化學", "chemistry"),
    ("壓力測試", "stress"),
    ("軟體", "software"),
    ("硬體", "hardware"),
    ("範圍", "scope"),
    ("條件", "condition", "conditional"),
    ("受限", "限制", "limited"),
    ("授權", "permission", "authorization"),
    ("重新", "再試", "retry", "again"),
)


def _norm(text):
    return unicodedata.normalize("NFKC", text).casefold()


def _words(text):
    for match in _PARTS.finditer(_norm(text)):
        w = match[0]
        if (
            "\u3040" <= w[0] <= "\u30ff"
            or "\u3400" <= w[0] <= "\u9fff"
            or "\uf900" <= w[0] <= "\ufaff"
        ):
            for i in range(max(1, len(w) - 1)):
                yield w[i : i + 2]
        else:
            yield w


def _sha(blob):
    return hashlib.sha256(blob).hexdigest()


def _seal(*parts):
    return _sha(json.dumps(parts, ensure_ascii=False, separators=(",", ":")).encode())


def _node(level, n, lo, hi, terms, children=()):
    return level, n, lo, hi, terms, _seal("route-1", level, n, lo, hi, terms, children)


def _layers(text, compact=True):
    """Disjoint evidence leaves with a small overlapping search window.
    Each parent keeps up to 24 recurring cues, with a reserved slot per child.
    Direct leaf retrieval preserves rare identifiers omitted by upper levels.
    """
    level = 0
    rows = []
    lo = 0
    while lo < len(text) or not rows:
        hi = min(len(text), lo + _WIDTH)
        if hi < len(text):
            pos = text.rfind("\n", lo + _WIDTH * 2 // 3, hi)
            if pos != -1:
                hi = pos + 1
        words = _words(text[max(0, lo - _FRINGE) : hi + _FRINGE])
        if compact:
            # Posting lists only need membership. The complete text stays in body.
            words = dict.fromkeys(words)
        terms = " ".join(words)
        rows.append(_node(level, len(rows), lo, hi, terms))
        lo = hi
    yield rows
    while len(rows) > 1:
        upper = []
        level += 1
        for i in range(0, len(rows), _FAN):
            group = rows[i : i + _FAN]
            counts = Counter()
            reserved = []
            for child in group:
                local = Counter(child[4].split())
                # Preserve the first cue too. Dates and headings often occur once.
                reserved.extend(list(local)[:1])
                counts.update({k: min(v, 3) for k, v in local.items()})
            keys = list(dict.fromkeys(reserved + [k for k, _ in counts.most_common(24)]))
            upper.append(
                _node(
                    level,
                    len(upper),
                    group[0][2],
                    group[-1][3],
                    " ".join(keys[:24]),
                    [x[-1] for x in group],
                )
            )
        yield upper
        rows = upper


def _root(doc, node_seal):
    return _seal(
        "tree-1",
        *[
            doc[k]
            for k in ("id", "scope", "source", "kind", "stamp", "size", "sha", "top", "previous")
        ],
        node_seal,
    )


def _valid(name):
    if not isinstance(name, str) or not name.strip():
        raise ValueError("a nonempty name is required")
    return name


def _latest(d="d"):
    return (
        f"{d}.id=(SELECT MAX(t.id) FROM t38_docs t WHERE t.scope={d}.scope AND t.source={d}.source)"
    )


class Tree:
    """A local SQLite file, one independent tree per versioned UTF-8 source."""

    def __init__(self, db_path):
        self.db = sqlite3.connect(str(db_path), timeout=15)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.executescript(_SCHEMA)
        self.warnings = []

    def close(self):
        self.db.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    @contextmanager
    def _txn(self, write=False):
        with self.db:
            self.db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield

    def _one(self, sql, *args):
        return self.db.execute(sql, args).fetchone()

    def put(self, source, text, scope="default"):
        return self.put_many([(source, text)], scope)[0]

    def put_many(self, pairs, scope="default"):
        _valid(scope)
        with self._txn(True):
            return [
                self._save(scope, _valid(name), text.encode("utf-8"), "text")
                for name, text in pairs
            ]

    def add_file(self, path, scope="default"):
        return self.add_files([path], scope)[0]

    def add_files(self, paths, scope="default"):
        _valid(scope)
        with self._txn(True):
            return [
                self._save(scope, str(p), p.read_bytes(), "file")
                for p in (Path(path).absolute() for path in paths)
            ]

    def _save(self, scope, source, body, kind):
        old = self._one(
            "SELECT id,kind,sha,root FROM t38_docs WHERE scope=? AND source=? ORDER BY id DESC LIMIT 1",
            scope,
            source,
        )
        digest = _sha(body)
        if old:
            if old["kind"] != kind:
                raise ValueError("source kind changed")
            if old["sha"] == digest:
                row = self._doc(scope, old["id"])
                self._check_body(row, False)
                self._verify_path(row, row["top"], 0)
                return old["id"]
            self.db.execute(
                "DELETE FROM t38_route WHERE rowid IN (SELECT id FROM t38_nodes WHERE doc=?)",
                (old["id"],),
            )
        text = body.decode("utf-8")
        layers = list(_layers(text))
        did = self.db.execute(
            "INSERT INTO t38_docs(scope,source,kind,stamp,body,size,sha,top,root,previous) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (
                scope,
                source,
                kind,
                time.time_ns(),
                body,
                len(text),
                digest,
                len(layers) - 1,
                "",
                old["root"] if old else "",
            ),
        ).lastrowid
        for rows in layers:
            self.db.executemany(
                "INSERT INTO t38_nodes(doc,level,n,lo,hi,terms,seal) VALUES(?,?,?,?,?,?,?)",
                ((did, *row) for row in rows),
            )
        self.db.execute(
            "INSERT INTO t38_route(rowid,terms) SELECT id,terms FROM t38_nodes WHERE doc=?", (did,)
        )
        seal = _root(self._doc(scope, did), layers[-1][0][-1])
        self.db.execute("UPDATE t38_docs SET root=? WHERE id=?", (seal, did))
        return did

    def _doc(self, scope, did, historical=False):
        sql = "SELECT * FROM t38_docs d WHERE scope=? AND id=?"
        row = self._one(sql if historical else sql + " AND " + _latest(), scope, did)
        if row is None:
            raise ValueError("reference missing, superseded or outside scope")
        return row

    @staticmethod
    def _check_body(doc, live):
        blob = doc["body"]
        if not isinstance(blob, bytes) or _sha(blob) != doc["sha"]:
            raise ValueError("snapshot mismatch")
        if live and doc["kind"] == "file":
            try:
                now = Path(doc["source"]).read_bytes()
            except OSError as exc:
                raise ValueError("source unavailable") from exc
            if now != blob:
                raise ValueError("source changed")
        text = blob.decode("utf-8")
        if len(text) != doc["size"]:
            raise ValueError("source size mismatch")
        return text

    def _children(self, did, level, n):
        return self.db.execute(
            "SELECT * FROM t38_nodes WHERE doc=? AND level=? AND n>=? AND n<? ORDER BY n",
            (did, level - 1, n * _FAN, (n + 1) * _FAN),
        ).fetchall()

    def _verify_path(self, doc, level, n):
        if not 0 <= level <= doc["top"] <= 64:
            raise ValueError("invalid level")
        first = None
        for height in range(level, doc["top"] + 1):
            row = self._one(
                "SELECT * FROM t38_nodes WHERE doc=? AND level=? AND n=?", doc["id"], height, n
            )
            if not row:
                raise ValueError("node missing")
            if first is None:
                first = row
            children = [x["seal"] for x in self._children(doc["id"], height, n)] if height else ()
            computed = _node(height, n, row["lo"], row["hi"], row["terms"], children)[-1]
            if computed != row["seal"]:
                raise ValueError("route mismatch")
            n //= _FAN
        if row["n"] != 0 or _root(doc, computed) != doc["root"]:
            raise ValueError("root mismatch")
        return first

    def _span(self, doc, text, n, lo, hi, historical, score=None):
        leaf = self._verify_path(doc, 0, n)
        if (
            not 0 <= lo < hi <= len(text)
            or lo >= leaf["hi"] + _FRINGE
            or hi <= leaf["lo"] - _FRINGE
        ):
            raise ValueError("invalid evidence range")
        prefix = f"v38.{doc['id']}.{n}.{lo}.{hi}"
        ref = prefix + "." + _seal(doc["root"], prefix)
        start = len(text[:lo].encode())
        quote = text[lo:hi]
        return dict(
            source=doc["source"],
            quote=quote,
            start=lo,
            end=hi,
            byte_start=start,
            byte_end=start + len(quote.encode()),
            ref=ref,
            revision=doc["id"],
            sha256=doc["sha"],
            depth=doc["top"] + 1,
            verified=True,
            historical=historical,
            score=score,
            clipped_before=lo > 0,
            clipped_after=hi < len(text),
        )

    def read(self, ref, scope="default", historical=False):
        return self.expand(ref, scope, before=0, after=0, historical=historical)

    def expand(self, ref, scope="default", before=320, after=320, historical=False):
        """Recover context on either side of a clipped quote, in the same version."""
        _valid(scope)
        if not (isinstance(before, int) and isinstance(after, int) and before >= 0 and after >= 0):
            raise ValueError("nonnegative context lengths required")
        match = re.fullmatch(
            r"v38\.(\d{1,18})\.(\d{1,18})\.(\d{1,18})\.(\d{1,18})\.[a-f0-9]{64}", ref
        )
        if not match:
            raise ValueError("malformed reference")
        did, n, lo, hi = map(int, match.groups())
        with self._txn():
            doc = self._doc(scope, did, historical)
            self._verify_path(doc, 0, n)
            text = self._check_body(doc, not historical)
            result = self._span(doc, text, n, lo, hi, historical)
            if ref != result["ref"]:
                raise ValueError("invalid reference")
            if before or after:
                result = self._span(
                    doc, text, n, max(0, lo - before), min(len(text), hi + after), historical
                )
            return result

    def browse(self, query, labels, scope="default", limit=5, chars=400):
        """Use an existing table of contents {source: display title} as a separate
        route. Labels are never returned as evidence. Show the opening passage
        from each matching source, with an expandable reference.
        """
        _valid(scope)
        if not isinstance(limit, int) or not isinstance(chars, int) or limit < 1 or chars < 1:
            raise ValueError("positive integers required")
        self.warnings = []
        q = set(_words(query))
        topics = [(str(name), set(_words(label))) for name, label in labels.items()]
        frequencies = Counter(w for _, terms in topics for w in terms)

        def score(terms):
            return sum(
                math.log((len(topics) + 1) / frequencies[w]) for w in sorted(terms & q)
            ) / math.sqrt(len(terms) or 1)

        ranked = sorted(((score(terms), name) for name, terms in topics if terms & q), reverse=True)
        hits = []
        with self._txn():
            for weight, name in ranked:
                row = self._one(
                    "SELECT * FROM t38_docs WHERE scope=? AND source=? ORDER BY id DESC LIMIT 1",
                    scope,
                    name,
                )
                if not row or not row["size"]:
                    continue
                try:
                    self._verify_path(row, 0, 0)
                    text = self._check_body(row, True)
                    hit = self._span(
                        row, text, 0, 0, min(len(text), chars), False, round(weight, 3)
                    )
                    hit["match"] = "title_only"
                    hits.append(hit)
                except ValueError as err:
                    self.warnings.append("revision %d: %s" % (row["id"], err))
                if len(hits) >= limit:
                    break
        return hits

    def guide(self, source, scope="default", level=None, n=0):
        """Return routing terms and expandable locations, never a citable summary."""
        with self._txn():
            row = self._one(
                "SELECT * FROM t38_docs WHERE scope=? AND source=? ORDER BY id DESC LIMIT 1",
                _valid(scope),
                str(source),
            )
            if not row:
                raise ValueError("missing source")
            if level is None:
                level = row["top"]
            node = self._verify_path(row, level, n)
            self._check_body(row, True)
            children = self._children(row["id"], level, n) if level else []
            return dict(
                navigation_only=True,
                source=row["source"],
                revision=row["id"],
                level=level,
                n=n,
                start=node["lo"],
                end=node["hi"],
                terms=node["terms"].split()[:24],
                children=[dict(level=level - 1, n=x["n"]) for x in children],
            )

    def _candidates(self, scope, expr, budget, query):
        """Keep a direct leaf channel. Summaries can add hits, never veto them."""
        query_nodes = (
            "SELECT r.rowid,r.terms AS indexed,n.*,d.id AS did FROM t38_route r "
            "JOIN t38_nodes n ON n.id=r.rowid JOIN t38_docs d ON n.doc=d.id "
            "WHERE t38_route MATCH ? AND d.scope=? AND " + _latest() + " ORDER BY rank LIMIT ?"
        )
        hits = {}
        for row in self.db.execute(query_nodes, (expr, scope, budget)):
            if row["indexed"] != row["terms"]:
                self.warnings.append("index mismatch")
                continue
            if not row["level"]:
                hits[row["id"]] = row
            else:
                # Descend the best matching path while retaining all direct leaves.
                while row["level"]:
                    children = self._children(row["doc"], row["level"], row["n"])
                    if not children:
                        self.warnings.append("missing branch")
                        break
                    row = max(children, key=lambda x: len(set(x["terms"].split()) & query))
                if row["level"] == 0 and set(row["terms"].split()) & query:
                    hits[row["id"]] = row
        return hits

    def search(self, query, scope="default", limit=5, chars=400):
        """Return exact quotes, not answers. The bound chars is per result.
        Warnings are accessible on self.warnings, with no stale content returned.
        """
        _valid(scope)
        self.warnings = []
        if not isinstance(limit, int) or not isinstance(chars, int) or limit < 1 or chars < 1:
            raise ValueError("positive integers required")
        needle = query.strip()
        if not needle:
            return []
        q = _norm(needle)
        words = list(dict.fromkeys(_words(q)))[:64]
        direct = set(words)
        cues = set()
        groups = []
        for group in _CUES:
            if any(w in direct if w.isascii() else w in q for w in group):
                targets = [set(_words(w)) for w in group]
                groups.append(targets)
                cues.update(*targets)
        cues -= direct
        mixed = any(not w.isascii() for w in direct)
        # Explicit foreign terms in a CJK question often identify the topic better
        # than conversational bigrams. Count each concept once across languages.
        anchors = {w for w in direct if mixed and w.isascii() and len(w) >= 3}

        def relevance(tokens):
            overlap = sum(any(t <= tokens for t in group) for group in groups)
            return (
                len(tokens & direct)
                + 2 * len(tokens & anchors)
                + 4 * len(tokens & ids)
                + 1.7 * overlap
            )

        # A missing mixed identifier is not evidence for another object's code.
        ids = {w for w in words if re.search("[a-z]", w) and re.search("[0-9]", w)}
        ranked = {}
        with self._txn():
            if words:
                expression = " OR ".join('"' + w + '"' for w in words)
                if ids:
                    expression = (
                        "("
                        + expression
                        + ") AND ("
                        + " OR ".join('"' + w + '"' for w in sorted(ids))
                        + ")"
                    )
                ranked.update(self._candidates(scope, expression, max(24, limit * 6), direct))
                if cues and not ids:
                    ranked.update(
                        self._candidates(
                            scope,
                            " OR ".join('"' + w + '"' for w in sorted(cues)),
                            max(8, limit * 3),
                            cues,
                        )
                    )
            if not ranked and (len(needle) == 1 or not words):
                for row in self.db.execute(
                    "SELECT d.id,instr(CAST(d.body AS TEXT),?)-1 AS pos FROM t38_docs d WHERE scope=? AND "
                    + _latest()
                    + " AND pos>=0 ORDER BY d.id DESC LIMIT ?",
                    (needle, scope, limit * 2),
                ):
                    leaf = self._one(
                        "SELECT * FROM t38_nodes WHERE doc=? AND level=0 AND lo<=? AND hi>?",
                        row["id"],
                        row["pos"],
                        row["pos"],
                    )
                    if leaf:
                        ranked[leaf["id"]] = leaf

            def weight(node):
                terms = set(node["terms"].split())
                return relevance(terms)

            rows = sorted(ranked.values(), key=weight, reverse=True)
            result, cache, seen = {}, {}, set()
            for node in rows:
                did = node["doc"]
                if did in seen:
                    continue
                try:
                    if did not in cache:
                        doc = self._doc(scope, did)
                        self._verify_path(doc, 0, node["n"])
                        cache[did] = (doc, self._check_body(doc, True))
                    doc, text = cache[did]
                    window_lo = max(node["lo"] - _FRINGE, 0)
                    window_hi = min(len(text), node["hi"] + _FRINGE)
                    passage = text[window_lo:window_hi]
                    terms = set(node["terms"].split())
                    matches = (
                        (terms & ids) or (terms & anchors) or (terms & direct) or (terms & cues)
                    )
                    if ids and not (terms & ids):
                        continue
                    location = _locate(passage, needle, matches)
                    if location is None:
                        continue
                    pos, width, exact = location
                    if width > chars:
                        self.warnings.append("insufficient span budget")
                        continue
                    lo, hi = _excerpt(text, window_lo + pos, width, chars)
                    quote = text[lo:hi]
                    hits = set(_words(quote))
                    score = round(relevance(hits) + (3 if exact else 0), 3)
                    hit = self._span(doc, text, node["n"], lo, hi, False, score)
                    hit["match"] = "literal" if exact else "words" if hits & direct else "related"
                    # A short leaf near the end can outrank an earlier literal
                    # match in BM25. Compare the evidence before collapsing pages.
                    if did not in result or score > result[did]["score"]:
                        result[did] = hit
                except ValueError as err:
                    self.warnings.append("revision %d: %s" % (did, err))
                    result.pop(did, None)
                    seen.add(did)
            return sorted(result.values(), key=lambda item: -item["score"])[:limit]

    def stats(self, scope="default"):
        _valid(scope)
        with self._txn():
            doc = self._one(
                "SELECT count(*) AS documents,coalesce(sum(size),0) AS characters,"
                "coalesce(sum(length(body)),0) AS bytes,coalesce(max(top)+1,0) AS max_depth "
                "FROM t38_docs d WHERE scope=? AND " + _latest(),
                scope,
            )
            counts = self._one(
                "SELECT count(*) AS nodes,coalesce(sum(level=0),0) AS leaves,"
                "coalesce(sum(CASE WHEN level=top THEN length(terms) ELSE 0 END),0) AS root_characters "
                "FROM t38_docs d JOIN t38_nodes n ON n.doc=d.id WHERE scope=? AND " + _latest(),
                scope,
            )
            return dict(
                **dict(doc),
                **dict(counts),
                revisions=self._one("SELECT count(*) FROM t38_docs WHERE scope=?", scope)[0],
            )

    def audit(self, scope="default"):
        """Reconstruct every level including earlier snapshots. Compare live files for latest only."""
        _valid(scope)
        errors, prior = [], {}
        checked = 0
        with self._txn():
            sql = (
                "SELECT *,("
                + _latest()
                + ") AS live FROM t38_docs d WHERE scope=? ORDER BY source,id"
            )
            for doc in self.db.execute(sql, (scope,)):
                checked += 1
                try:
                    if doc["previous"] != prior.get(doc["source"], ""):
                        raise ValueError("revision chain mismatch")
                    text = self._check_body(doc, False)
                    rebuilt = list(_layers(text))
                    # Initial lab snapshots included duplicate leaf terms.
                    if doc["root"] != _root(doc, rebuilt[-1][0][-1]):
                        rebuilt = list(_layers(text, compact=False))
                    if doc["top"] != len(rebuilt) - 1 or doc["root"] != _root(
                        doc, rebuilt[-1][0][-1]
                    ):
                        raise ValueError("root mismatch")
                    if doc["live"] and doc["kind"] == "file":
                        self._check_body(doc, True)
                    actual = self.db.execute(
                        "SELECT level,n,lo,hi,t.terms,seal,r.terms FROM t38_nodes t "
                        "LEFT JOIN t38_route r ON r.rowid=t.id WHERE doc=? ORDER BY level,n",
                        (doc["id"],),
                    )
                    for layer in rebuilt:
                        for expected in layer:
                            entry = actual.fetchone()
                            if (
                                entry is None
                                or tuple(entry[:6]) != expected
                                or entry[6] != (expected[4] if doc["live"] else None)
                            ):
                                raise ValueError("damaged route or index")
                    if actual.fetchone():
                        raise ValueError("extra nodes")
                except (ValueError, TypeError, sqlite3.DatabaseError) as exc:
                    errors.append(dict(source=doc["source"], revision=doc["id"], error=str(exc)))
                prior[doc["source"]] = doc["root"]
        return dict(ok=not errors, documents=len(prior), revisions=checked, errors=errors)


def _locate(text, needle, matches):
    literal = re.search(re.escape(needle), text, re.IGNORECASE)
    if literal:
        return literal.start(), len(literal[0]), True
    if not matches:
        return None
    # Locate by original code point even if NFKC/case folding changed widths.
    choices = []
    for part in _PARTS.finditer(text):
        tokens = matches & set(_words(part[0]))
        if not tokens:
            continue
        word = min(tokens, key=lambda t: (-len(t), t))
        offset = part[0].lower().find(word)
        if offset < 0:
            choices.append((len(tokens), part.start(), len(part[0])))
        else:
            choices.append((len(tokens), part.start() + offset, len(word)))
    if choices:
        _, pos, width = max(choices, key=lambda x: x[0])
        return pos, width, False
    return None


def _excerpt(text, pos, width, chars):
    if len(text) <= chars:
        return 0, len(text)
    # Keep the target in view. Favor whole lines to avoid cutting a qualifier.
    lo = min(max(0, pos - (chars - width) // 2), len(text) - chars)
    hi = lo + chars
    if lo > 0:
        p = text.find("\n", lo, pos)
        if p != -1:
            lo = p + 1
    if hi < len(text):
        p = text.rfind("\n", pos + width, hi)
        if p != -1:
            hi = p + 1
    return lo, hi
