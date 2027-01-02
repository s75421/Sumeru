"""Bounded lexical leads for questions whose wording changed since the original."""

from __future__ import annotations

import re
import time

from .journal import contains, excerpt, fold, tokens

_CJK = "\u3400-\u9fff\uf900-\ufaff\U00020000-\U000323af\u3040-\u30ff\uac00-\ud7af"
_WORD = rf"[^\W_{_CJK}]"
_RUN = re.compile(rf"([{_CJK}]+)|({_WORD}+(?:[-_.]{_WORD}+)*)")
_POSTINGS = """SELECT rowid FROM grams WHERE grams MATCH ? AND rowid<=?
               ORDER BY rowid {} LIMIT ?"""


def _probes(query, cap):
    """Keep original spellings and positions. Only journal-encoded terms enter MATCH."""
    words, pairs = {}, {}
    number_end = None
    for m in _RUN.finditer(query):
        raw = m.group()
        key = fold(raw)
        after_number = number_end is not None and not query[number_end : m.start()].strip()
        number_end = m.end() if key[0].isdigit() and not any(c.isalpha() for c in key) else None
        if after_number and len(key) <= 3:
            continue
        if len(key) < 2 or len(set(key)) < 2 or key in (key + key)[1:-1]:
            continue
        if m[2]:
            letters = sum(c.isalpha() for c in key)
            if len(key) > 64 or letters < (4 if key[0].isdigit() else 1):
                continue
            words.setdefault(key, (m.start(), raw, None))
        else:
            for i in range(len(raw) - 1):
                pair = fold(raw[i : i + 2])
                if len(set(pair)) > 1:
                    pairs.setdefault(pair, (m.start(), raw, i))
    # Keep a sample across the question, including its tail.
    items = list(words.items()) + list(pairs.items())
    if len(items) > cap:
        items = [items[i * (len(items) - 1) // (cap - 1)] for i in range(cap)]
    return dict(items)


def _has_word(body, key):
    """Reject prefixes/suffixes of longer identifiers, including joined components."""
    if key not in body:
        return False
    if not key.isascii():
        return contains(body, key)
    pattern = r"(?<![a-z0-9])(?<![a-z0-9][._-])" + re.escape(key) + r"(?![a-z0-9]|[._-][a-z0-9])"
    return re.search(pattern, body) is not None


def identifiers(query):
    """Preserve combined codes and separate version/number components as written."""
    return {
        m.group()
        for m in _RUN.finditer(fold(query))
        if m[2] and any(c.isdecimal() for c in m.group())
    }


def compatible(query_ids, body):
    return all(_has_word(body, key) for key in query_ids)


def _spans(body, hits, probes):
    """Extend verified pairs into contiguous phrases. Count repeated evidence once."""
    spans = []
    for key in sorted(hits, key=lambda k: probes[k][0] + (probes[k][2] or 0)):
        start, raw, i = probes[key]
        if i is None:
            if _has_word(body, key):
                spans.append((start, raw, hits[key], True))
            continue
        last = spans[-1][0] + len(spans[-1][1]) if spans else 0
        if start + i < last:
            continue
        if key not in body:
            continue
        left, right = i, i + 2
        while (
            left
            and start + left > last
            and right - left < 32
            and fold(raw[left - 1 : right]) in body
        ):
            left -= 1
        while right < len(raw) and right - left < 32 and fold(raw[left : right + 1]) in body:
            right += 1
        phrase = raw[left:right]
        distinct = {fold(phrase[j : j + 2]) for j in range(len(phrase) - 1)}
        # An adjacent pair skipped by sampling was verified during extension.
        score = sum(hits.get(p, 1) for p in distinct)
        spans.append((start + left, phrase, score, False))
    return spans


def _frame(span, question, body):
    """Detect a shared question frame with different words in its open slot."""
    start, term, _, word = span
    if word:
        return False
    before, after = question[:start], question[start + len(term) :]
    if not ((before and before[-1].isalnum()) or (after and after[0].isalnum())):
        return False  # Standalone query term.
    key = fold(term)
    first, last = body.find(key), body.rfind(key) + len(key)
    return (len(before) <= 1 and first <= 1 and len(after) >= 2 and len(body) - last >= 2) or (
        len(after) <= 1 and len(body) - last <= 1 and len(before) >= 2 and first >= 2
    )


def _supported(spans, question, body, quick):
    if not spans or len(set("".join(fold(s[1]) for s in spans))) < 3:
        return False
    if all(_frame(s, question, body) for s in spans):
        return False
    if len(spans) >= 2:
        return any(s[2] >= 2 for s in spans) or (not quick and len(spans) >= 3)
    _, term, score, word = spans[0]
    key = fold(term)
    if word:
        if not any(c.isdigit() for c in key) and len(_RUN.findall(question)) >= 3:
            return False
        return score >= 2 and len(key) >= (5 if quick else 4)
    if (
        spans[0][0] <= 3
        and body.find(key) <= 3
        and len(question) - spans[0][0] - len(key) >= 4
        and len(body) - body.find(key) - len(key) >= 4
    ):
        return False
    return len(key) >= 3 and score >= (4 if quick else 3)


def discover(db, query, *, at, exclude=None, role=None, limit=3, quick=False):
    """Return partial matches, never exact hits. A hook without role labels uses users only."""
    if not 1 <= limit <= 100:
        raise ValueError("limit")
    n = db.cutoff(at)
    if not n or role not in (None, "user", "assistant") or not 3 <= len(query) <= 4096:
        return []
    if quick and not role:
        role = "user"
    start = time.monotonic()
    budget = 0.025 if quick else 0.075
    cap = 20 if quick else 36
    probes = _probes(query, 40 if quick else 96)
    codes = identifiers(query)
    pool = {}
    for key in probes:
        if time.monotonic() - start > budget * 0.65:
            break
        match = " AND ".join(tokens(key))
        ids = [r[0] for r in db.db.execute(_POSTINGS.format("DESC"), (match, n, cap))]
        # A capped posting list gives a lower bound on frequency in this snapshot.
        weight = 3 if len(ids) <= 3 else 2 if len(ids) < cap else 1
        if len(ids) == cap:
            # Newer assistant retellings may have pushed the first user out.
            ids.extend(r[0] for r in db.db.execute(_POSTINGS.format("ASC"), (match, n, 4)))
        for rid in ids:
            pool.setdefault(rid, {})[key] = weight
    if not pool:
        return []
    # Bound the number of role checks, decompressions and bytes per original.
    ranked = sorted(pool, key=lambda i: (sum(pool[i].values()), i), reverse=True)
    sample = ranked[: 96 if quick else 256]
    sql = "SELECT id,kind FROM event WHERE id IN (" + ",".join("?" * len(sample)) + ")"
    roles = dict(db.db.execute(sql, sample))
    allowed = (role,) if role else ("user", "assistant")
    candidates = [i for i in sample if roles.get(i) in allowed]
    candidates.sort(key=lambda i: roles[i] != "user")
    results = []
    seen = set()
    for rid in candidates[: 20 if quick else 56]:
        if time.monotonic() - start > budget:
            break
        saturated = max(pool[rid].values()) == 1
        if quick and saturated:
            continue
        row = db.db.execute(
            """SELECT e.*, r.n AS raw_bytes FROM event e
                               LEFT JOIN raw r ON r.sha=e.sha WHERE e.id=? AND e.id<=?""",
            (rid, n),
        ).fetchone()
        if not row or not db._eligible(row, n, False, exclude):
            continue
        if row["sha"] in seen or (row["raw_bytes"] or 0) > (32768 if quick else 131072):
            continue
        view = db._view(row, full=True)
        if view["coverage"] in ("metadata", "summary", "gap"):
            continue
        original = view.pop("text")
        body = fold(original)
        spans = _spans(body, pool[rid], probes)
        if not spans:
            continue
        anchor = max(spans, key=lambda s: (s[2], len(s[1])))
        window = excerpt(original, anchor[1])
        if window is None:
            continue
        view["chars"], view["excerpt"] = window
        view["truncated"] = len(view["excerpt"]) < len(original)
        visible = fold(view["excerpt"])
        spans = [s for s in spans if (_has_word if s[3] else contains)(visible, fold(s[1]))]
        # A shared description alone cannot distinguish two model numbers.
        if not compatible(codes, visible):
            continue
        if saturated and sum(len(s[1]) for s in spans) < 0.7 * sum(c.isalnum() for c in query):
            continue
        if not _supported(spans, query, body, quick):
            continue
        seen.add(row["sha"])
        view.update(matched_terms=[s[1] for s in spans], match_basis="partial_lexical")
        results.append(((row["kind"] == "user", sum(s[2] for s in spans), rid), view))
    results.sort(key=lambda item: item[0], reverse=True)
    return [view for _, view in results[:limit]]
