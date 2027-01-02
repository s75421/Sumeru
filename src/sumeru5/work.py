"""Work-driven lookup. Neighbouring turns are context, never an inferred rule."""

from .journal import fold


def _scene(db, pair, cutoff, anchor=None):
    """Use live names only as hints. Historical associations start at the actual hit."""
    if not pair or not pair[1]:
        return {}
    edge = db.cutoff(None) if anchor is None else cutoff
    start = 1 if anchor is None else db.local_id(anchor["sid"])
    order = "DESC" if anchor is None else "ASC"
    rows = db.db.execute(
        f"""SELECT e.*,raw.n AS size FROM event e INDEXED BY stream
        LEFT JOIN raw ON raw.sha=e.sha WHERE session=? AND id>=? AND id<=?
        ORDER BY id {order} LIMIT 48""",
        (pair[0], start, edge),
    )
    tools = {}
    for r in rows:
        if r["kind"] == "gap" or pair[1] != r["turn"]:
            break
        if r["kind"] == "user" and (anchor is None or r["id"] != start):
            break
        if r["kind"] not in ("tool_call", "tool_result", "tool", "result"):
            continue
        if (
            not r["tool"]
            or not db._eligible(r, edge, False, None)
            or r["size"] is None
            or r["size"] > 131072
        ):
            break
        _, meta = db._check(r)
        tools[r["tool"]] = (r["id"], meta)
        break
    return tools


def _compatible(left, right):
    return all(
        not left[k] or not right[k] or left[k] == right[k]
        for k in ("object", "scope", "run", "topic")
    )


def relevant(db, pair, q):
    """A tool name is not a reason to route an unrelated question to the active job."""
    from .discovery import compatible, identifiers
    from .journal import contains

    key = fold(q)
    if not pair or not 2 <= len(key) <= 420:
        return False
    edge = db.cutoff(None)
    rows = db.db.execute(
        """SELECT e.*,raw.n AS size FROM event e INDEXED BY stream
         LEFT JOIN raw ON raw.sha=e.sha WHERE session=? AND id<=? ORDER BY id DESC LIMIT 48""",
        (pair[0], edge),
    )
    for r in rows:
        if r["turn"] != pair[1] or r["kind"] == "gap":
            break
        if r["kind"] != "user":
            continue
        if not db._eligible(r, edge, False, None) or r["size"] is None or r["size"] > 131072:
            break
        text, meta = db._check(r)
        if meta["coverage"] in ("metadata", "summary", "gap"):
            break
        body = fold(text)
        return contains(body, key) and compatible(identifiers(key), body)
    return False


def aligned(db, pool, pair, cutoff, *, refs=False):
    """Intersect literal candidates with the active work. Never search by tool alone."""
    if not pair or not pool:
        return []
    current = _scene(db, pair, cutoff)
    if not current:
        return []
    result = []
    for v in pool:
        other = (v["session"], v["turn"])
        if not other[1] or pair == other:
            continue
        previous = _scene(db, other, cutoff, anchor=v)
        for name, (_, meta) in current.items():
            if name not in previous or (v["tool"] and v["tool"] != name):
                continue
            rid, old = previous[name]
            if db.crossed(v, rid, cutoff, pair):
                continue
            if not (_compatible(meta, old) and _compatible(meta, v) and _compatible(v, old)):
                continue
            if not refs:
                result.append(v)
                break
            # Return only the next user in the same uninterrupted tool exchange.
            # Another tool invocation ends it even if a later user has the same topic.
            rows = db.db.execute(
                """SELECT * FROM event INDEXED BY stream
                WHERE session=? AND id>? AND id<=? ORDER BY id LIMIT 48""",
                (other[0], rid, cutoff),
            )
            for r in rows:
                if (
                    r["turn"] != other[1]
                    or r["kind"] in ("gap", "tool_call", "tool")
                    or r["tool"]
                    and r["tool"] != name
                ):
                    break
                if r["tool"] and (
                    not db._eligible(r, cutoff, False, pair)
                    or (old["call"] and old["call"] != db._check(r)[1]["call"])
                ):
                    break
                if r["kind"] != "user":
                    continue
                if not db._eligible(r, cutoff, False, pair) or db.crossed(v, r["id"], cutoff, pair):
                    break
                size = db.db.execute("SELECT n FROM raw WHERE sha=?", (r["sha"],)).fetchone()
                if not size or size[0] > 131072:
                    break
                user = db._view(r, cap=150)
                if (
                    user["coverage"] in ("metadata", "summary", "gap")
                    or not user["excerpt"]
                    or not all(_compatible(user, x) for x in (old, v, meta))
                ):
                    break
                if not any(h["response"] == user["sid"] for h in result):
                    result.append(
                        dict(
                            tool=name,
                            anchor=str(v["sid"]),
                            event=db.base + rid,
                            response=user["sid"],
                            source=user["source"],
                            basis="matching_record_and_same_tool_then_user",
                            meaning="unclassified",
                            eligible_for_automatic_action=False,
                            **{
                                k: user[k] for k in ("sid", "kind", "chars", "excerpt", "truncated")
                            },
                        )
                    )
                break
            if len(result) >= 2:
                return result
    return result


