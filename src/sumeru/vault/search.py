"""Local search. Raw bytes and exact offsets are checked again on each returned citation."""

from __future__ import annotations

import re
from collections import defaultdict

from .chinese import clean_question, norm, tokens
from .clock import point
from .integrity import require, sha
from .models import configured, has_models


def available():
    from .encoder import E5, Encoder, np

    return Encoder, E5, np


class Search:
    def __init__(self, store):
        self.store = store
        self.engines = {}

    def load(self, cls):
        if cls.version not in self.engines:
            self.engines[cls.version] = cls()
        return self.engines[cls.version]

    def index(self, sid=None, history=False, limit=None):
        m = self.store
        errors = []
        made = 0
        if not has_models():
            return dict(indexed=0, warnings=[], mode="lexical")
        try:
            Encoder, E5, np = available()
        except Exception as exc:
            return dict(indexed=0, warnings=[str(exc)])
        for cls in (E5, Encoder):
            if not configured(cls.folder):
                continue
            q = """select p.id,p.sid,p.lo,p.hi,p.digest from piece p left join vector v on v.piece=p.id and v.model=?
                 where v.piece is null"""
            args = [cls.version]
            if sid is not None:
                q += " and p.sid=?"
                args.append(sid)
            if not history:
                q += " and (select active from visibility where sid=p.sid order by tx desc limit 1)=1"
            q += " order by p.sid,p.id"
            last = None
            pending = []

            def flush():
                if pending:
                    with m.atomic():
                        m.db.executemany("insert or ignore into vector values(?,?,?,?)", pending)
                    pending.clear()

            try:
                for pid, s, lo, hi, digest in m.db.execute(q, args).fetchall():
                    if last != s:
                        txt = m.decode(m.source(s))[1]
                        last = s
                    body = txt[lo:hi]
                    require(sha(body.encode()) == digest, "片段損壞")
                    if not body or (cls is Encoder and not re.search("[\u3400-\u9fff]", body)):
                        continue
                    if limit is not None and made >= limit:
                        break
                    blob = self.load(cls).vectors(body).astype("<f4").tobytes()
                    pending.append(
                        (
                            pid,
                            cls.version,
                            blob,
                            sha(str(pid).encode() + cls.version.encode() + blob),
                        )
                    )
                    made += 1
                    if len(pending) >= 32:
                        flush()
            except Exception as exc:
                errors.append(cls.folder + " " + str(exc))
            finally:
                flush()
        return dict(indexed=made, warnings=errors)

    def find(
        self,
        query="",
        *,
        project="",
        subject="",
        tag="",
        known=None,
        valid=None,
        history=False,
        rev=None,
        top=8,
        semantic=True,
        explore=False,
    ):
        from .literal import exact

        require(type(top) is int and top > 0, "需要正整數")
        q = query.strip()
        with self.store.atomic(False):
            if q and valid is None and len(q) <= 420:
                result = exact(self.store, q, project, subject, tag, known, history, rev, top)
                if result["hits"]:
                    for hit in result["hits"]:
                        hit["anchor"] = hit["verified"]
                    result["suggestions"] = [h for h in result["hits"] if not h["verified"]]
                    if result["suggestions"]:
                        result["warnings"].append("部分命中僅有檔名或轉換文字，無法核對原始內文。")
                    if not explore:
                        result["hits"] = [h for h in result["hits"] if h["verified"]]
                    return result
            result = self._rank(
                q,
                project=project,
                subject=subject,
                tag=tag,
                known=known,
                valid=valid,
                history=history,
                rev=rev,
                top=top,
                semantic=semantic,
            )
            result["suggestions"] = []
            if q:
                # Unanchored vector neighbors are available for exploration, not answers.
                for hit in result["hits"]:
                    shared = set(tokens(clean_question(q))).intersection(tokens(hit["excerpt"]))
                    anchored = len(shared) >= 2 or any(len(t) >= 3 for t in shared)
                    hit["anchor"] = bool(
                        hit["verified"]
                        and (hit["exact"] or ("全文" in hit["channels"] and anchored))
                    )
                result["suggestions"] = [h for h in result["hits"] if not h["anchor"]]
                if not explore:
                    result["hits"] = [h for h in result["hits"] if h["anchor"]]
            return result

    def _rank(self, query, *, project, subject, tag, known, valid, history, rev, top, semantic):
        m = self.store
        warnings = []
        query = query.strip()
        require(type(top) is int and top > 0, "需要正整數")
        with m.atomic(False):
            maxk = point(known, 2**63 - 1, True)
            v = point(valid, None, True)
            maxrev = m.one("select coalesce(max(id),0) from revision where tx<=?", maxk)
            if rev is not None:
                maxrev = min(maxrev, rev)
            where = ["s.seen<=?"]
            args = [maxk]
            if project:
                where.append("s.project=?")
                args.append(project)
            if subject:
                where.append("s.subject=?")
                args.append(subject)
            if not history:
                where.append(
                    "(select active from visibility where sid=s.id and tx<=? order by tx desc limit 1)=1"
                )
                args.append(maxk)
            if tag:
                where.append("""exists(select 1 from labels l where l.sid=s.id and l.rev=(select max(rev) from assignment where sid=s.id and rev<=?)
                    and (l.tag=? or substr(l.tag,1,length(?)+1)=?||'/'))""")
                args.extend([maxrev, tag, tag, tag])
            if v is not None:
                where.append(
                    "exists(select 1 from fact f where f.sid=s.id and f.v0<=? and (f.v1 is null or f.v1>?))"
                )
                args.extend([v, v])
            sids = {
                r[0]: dict(r)
                for r in m.db.execute(
                    "select id,project,subject,kind,uri,seen,actor from source s where "
                    + " and ".join(where)
                    + " order by seen desc",
                    args,
                )
            }
            if not sids:
                return dict(hits=[], warnings=[], eligible=0)
            m.db.execute("create temp table if not exists selected(sid integer primary key)")
            m.db.execute("delete from selected")
            m.db.executemany("insert into selected values(?)", [(i,) for i in sids])
            ranks = defaultdict(dict)
            scores = defaultdict(dict)

            def add(chan, hits):
                for rank, (pid, x) in enumerate(hits, 1):
                    ranks[pid][chan] = rank
                    scores[pid][chan] = round(float(x), 5)

            if not query:
                for rank, sid in enumerate(sids, 1):
                    ranks[m.one("select min(id) from piece where sid=?", sid)]["時間"] = rank
            terms = tokens(clean_question(query))[:96]
            limit = max(80, top * 8)
            if terms:
                expression = " OR ".join('"' + x + '"' for x in terms)
                # Scope before ranking, so a rare project isn't displaced by unrelated global hits.
                add(
                    "全文",
                    m.db.execute(
                        """select lex.rowid,bm25(lex) as r from lex join piece p on p.id=lex.rowid
                    join selected s on s.sid=p.sid where lex match ? order by r,lex.rowid limit ?""",
                        (expression, limit),
                    ).fetchall(),
                )
                facets = defaultdict(int)
                folded_query = norm(query)
                for r in m.db.execute(
                    """select l.sid,l.tag from labels l join selected s on s.sid=l.sid
                     where l.rev=(select max(rev) from assignment where sid=l.sid and rev<=?)""",
                    (maxrev,),
                ):
                    val = norm(r[1].split("/", 1)[-1])
                    if len(val) > 1 and val in folded_query:
                        facets[r[0]] += 1
                add(
                    "分類",
                    [
                        (m.one("select min(id) from piece where sid=?", sid), x)
                        for sid, x in sorted(facets.items(), key=lambda v: -v[1])[:limit]
                    ],
                )
            coverage = {}
            if query and semantic and has_models():
                try:
                    Encoder, E5, np = available()
                    for cls, dim in ((Encoder, 512), (E5, 384)):
                        if not configured(cls.folder):
                            continue
                        try:
                            q = self.load(cls).query(query)
                            pairs = []
                            blobs = []
                            ids = []

                            def batch():
                                if not blobs:
                                    return
                                a = np.frombuffer(b"".join(blobs), dtype="<f4").reshape(-1, dim)
                                values = a @ q
                                starts = np.cumsum([0] + [len(b) // (4 * dim) for b in blobs[:-1]])
                                pairs.extend(zip(ids, np.maximum.reduceat(values, starts)))
                                blobs.clear()
                                ids.clear()

                            for pid, b, h in m.db.execute(
                                """select v.piece,v.data,v.digest from vector v join piece p on p.id=v.piece
                                    join selected s on s.sid=p.sid where v.model=?""",
                                (cls.version,),
                            ):
                                if (
                                    not b
                                    or len(b) % (dim * 4)
                                    or h != sha(str(pid).encode() + cls.version.encode() + b)
                                ):
                                    warnings.append("向量校驗失敗 " + str(pid))
                                    continue
                                blobs.append(b)
                                ids.append(pid)
                                if len(ids) >= 512:
                                    batch()
                            batch()
                            coverage[cls.folder] = len(pairs)
                            add(cls.folder, sorted(pairs, key=lambda z: -z[1])[:limit])
                        except Exception as exc:
                            warnings.append(cls.folder + " " + str(exc))
                except Exception as exc:
                    warnings.append(str(exc))
            seed = sorted(ranks, key=lambda p: -sum(1 / (20 + x) for x in ranks[p].values()))[
                : min(12, top)
            ]
            for pid in seed:
                sid = m.one("select sid from piece where id=?", pid)
                for r in m.db.execute("select a,b from link where a=? or b=?", (sid, sid)):
                    other = r[0] if r[1] == sid else r[1]
                    if other in sids:
                        key = m.one("select min(id) from piece where sid=?", other)
                        ranks[key]["關聯"] = 1
            candidates = []
            prefix = re.search(r"([a-zA-Z])\s*(?:字母)?開頭", query)
            fast = re.search(r"比\s*([a-zA-Z][\w.-]*?)\s*(?:更)?快", query, re.ASCII)
            # Rerank on the entire addressed span. A 128-character preview is not the document.
            exact = set()
            normalized = norm(query)
            if len(normalized) >= 3:
                grouped = defaultdict(list)
                for pid in ranks:
                    s, lo, hi = m.row("select sid,lo,hi from piece where id=?", pid)
                    grouped[s].append((pid, lo, hi))
                for sid, locs in grouped.items():
                    _, text = m.decode(m.source(sid))
                    for candidate, left_index, r in locs:
                        if normalized in norm(text[left_index:r]):
                            exact.add(candidate)
                    del text
            for pid, channels in ranks.items():
                s, brief = m.row("select sid,brief from piece where id=?", pid)
                score = sum(
                    (0.35 if k in ("分類", "關聯") else 1) / (20 + rank)
                    for k, rank in channels.items()
                )
                if pid in exact or query and len(normalized) < 3 and normalized in norm(brief):
                    score += 0.13
                if prefix and re.search(
                    r"(?<![A-Za-z])" + prefix[1] + r"[a-zA-Z0-9_-]+", brief, re.I
                ):
                    score += 0.025
                if fast and re.search(r"比\s*" + re.escape(fast[1]) + r"\s*更?快", brief, re.I):
                    score += (
                        0.01
                        if re.search("猜想|可能|假設|建議|未測|如果|不比|沒有比", brief)
                        else 0.055
                    )
                candidates.append((score, pid, s))
            chosen = []
            used = set()
            related = {}
            states = {}

            def applicable(pid, sid):
                lo, hi = m.row("select lo,hi from piece where id=?", pid)
                ids = []
                for f in m.db.execute(
                    "select id,field,lo,hi from fact where sid=? and lo<? and hi>?", (sid, hi, lo)
                ):
                    if v is not None:
                        key = (sids[sid]["project"], sids[sid]["subject"], f["field"])
                        if key not in states:
                            timeline = m.timeline(key[2], key[0], key[1], v, known)
                            states[key] = {
                                x["id"]
                                for x in timeline["history"]
                                if x["state"] in ("有效", "衝突")
                            }
                        if f["id"] not in states[key]:
                            continue
                        if query:
                            body = m.decode(m.source(sid))[1][f["lo"] : f["hi"]]
                            if normalized not in norm(body) and not set(terms).intersection(
                                tokens(body)
                            ):
                                continue
                    ids.append(f["id"])
                return ids

            for score, pid, s in sorted(candidates, key=lambda x: (-x[0], x[1])):
                if s in used:
                    continue
                related[pid] = applicable(pid, s)
                if v is not None and not related[pid]:
                    continue
                used.add(s)
                chosen.append((score, pid, s))
                if len(chosen) >= top:
                    break
            group = m.groups(used, maxk)
            hits = []
            for score, pid, s in chosen:
                trace = m.trace(s, piece=pid, rev=maxrev, known=maxk)
                body = trace["quote"]
                loc = trace["L5"]
                start = loc["chars"][0]
                from .literal import excerpt as clip

                offset, excerpt, includes = clip(body, query)
                if query and not includes:
                    positions = [body.casefold().find(t) for t in terms if t]
                    pos = next((x for x in positions if x >= 0), 0)
                    offset = max(0, pos - 100)
                    excerpt = body[offset : offset + 420]
                from .positions import locate_excerpt

                if loc["mapping"] == "direct":
                    byte0 = loc["raw_bytes"][0] + len(body[:offset].encode())
                    byte_range = [byte0, byte0 + len(excerpt.encode())]
                elif loc["mapping"] == "line_endings":
                    byte_range = locate_excerpt(m, s, start + offset, start + offset + len(excerpt))
                elif loc["mapping"] == "json_indent_2" and loc["raw_bytes"]:
                    from .positions import align_json

                    left, right = loc["raw_bytes"]
                    part = m.decode(m.source(s))[0][left:right]
                    left_index, r = next(align_json(part, body, [(offset, offset + len(excerpt))]))
                    byte_range = [left_index + left, r + left] if left_index is not None else None
                else:
                    byte_range = None
                hits.append(
                    dict(
                        id=s,
                        piece=pid,
                        uid=trace["uid"],
                        project=trace["project"],
                        subject=trace["subject"],
                        kind=trace["kind"],
                        uri=trace["uri"],
                        actor=trace["actor"],
                        sha256=loc["sha256"],
                        family_group=group[s],
                        exact=includes,
                        channels=ranks[pid],
                        scores=scores[pid],
                        rank=round(score, 6),
                        tags=trace["L0"][:40],
                        tag_count=len(trace["L0"]),
                        facts=related[pid],
                        chars=[start + offset, start + offset + len(excerpt)],
                        raw_bytes=byte_range,
                        mapping=loc["mapping"],
                        excerpt=excerpt,
                        verified=byte_range is not None,
                    )
                )
            return dict(
                hits=hits,
                eligible=len(sids),
                coverage=coverage,
                warnings=warnings,
                revision=maxrev,
                note="命中為原文候選。查詢生效狀態、撤回與衝突請使用時間軸。",
            )
