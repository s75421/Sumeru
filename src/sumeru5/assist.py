"""Read-only candidate selection. This module never writes a preference or a fact."""

from __future__ import annotations

import re
from collections import Counter

from .journal import BASE, contains, fold

_CHAT = ("user", "assistant")
_FIELDS = ("object", "run", "scope", "topic")
_WORD = re.compile(r"[a-z0-9][a-z0-9_.-]{2,}")


def _features(s):
    s = fold(s[:500])
    return set(_WORD.findall(s)) | {
        a + b
        for a, b in zip(s, s[1:])
        if a.isalnum() and b.isalnum() and not (a.isascii() or b.isascii())
    }


def _local(db, thread, cutoff, exclude, query):
    """Use only this project's active session. No other window's recent work."""
    if not thread:
        return set(), {}
    recent = db.db.execute(
        """SELECT * FROM event INDEXED BY stream
        WHERE session=? AND id<=? ORDER BY id DESC LIMIT 48""",
        (thread, cutoff),
    )
    tags, words, messages = {}, set(), 0
    for row in recent:
        if row["kind"] == "gap":
            break
        if not db._eligible(row, cutoff, False, exclude):
            continue
        if row["kind"] != "user" and not row["topic"] and not row["tool"]:
            continue
        size = db.db.execute("SELECT n FROM raw WHERE sha=?", (row["sha"],)).fetchone()
        if not size or size[0] > 131072:
            break
        text, meta = db._check(row)
        for field in _FIELDS:
            if meta[field] and field not in tags:
                tags[field] = meta[field]
        if row["kind"] == "user":
            words.update(_features(text))
            messages += 1
            if messages >= 3:
                break
    return words - _features(query), tags


def _short(q):
    # Weak by structure, not a dictionary of phrases or a language classifier.
    chars = [c for c in q if c.isalnum()]
    return len(chars) <= 2 or (
        any(c.isdecimal() for c in chars) and sum(c.isalpha() for c in chars) <= 1
    )


def _active_terms(db, pair, key):
    """Same tool, different jobs. Use the live turn only to order older matches."""
    cutoff = db.cutoff(None)
    words = set()
    for row in db.db.execute(
        """SELECT e.*, raw.n as size FROM event e INDEXED BY stream
            LEFT JOIN raw ON raw.sha=e.sha WHERE session=? AND id<=?
            ORDER BY id DESC LIMIT 48""",
        (pair[0], cutoff),
    ):
        if row["turn"] != pair[1] or row["kind"] == "gap":
            break
        if row["kind"] not in ("user", "tool_call") or not db._eligible(row, cutoff, False, None):
            continue
        if row["size"] is None or row["size"] > 131072:
            break
        text, meta = db._check(row)
        if meta["coverage"] not in ("summary", "metadata", "gap"):
            words.update(_features(text))
        if row["kind"] == "user":
            break
    return words - _features(key)


def _diverse(pool, weights, limit):
    """Keep separate accounts of a term; a paraphrase isn't a new witness."""
    if not pool or limit < 1:
        return []
    used, copies, sessions, chosen = Counter(), Counter(), Counter(), []
    rest = list(zip(pool, weights))
    oldest = {}
    for v in pool:
        oldest[v["session"]] = min(oldest.get(v["session"], int(v["sid"])), int(v["sid"]))
    while rest and len(chosen) < limit:

        def value(pair):
            v, weight = pair
            origin = (
                len(oldest) > 1
                and sessions[v["session"]] > 0
                and int(v["sid"]) == oldest[v["session"]]
            )
            return (
                weight
                + 0.45 * origin
                - 1.8 * used[(v["session"], v["turn"])] * bool(v["turn"])
                - 3.0 * copies[v["sha256"]]
                - 1.15 * sessions[v["session"]]
            )

        best = max(range(len(rest)), key=lambda i: value(rest[i]))
        v, w = rest.pop(best)
        used[(v["session"], v["turn"])] += 1
        sessions[v["session"]] += 1
        copies[v["sha256"]] += 1
        chosen.append(v)
    return chosen


