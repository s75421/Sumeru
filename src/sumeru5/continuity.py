"""Small, source-addressable user windows around existing conversation hits."""

from __future__ import annotations

import datetime as dt
import re
import zlib

from .journal import fold

_MAX_QUOTE = 180
_SCAN_LIMIT = 192
_MAX_BYTES = 128 * 1024
_BREAK = re.compile(r"[。！？!?\n]+|\.(?=\s)")


def _terms(text):
    """Weak continuity signals only. Never use normalized offsets for a quote."""
    s = fold(text)
    terms = {
        word
        for word in re.findall(r"[a-z0-9]{2,}", s)
        if len(word) >= 4 or (not word.isdigit() and not word.isalpha())
    }
    terms.update(
        a + b
        for a, b in zip(s, s[1:])
        if not a.isascii() and not b.isascii() and a.isalnum() and b.isalnum()
    )
    return terms


def _long_pause(left, right):
    if not left or not right:
        return False
    try:
        return abs(
            dt.datetime.fromisoformat(left) - dt.datetime.fromisoformat(right)
        ) > dt.timedelta(hours=3)
    except (ValueError, TypeError):
        return False


def _clip(edge, length, before, cap):
    """Select one contiguous interval adjacent to the hit, preferring sentence ends."""
    start = max(0, length - cap) if before else 0
    text = edge[-cap:] if before else edge[:cap]
    if length > cap:
        cuts = [m.end() for m in _BREAK.finditer(text)]
        if before and cuts and cuts[0] <= cap // 2:
            start += cuts[0]
            text = text[cuts[0] :]
        elif not before and cuts and cuts[-1] >= cap // 2:
            text = text[: cuts[-1]]
    return [start, start + len(text)], text


def _side(db, hit, rid, cutoff, exclude, before, blocked, terms):
    # Find the far bound on the covering index *before* filtering by kind.
    # Otherwise an empty window can scan an entire session's tool history.
    bound, order, args = (
        ("id<?", "DESC", (rid,)) if before else ("id>? AND id<=?", "ASC", (rid, cutoff))
    )
    limit = db.db.execute(
        f"""SELECT id FROM event INDEXED BY stream
        WHERE session=? AND {bound} ORDER BY id {order} LIMIT 1 OFFSET ?""",
        (hit["session"], *args, _SCAN_LIMIT - 1),
    ).fetchone()
    low, high = (
        (limit[0] if limit else 1, rid - 1) if before else (rid + 1, limit[0] if limit else cutoff)
    )
    rows = db.db.execute(
        f"""SELECT e.*, r.n AS raw_bytes FROM event e INDEXED BY stream
        LEFT JOIN raw r ON r.sha=e.sha
        WHERE e.session=? AND e.id BETWEEN ? AND ? AND e.kind IN ('user','gap')
        ORDER BY e.id {order} LIMIT 8""",
        (hit["session"], low, high),
    )
    anchor_topic = fold(hit["topic"])
    topic, obj, last_at = anchor_topic, hit["object"], hit["at"]
    scope, run = hit.get("scope"), hit.get("run")
    short_hit = hit["length"] <= 80
    last_terms, last_short = terms, short_hit
    skipped_third = False
    distance = 0
    for row in rows:
        if row["kind"] == "gap":
            break
        try:
            if not db._eligible(row, cutoff, False, exclude):
                continue
            if row["raw_bytes"] is None or row["raw_bytes"] > _MAX_BYTES:
                break
            text, meta = db._check(row)
            if db.crossed(hit, row["id"], cutoff, exclude):
                break
        except (ValueError, KeyError, TypeError, zlib.error):
            # Do not join across a damaged original.
            break
        if meta["coverage"] in ("metadata", "summary", "gap") or not text.strip():
            continue
        if (
            (scope and meta["scope"] and scope != meta["scope"])
            or (run and meta["run"] and run != meta["run"])
            or (topic and row["topic"] and row["topic"] != topic)
            or (obj and meta["object"] and meta["object"] != obj)
        ):
            break
        same = bool(hit["turn"] and hit["turn"] == row["turn"])
        if not same and (
            _long_pause(last_at, meta["at"])
            or (distance >= 2 and _long_pause(hit["at"], meta["at"]))
        ):
            break
        edge = text[-_MAX_QUOTE:] if before else text[:_MAX_QUOTE]
        features = _terms(edge)
        short = len(text) <= 80
        direct = bool(
            (hit["object"] and hit["object"] == meta["object"])
            or (anchor_topic and anchor_topic == row["topic"])
            or (short_hit and not features.isdisjoint(terms))
        )
        if skipped_third and not direct:
            break
        linked = bool(
            (topic and topic == row["topic"])
            or (obj and obj == meta["object"])
            or not features.isdisjoint(terms)
            or not features.isdisjoint(last_terms)
        )
        distance += 1
        last_at = meta["at"]
        topic = topic or row["topic"]
        obj = obj or meta["object"]
        scope, run = scope or meta["scope"], run or meta["run"]
        if not same and not linked:
            # Look past one short interjection, but never use it as evidence
            # for an unrelated fourth message.
            if distance == 3 and short and (short_hit or hit["object"] or anchor_topic):
                skipped_third = True
                continue
            if distance > 2 or (distance == 2 and not (short or last_short)):
                break
        last_short, last_terms = short, features
        if row["id"] not in blocked:
            relation = ("before" if before else "after") + ("_same_turn" if same else "")
            prefer_before = hit["kind"] == "assistant" or hit["length"] <= 16
            quality = (not same, not linked, not short, before != prefer_before)
            tier = 0 if distance == 1 else 1 if direct else 2
            yield ((tier, distance), quality, row["id"], row["sha"], relation, edge, len(text))
        if distance >= 4:
            break


