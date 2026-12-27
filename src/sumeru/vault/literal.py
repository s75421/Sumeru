"""Fast select by substring, followed by verification against the original bytes."""

from .chinese import norm
from .clock import point
from .positions import locate_excerpt


def locate(text, needle):
    if not needle:
        return None
    direct = text.find(needle)
    if direct >= 0:
        return direct, direct + len(needle)
    key = norm(needle)
    pos = norm(text).find(key)
    if pos < 0:
        return None

    def boundary(n):
        lo, hi = 0, len(text)
        while lo < hi:
            mid = (lo + hi) // 2
            if len(norm(text[:mid])) < n:
                lo = mid + 1
            else:
                hi = mid
        return lo

    a = boundary(pos)
    b = boundary(pos + len(key))
    # Decomposed combining marks and case-fold expansions can straddle a boundary.
    for i in range(max(0, a - 2), min(a + 2, len(text))):
        for j in range(max(i + 1, b - 1), min(b + 8, len(text)) + 1):
            if norm(text[i:j]) == key:
                return i, j
    return None


def excerpt(text, needle, cap=420):
    match = locate(text, needle)
    if not match:
        return 0, text[:cap], False
    lo, hi = match
    if hi - lo > cap:
        return lo, text[lo : lo + cap], False
    start = max(0, lo - 100, hi - cap)
    quote = text[start : start + cap]
    return start, quote, norm(needle) in norm(quote)


def candidates(m, q, project, subject, tag, known, history, rev):
    key = norm(q)
    conditions = ["s.seen<=?", "instr(f.body,?)>0"]
    args = [known, key]
    if len(key) >= 3 and "\x00" not in key:
        # Trigram matches narrow the set. instr() enforces order and adjacency.
        grams = list(dict.fromkeys(key[i : i + 3] for i in range(min(24, len(key) - 2))))
        conditions.insert(0, "literal4 match ?")
        args.insert(0, " AND ".join('"' + g.replace('"', '""') + '"' for g in grams))
    for name, value in (("project", project), ("subject", subject)):
        if value:
            conditions.append("s." + name + "=?")
            args.append(value)
    if not history:
        conditions.append(
            "(select active from visibility where sid=s.id and tx<=? order by tx desc limit 1)=1"
        )
        args.append(known)
    if tag:
        conditions.append("""exists(select 1 from labels l where l.sid=s.id and l.rev=(select max(rev) from assignment where sid=s.id and rev<=?)
             and (tag=? or substr(tag,1,length(?)+1)=?||'/'))""")
        args.extend([rev, tag, tag, tag])
    sql = (
        """select p.id,p.sid from literal4 as f cross join piece as p on p.id=f.rowid
    cross join source as s on s.id=p.sid where """
        + " and ".join(conditions)
        + " order by f.rowid desc"
    )
    return m.db.execute(sql, args)


def original_ids(m, q, project, subject, cutoff):
    sql = """select id from source where project=? and subject=? and seen<=? and
           (select active from visibility where sid=source.id and tx<=? order by tx desc limit 1)=1"""
    key = norm(q)
    return {
        sid
        for (sid,) in m.db.execute(sql, (project, subject, cutoff, cutoff))
        if key in norm(m.decode(m.source(sid))[1])
    }


def exact(m, q, project="", subject="", tag="", known=None, history=False, rev=None, top=8):
    t = point(known, 2**63 - 1, True)
    last = m.one("select coalesce(max(id),0) from revision where tx<=?", t)
    last = min(last, rev) if rev is not None else last
    hits = []
    used = set()
    # A long phrase may straddle overlapping chunks. Use a prefix only to shortlist.
    for pid, sid in candidates(m, q[:96], project, subject, tag, t, history, last):
        if sid in used:
            continue
        row = m.trace(sid, piece=pid, rev=last, known=t)
        offset, quote, found = excerpt(row["quote"], q)
        pos = row["L5"]
        start = pos["chars"][0]
        crossed = False
        if not found and len(q) > 96:
            _, text = m.decode(m.source(sid))
            offset, quote, found = excerpt(text[start : pos["chars"][1] + len(q) + 32], q)
            crossed = True
        if not found:
            continue
        lo = start + offset
        hi = lo + len(quote)
        if pos["mapping"] == "direct" and not crossed:
            a = pos["raw_bytes"][0] + len(row["quote"][:offset].encode())
            byte_range = [a, a + len(quote.encode())]
        else:
            byte_range = locate_excerpt(m, sid, lo, hi)
        used.add(sid)
        hits.append(
            dict(
                id=sid,
                piece=pid,
                uid=row["uid"],
                project=row["project"],
                subject=row["subject"],
                kind=row["kind"],
                uri=row["uri"],
                actor=row["actor"],
                sha256=pos["sha256"],
                recorded=row["recorded"],
                exact=True,
                verified=byte_range is not None,
                channels={"字面": len(hits) + 1},
                scores={},
                rank=1 / (len(hits) + 1),
                tags=row["L0"][:40],
                tag_count=len(row["L0"]),
                facts=[
                    x[0]
                    for x in m.db.execute(
                        "select id from fact where sid=? and lo<? and hi>?", (sid, hi, lo)
                    )
                ],
                chars=[lo, hi],
                cross_piece=crossed,
                raw_bytes=byte_range,
                mapping=pos["mapping"],
                excerpt=quote,
            )
        )
        if len(hits) >= top:
            break
    groups = m.groups(used, t)
    for h in hits:
        h["family_group"] = groups[h["id"]]
    return dict(
        hits=hits,
        revision=last,
        mode="literal",
        warnings=[],
        coverage={},
        suggestions=[],
        eligible=None,
        note="依收錄次序列出相符原文。是否仍適用請查時間軸。",
    )


def groups(m, seeds, until):
    # Only traverse lineages reachable from returned sources.
    found = {}
    for sid in seeds:
        if sid in found:
            continue
        frontier = {sid}
        visited = set()
        seen_keys = set()
        while frontier:
            curr = frontier.pop()
            if curr in visited:
                continue
            visited.add(curr)
            r = m.row(
                "select project,sha,family,parent from source where id=? and seen<=?", curr, until
            )
            if not r:
                continue
            if r[3]:
                frontier.add(r[3])
            for k in ("sha", "family", "parent"):
                val = curr if k == "parent" else r[k]
                key = (k, r[0], val)
                if key in seen_keys:
                    continue
                seen_keys.add(key)
                frontier.update(
                    x[0]
                    for x in m.db.execute(
                        "select id from source where " + k + "=? and project=? and seen<=?",
                        (val, r[0], until),
                    )
                    if x[0] not in visited
                )
        anchor = min(visited)
        found.update({v: anchor for v in visited})
    return {sid: found[sid] for sid in seeds}
