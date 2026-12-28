"""Work-driven lookup. Neighbouring turns are context, never an inferred rule."""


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
            """SELECT * FROM event WHERE session=? AND turn=? AND kind='user'
            AND id>? AND id<=? ORDER BY id LIMIT 1""",
            (*pair, r["id"], n),
        ).fetchone()
        if not response or not db._eligible(response, n, False, None):
            continue
        seen.add(pair)
        prior = db._view(r)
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
        type(start) is int
        and type(end) is int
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