def ordered(db, pool, query, *, thread, at, exclude, quick, limit, partial=False):
    if not pool:
        return []
    key = fold(query)
    # Keep exact title matches even when the title is absent from the body.
    if not partial and any(c.isdecimal() for c in key):
        from .discovery import compatible, identifiers

        codes = identifiers(key)
        pool = [v for v in pool if compatible(codes, fold(v["topic"] + " " + v["excerpt"]))]
    if not partial and key.isascii() and len(key) <= 2 and key.isalnum():
        pool = [v for v in pool if contains(fold(v["topic"] + " " + v["excerpt"]), key)]
    # Do not replace a titled handoff, amendment or structured source with prose.
    if any(
        v["kind"] not in _CHAT + ("tool_call", "tool_result", "tool", "result")
        or (v["topic"] and fold(v["topic"]) in key)
        for v in pool
    ):
        return pool[:limit]
    cutoff = db.cutoff(at)
    words, tags = _local(db, thread, cutoff, exclude, key)
    live_words = set()
    if exclude and not partial and not quick and limit <= 3:
        from .work import aligned, relevant

        aligned_pool = aligned(db, pool, exclude, cutoff) if relevant(db, exclude, key) else []
        if aligned_pool:
            pool = aligned_pool
            if len(pool) > 1:
                live_words = _active_terms(db, exclude, key)
                cues = [live_words & _features(v["excerpt"]) for v in pool]
                common = set.intersection(*cues)
                unique = [len(c - common) for c in cues]
                best = max(unique)
                if best and unique.count(best) == 1:
                    # One active job has a distinct cue. Preserve alternate pointers
                    # without importing their instructions into the work in progress.
                    winner = pool[unique.index(best)]
                    other = [str(v["sid"]) for v in pool if v is not winner]
                    pool = [
                        dict(
                            winner,
                            other_matching_records=other,
                            ranking_basis="active_word_overlap_only",
                        )
                    ]
    ids, weak = set(), _short(key)
    choices, scores = [], []
    for order, v in enumerate(pool):
        if v["sid"] in ids:
            continue
        ids.add(v["sid"])
        body = fold(v["excerpt"])
        # A whole token can be stronger evidence than an interior substring.
        boundary = not partial and bool(key) and contains(body, key)
        same = bool(thread and thread == v["session"])
        overlap = len(words.intersection(_features(body)))
        live_overlap = len(live_words.intersection(_features(body))) if live_words else 0
        agrees = sum(v[k] == val for k, val in tags.items())
        clashes = sum(bool(v[k]) and v[k] != val for k, val in tags.items())
        support = (agrees > 0 or overlap > 0) and not clashes
        if quick:
            if clashes or (
                weak
                and not support
                and not (
                    same
                    and boundary
                    and cutoff - db.local_id(v["sid"]) <= 8
                    and not key.isnumeric()
                )
            ):
                continue
            if not partial and not boundary:
                continue
        # Preserve the discovery engine's ordering when only some words match.
        score = (2.1 if v["kind"] == "user" else 0) + 0.6 * same
        if not partial and v["kind"] == "user":
            score += min(0.85, 36 / max(1, v["length"]))
        score += 3.0 * agrees - 5.0 * clashes + 0.85 * min(overlap, 4)
        score += 2.25 * min(live_overlap, 5)
        score += (2.8 * boundary + 0.5 * (key == body)) if not partial else -0.55 * order
        score += 1 / (1 + order)
        choices.append(v)
        scores.append(score)
    return _diverse(choices, scores, limit)


def unique_reports(pool):
    """Collapse byte-identical machine repetitions under the same bindings.
    Never merge different speakers, projects, tool versions or dependencies.
    Trace/history keep every receipt. No inference about reliability by frequency.
    """
    seen = set()
    for item in pool:
        if item.get("kind") in {"assistant", "result", "tool_result", "observation"} and item.get(
            "sha256"
        ):
            key = tuple(
                item.get(k)
                for k in (
                    "sha256",
                    "session",
                    "turn",
                    "kind",
                    "source",
                    "tool",
                    "object",
                    "scope",
                    "version",
                    "run",
                    "topic",
                    "status",
                    "phase",
                    "coverage",
                    "life",
                    "expires_at",
                    "supersedes",
                )
            )
            key += (tuple(item.get("depends_on", ())),)
            if key in seen:
                continue
            seen.add(key)
        yield item