def live_reference(db, pair, cutoff, q):
    """If the current request names the query, show a repeated operation separately.

    No metadata-only call is used as a text source. The active call and active
    user must share any proposed identifier. Never quote the live turn.
    """
    from .discovery import compatible, identifiers

    if not 3 <= len(fold(q)) <= 128 or sum(ch.isalnum() for ch in q) < 3:
        return []
    scene = _scene(db, pair, cutoff)
    if not scene:
        return []
    name, (rid, meta) = next(iter(scene.items()))
    if meta["kind"] != "tool_call" or meta["coverage"] not in ("text", "full", "visible_text"):
        return []
    active = db.trace(db.base + rid)
    body = fold(active["text"])
    if not 8 <= len(body) <= 420 or not compatible(identifiers(q), body):
        return []
    previous = db.db.execute(
        """SELECT e.*,raw.n AS size FROM event e INDEXED BY stream
        JOIN raw ON raw.sha=e.sha WHERE session=? AND id<? ORDER BY id DESC LIMIT 48""",
        (pair[0], rid),
    )
    prompt = ""
    for r in previous:
        if r["turn"] != pair[1] or r["kind"] in ("tool_call", "gap"):
            break
        if r["kind"] == "user":
            if r["size"] <= 131072 and db._eligible(r, db.cutoff(None), False, None):
                text, tags = db._check(r)
                if tags["coverage"] in ("text", "full", "visible_text") and _compatible(tags, meta):
                    prompt = fold(text)
            break
    if not prompt or not relevant(db, pair, q):
        return []
    codes = {
        t
        for t in identifiers(body) & identifiers(prompt)
        if len(t) >= 5 and any(ch.isalpha() for ch in t)
    }
    # Do not assume uniqueness if even the bounded index scan could be incomplete.
    if len(codes) != 1:
        return []
    key = next(iter(codes))
    from .journal import tokens

    if db.db.execute(
        """SELECT rowid FROM grams WHERE grams MATCH ? AND rowid<=?
            ORDER BY rowid DESC LIMIT 1 OFFSET 127""",
        (" AND ".join(tokens(key)), cutoff),
    ).fetchone():
        return []
    prior = db.lookup(
        key,
        at=db.instance + "." + str(cutoff),
        role="tool_call",
        titles=False,
        exclude=pair,
        limit=2,
        max_scan=128,
    )
    if len(prior) != 1:
        return []
    v = prior[0]
    if (
        v["tool"] != name
        or v["truncated"]
        or v["coverage"] not in ("text", "full", "visible_text")
        or not compatible(identifiers(body), fold(v["excerpt"]))
    ):
        return []
    refs = aligned(db, [v], pair, cutoff, refs=True)
    if refs:
        refs[0].update(
            basis="live_operation_only_not_query_match",
            origin={k: v[k] for k in ("kind", "sid", "chars", "excerpt", "truncated")},
        )
    return refs


def interventions(db, tool, *, at=None, session=None, turn=None, limit=2):
    """Find a tool followed by a user response in the same episode, distinct by owner."""
    if not tool or not 1 <= limit <= 6:
        return []
    n = db.cutoff(at)
    hits = []
    seen = set()
    rows = db.db.execute(
        """SELECT * FROM event INDEXED BY usage WHERE tool=? AND id<=?
        AND kind IN ('tool','tool_call','result','tool_result') ORDER BY id DESC LIMIT 192""",
        (tool, n),
    )
    for r in rows:
        pair = (r["session"], r["turn"])
        if pair in seen or pair == (session, turn) or not r["turn"]:
            continue
        if not db._eligible(r, n, False, None):
            continue
        response = db.db.execute(
            """SELECT * FROM (SELECT * FROM event INDEXED BY stream
            WHERE session=? AND id>? AND id<=? ORDER BY id LIMIT 48)
            WHERE turn<>? OR kind IN ('user','gap','tool_call','tool') OR (tool<>'' AND tool<>?)
            ORDER BY id LIMIT 1""",
            (pair[0], r["id"], n, pair[1], tool),
        ).fetchone()
        if (
            not response
            or response["kind"] != "user"
            or response["turn"] != pair[1]
            or not db._eligible(response, n, False, None)
        ):
            continue
        prior = db._view(r)
        if db.crossed(prior, response["id"], n, None):
            continue
        seen.add(pair)
        message = db._view(response)
        hits.append(
            dict(
                tool=tool,
                event=prior["sid"],
                response=message["sid"],
                source=message["source"],
                basis="same_tool_then_user_feedback",
                meaning="unclassified",
                eligible_for_automatic_action=False,
            )
        )
        if len(hits) >= limit:
            break
    return hits


def current(db, session, *, at=None):
    """Only selected on demand during use of the same tool in a live turn."""
    pair = db.recent_turn(session)
    if not pair:
        return []
    rows = db.db.execute(
        """SELECT tool FROM event WHERE session=? AND turn=? AND kind='tool_call'
                          AND tool<>'' ORDER BY id DESC LIMIT 8""",
        pair,
    )
    result = []
    for tool in dict.fromkeys(row[0] for row in rows):
        result.extend(interventions(db, tool, at=at, session=pair[0], turn=pair[1], limit=1))
        if len(result) >= 2:
            break
    return result


def cite(db, sid, sha, start, end, quote, *, role, at):
    """Exact code point range and cited speaker, with original bytes rechecked."""
    x = db.trace(sid, at=at)
    ok = (
        type(start) is type(end) is int
        and 0 <= start < end <= len(x["text"])
        and x["sha256"] == sha
        and x["kind"] == role
        and x["text"][start:end] == quote
    )
    return dict(ok=ok, kind=x["kind"], scope="verbatim_only", sid=x["sid"])


def decision(db, sid, reason, *, session, key, kind="correction"):
    """Explicit correction; no automatic preference creation from a joke or a tool event."""
    if kind not in {"correction", "retire", "close"} or not reason.strip():
        raise ValueError("explicit correction or closure required")
    parent = db.trace(sid)
    event = dict(
        kind=kind,
        key=key,
        text=reason,
        coverage="annotation",
        source="event:" + str(sid),
        supersedes=sid,
        turn=parent["turn"],
        tool=parent["tool"],
        topic=parent["topic"],
    )
    return db.append(session, [event])[0]