def expand(db, anchors, *, at, exclude=None, role=None, budget=720, maximum=8, omit_sids=()):
    """Return user excerpts in evidence priority order. Relations are journal order only."""
    if role not in (None, "user") or budget <= 0 or maximum <= 0:
        return []
    cutoff = db.cutoff(at)
    hits = {}
    for view in anchors:
        if view.get("kind") not in ("user", "assistant"):
            continue
        try:
            rid = db.local_id(view["sid"])
        except (LookupError, TypeError, ValueError):
            continue
        hits.setdefault(rid, view)
    blocked = set(hits)
    for sid in omit_sids:
        try:
            blocked.add(db.local_id(sid))
        except (LookupError, TypeError, ValueError):
            continue
    pending, seen = [], set()
    for priority, (rid, hit) in enumerate(hits.items()):
        row = db.db.execute("SELECT * FROM event WHERE id=? AND id<=?", (rid, cutoff)).fetchone()
        if not row or not db._eligible(row, cutoff, False, exclude):
            continue
        if (
            not hit.get("verified")
            or hit.get("sha256") != row["sha"]
            or any(hit.get(k) != row[k] for k in ("session", "kind", "turn"))
        ):
            continue
        if hit["kind"] == "user":
            seen.add((hit["session"], row["sha"]))
        terms = _terms(hit["excerpt"][:420])
        for before in (True, False):
            for proximity, quality, ident, sha, relation, edge, length in _side(
                db, hit, rid, cutoff, exclude, before, blocked, terms
            ):
                rank = (proximity, priority, quality)
                pending.append((rank, (hit["session"], sha), rid, ident, relation, edge, length))

    chosen = []
    for item in sorted(pending, key=lambda item: item[0]):
        if item[1] not in seen:
            seen.add(item[1])
            chosen.append(item)
            if len(chosen) >= maximum:
                break

    # Reserve room for complete short messages before cropping long ones.
    share = max(24, budget // max(1, len(chosen)))
    reserve = sum(min(share, item[-1]) for item in chosen)
    result = []
    for _, _, rid, ident, relation, edge, length in chosen:
        if budget <= 0:
            break
        reserve -= min(share, length)
        cap = min(_MAX_QUOTE, budget, max(share, budget - reserve))
        chars, quote = _clip(edge, length, relation.startswith("before"), cap)
        if quote.strip():
            result.append(
                dict(
                    sid=str(db.base + ident),
                    anchor=str(db.base + rid),
                    kind="user",
                    relation=relation,
                    excerpt=quote,
                    chars=chars,
                    truncated=len(quote) < length,
                    verified=True,
                )
            )
            budget -= len(quote)
    return result