def retrieve(db, query, *, thread, at, exclude, quick, role, limit):
    """Keep direct hits and weaker lexical leads in different result lanes."""
    if not 1 <= limit <= 100:
        raise ValueError("limit")
    if not 2 <= len(fold(query)) <= 4096:
        return [], [], []
    size = max(limit, 5 if quick else 10)
    pool = db.lookup(
        query, at=at, exclude=exclude, role=role, limit=size, max_scan=160 if quick else None
    )
    if not role:
        merged = list(unique_reports(pool))
        if len(merged) < limit and len(pool) == size and len(merged) < len(pool):
            # Only spend a second, bounded read if duplicates crowded out a different result.
            merged = list(
                unique_reports(
                    db.lookup(
                        query,
                        at=at,
                        exclude=exclude,
                        limit=min(100, size * 3),
                        max_scan=160 if quick else 384,
                    )
                )
            )
        pool = merged
    if quick:
        pool = [
            v
            for v in pool
            if v["kind"] == "note" or v["coverage"] not in ("summary", "metadata", "gap")
        ]
    if pool and all(r["kind"] in _CHAT for r in pool) and not role and len(pool) >= size:
        if not any(r["kind"] == "user" for r in pool):
            # Avoid letting a stream of assistant reports bury the original.
            pool += [
                v
                for v in db.lookup(
                    query,
                    at=at,
                    exclude=exclude,
                    role="user",
                    titles=False,
                    limit=2 if quick else 8,
                    max_scan=256,
                )
                if v["coverage"] not in ("summary", "metadata", "gap")
            ]
    params = dict(thread=thread, at=at, exclude=exclude, quick=quick, limit=limit)
    if pool:
        chosen = ordered(db, pool, query, **params)
        shadow = (
            []
            if quick or role or limit < 3 or any(c.isdecimal() for c in query)
            else [
                v
                for v in pool[:3]
                if v["kind"] == "assistant"
                and v["coverage"] not in ("summary", "metadata", "gap")
                and v not in chosen
                and contains(fold(v["excerpt"]), fold(query))
                and any(
                    h["session"] == v["session"]
                    and all(h[k] == v[k] for k in _FIELDS)
                    and not db.crossed(h, db.local_id(v["sid"]), db.cutoff(at), exclude)
                    for h in chosen
                )
            ]
        )
        return chosen, [], shadow
    if role not in (None, "user", "assistant") or _short(fold(query)):
        return [], [], []
    from .discovery import discover

    more = discover(
        db, query, at=at, exclude=exclude, role=role, limit=min(6, max(limit, 3)), quick=quick
    )
    ranked = ordered(db, more, query, partial=True, **params)
    return (ranked, [], []) if quick else ([], ranked, [])


def _clip(db, hit, query, cap):
    if len(hit["excerpt"]) <= cap:
        return hit
    row = db.db.execute("SELECT * FROM event WHERE id=?", (db.local_id(hit["sid"]),)).fetchone()
    if row is None:
        raise LookupError("evidence no longer exists")
    shorter = db._view(row, fold(query), cap=cap)
    if not shorter:
        return hit
    return dict(hit, **{k: shorter[k] for k in ("excerpt", "chars", "truncated")})


def _lead(hit):
    return dict(
        sid=str(hit["sid"]),
        kind=hit["kind"],
        chars=hit["chars"],
        excerpt=hit["excerpt"],
        matched=hit["matched_terms"],
        basis="partial_lexical_match_only",
        truncated=hit["truncated"],
    )


def prepare(db, hits, partial, shadow, query, *, at, exclude, role, limit):
    """Attach bounded user quotes with provenance. No interpretation of intent."""
    from .continuity import expand

    conversations = [
        v
        for v in hits
        if v["kind"] in _CHAT
        and int(v["sid"]) >= BASE
        and v["coverage"] not in ("summary", "metadata", "gap")
    ]
    if not conversations and not partial:
        return [], []
    weak = _short(fold(query))
    if not role and limit <= 3:
        # Shorten assistant narration, but never cut a matching phrase in half.
        for i, v in enumerate(hits):
            if v["kind"] == "assistant" and v in conversations:
                hits[i] = _clip(db, v, query, 125)
        conversations = [
            v
            for v in hits
            if v["kind"] in _CHAT
            and int(v["sid"]) >= BASE
            and v["coverage"] not in ("summary", "metadata", "gap")
        ]
    anchors = (conversations or partial)[:3]
    leads = [_lead(v) for v in partial]
    if not anchors or role not in (None, "user"):
        return leads, []
    length = sum(len(v["excerpt"]) for v in anchors)
    # Spend more on unresolved fragments, less when complete messages are present.
    budget = min(480, max(100, 840 - length))
    count = 6 if length < 320 else 4
    if weak:
        budget, count = min(240, budget), 3
    if partial:
        budget, count = min(budget, 300), min(count, 4)
    seen = {str(v["sid"]) for v in hits}
    for v in hits:
        for f in v.get("followups", ()):
            if not f.get("truncated"):
                seen.add(str(f["sid"]))
    # A newer user answer may lack the query terms used in the agent's question.
    # Retain that answer without passing all the displaced agent reports.
    extra = []
    for old in shadow:
        for f in db.followups(old["sid"], at=at, exclude=exclude):
            sid = str(f["sid"])
            if f["kind"] != "user" or sid in seen or len(f["excerpt"]) > min(115, budget):
                continue
            row = db.trace(sid, at=at)
            if any(row[k] != old[k] for k in _FIELDS):
                continue
            seen.add(sid)
            size = len(f["excerpt"])
            extra.append(
                dict(
                    sid=sid,
                    kind="user",
                    anchor=str(old["sid"]),
                    verified=True,
                    relation="after_other_matching_report",
                    excerpt=f["excerpt"],
                    chars=[0, size],
                    truncated=row["length"] > size,
                )
            )
            budget -= size
            break
        if len(extra) >= 2:
            break
    evidence = expand(
        db,
        anchors,
        at=at,
        exclude=exclude,
        role=role,
        budget=budget,
        maximum=count - len(extra),
        omit_sids=seen,
    )
    if weak and len({h["session"] for h in anchors}) > 1:
        evidence = [r for r in evidence if r["relation"].endswith("_same_turn")]
    # A reply may refer to a guess. Keep the prior speaker and never label the guess true.
    if not role and not partial and len(anchors) == 1 and anchors[0]["kind"] == "user" and evidence:
        hit = anchors[0]
        ptr = db.adjacent(hit["sid"], at=at, exclude=exclude).get("previous")
        if (
            ptr
            and ptr["kind"] == "user"
            and ptr["same_turn"]
            and any(f["sid"] == str(ptr["sid"]) and not f["truncated"] for f in evidence)
        ):
            ptr = db.adjacent(ptr["sid"], at=at, exclude=exclude).get("previous")
        if ptr and ptr["kind"] == "assistant" and str(ptr["sid"]) not in seen:
            size = db.db.execute(
                "SELECT raw.n FROM event e JOIN raw ON e.sha=raw.sha WHERE e.id=?",
                (db.local_id(ptr["sid"]),),
            ).fetchone()
            if not size or size[0] > 1024:
                return leads, extra + evidence
            v = db.trace(ptr["sid"], at=at)
            if (
                not db.crossed(hit, db.local_id(ptr["sid"]), db.cutoff(at), exclude)
                and v["length"] <= min(100, budget - sum(len(f["excerpt"]) for f in evidence))
                and v["coverage"] not in ("metadata", "summary", "gap")
                and any(
                    f["relation"].startswith("before")
                    and db.trace(f["sid"], at=at)["turn"] == v["turn"]
                    for f in evidence
                )
                and not any(v[k] and hit[k] and v[k] != hit[k] for k in _FIELDS)
            ):
                evidence.append(
                    dict(
                        sid=str(v["sid"]),
                        anchor=str(hit["sid"]),
                        kind="assistant",
                        relation="prior_assistant_statement_not_verified",
                        excerpt=v["text"],
                        chars=[0, v["length"]],
                        truncated=False,
                    )
                )
    return leads, extra + evidence
