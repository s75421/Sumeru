"""A versioned, project-local directory. It indexes metadata, never inferred intent.

The index is a candidate selector only. The snapshot decides retirement and
visibility. Every returned reference is rechecked against the event and raw bytes.
"""

from __future__ import annotations

import zlib

from .journal import KINDS, projected
from .life503 import MAX_FILES

SCHEMA = 1
AXES = ("role", "origin", "form", "context", "evidence")
_LABELS = {
    "role": {
        "user": "使用者",
        "assistant": "助理",
        "tool": "工具",
        "source": "資料來源",
        "annotation": "註記",
        "gap": "缺口",
        "unknown": "角色未明",
    },
    "origin": {
        "codex": "Codex",
        "hermes": "Hermes",
        "import": "外部匯入",
        "manual": "主動註記",
        "unknown": "來源未明",
    },
    "form": {
        "text": "文字",
        "full": "完整記錄",
        "partial": "片段",
        "metadata": "僅中繼資料",
        "summary": "摘要",
        "annotation": "註記",
        "gap": "缺口",
        "unknown": "範圍未明",
    },
    "context": {
        "turn": "對話回合",
        "call": "工具呼叫",
        "work": "工作物件或批次",
        "standalone": "獨立記錄",
        "recovered": "補錄",
    },
    "evidence": {
        "statement": "只證明曾這樣說，勿直接當成現在的指令",
        "report": "助理陳述，完成與否須另查",
        "request": "已發出呼叫，結果待查",
        "receipt": "工具回條，工作結果須另驗",
        "reference": "可回查原件，事實仍須核對",
        "summary": "摘要可能省略細節，請回查來源",
        "amendment": "只適用於明示的修訂範圍",
        "missing": "原件缺漏，不可引用",
        "unknown": "資料不足，需查原件",
    },
    "state": {
        "current": "快照內未被取代",
        "superseded": "已被取代",
        "gap": "留有缺口",
        "recovered": "歷史補錄",
        "closed": "結束或撤回",
        "inactive": "僅供回查，日常檢索停用",
        "unknown": "效力未查",
    },
}

_KIND = {
    "user": ("user", "statement"),
    "assistant": ("assistant", "report"),
    "tool": ("tool", "request"),
    "tool_call": ("tool", "request"),
    "tool_result": ("tool", "receipt"),
    "result": ("tool", "receipt"),
    "source": ("source", "reference"),
    "observation": ("source", "reference"),
    "note": ("annotation", "summary"),
    "gap": ("gap", "missing"),
    **{k: ("annotation", "amendment") for k in ("correction", "decision", "retire", "close")},
}


def facets():
    """Stable program tokens paired with labels. A caller may localize these."""
    return {**{k: dict(v) for k, v in _LABELS.items()}, "kind": {k: k for k in sorted(KINDS)}}


def classify(view):
    """Only use structural tags. Current vs superseded requires a journal snapshot."""
    kind = view.get("kind")
    role, evidence = _KIND.get(kind, ("unknown", "unknown"))
    source, session = view.get("source", ""), view.get("session", "")
    if session.startswith("import:"):
        origin = "import"
    elif session.startswith(("notes:", "annotations:")) or source.startswith("codex://handoff/"):
        origin = "manual"
    elif source.startswith("codex://"):
        origin = "codex"
    elif source.startswith("hermes://"):
        origin = "hermes"
    else:
        origin = "unknown"
    form = view.get("coverage")
    if kind == "gap":
        form = "gap"
    elif kind == "note":
        form = "summary"
    elif form in ("visible_text", "text_parts", "visible_output", "visible_output_parts"):
        form = "partial"
    elif form not in _LABELS["form"]:
        form = "unknown"
    if form == "gap":
        evidence = "missing"
    elif form == "summary":
        evidence = "summary"
    if (
        origin == "codex"
        and view.get("version") == "recovered"
        and view.get("run", "").startswith("gap/")
    ):
        context = "recovered"
    elif view.get("call") or view.get("tool"):
        context = "call"
    elif kind != "gap" and any(view.get(k) for k in ("object", "version", "run", "scope")):
        context = "work"
    elif view.get("turn") and view.get("turn") != view.get("key"):
        context = "turn"
    else:
        context = "standalone"
    state = {"retire": "closed", "close": "closed", "gap": "gap"}.get(kind, "unknown")
    if state == "unknown" and view.get("version") == "recovered":
        state = "recovered"
    return dict(
        schema=SCHEMA,
        role=role,
        origin=origin,
        form=form,
        context=context,
        evidence=evidence,
        state=state,
    )


def augment(view, *, state=None):
    """Attach compact labels without copying user-controlled strings into the guide."""
    labels = classify(view)
    if state is not None:
        if state not in _LABELS["state"]:
            raise ValueError("unknown state")
        if labels["state"] == "unknown":
            labels["state"] = state
    guide = " · ".join(
        _LABELS[k][labels[k]] for k in ("origin", "role", "form", "context", "state")
    )
    guide += "。" + _LABELS["evidence"][labels["evidence"]] + "。"
    if labels["origin"] == "import" and labels["role"] in ("user", "assistant"):
        guide += "匯入角色未經身分查證。"
    if labels["state"] == "recovered":
        guide += "補錄時間不代表事件時間。"
    out = dict(view, classification=labels, guide=guide)
    # A caller may reclassify a previously annotated view at a different cutoff.
    out.pop("repaired_by", None)
    out.pop("recovered_from", None)
    out.pop("life_reason", None)
    out.pop("memory_use", None)
    out["eligible_for_automatic_action"] = False
    return out


def install(conn):
    """Create derived objects inside the caller's transaction, never commit it."""
    conn.execute("""CREATE TABLE IF NOT EXISTS catalog_v1(
        id INTEGER PRIMARY KEY REFERENCES event(id) ON DELETE CASCADE,
        role TEXT NOT NULL, origin TEXT NOT NULL, form TEXT NOT NULL,
        context TEXT NOT NULL, evidence TEXT NOT NULL)""")
    for col in AXES:
        conn.execute(f"CREATE INDEX IF NOT EXISTS catalog_v1_{col} ON catalog_v1({col},id DESC)")
    # Keep erasure working for an older client that has foreign_keys disabled.
    conn.execute("""CREATE TRIGGER IF NOT EXISTS catalog_v1_erase AFTER DELETE ON event
        BEGIN DELETE FROM catalog_v1 WHERE id=OLD.id; END""")


def _values(conn, rid, meta):
    if "session" not in meta or ("key" not in meta and meta.get("turn")):
        row = conn.execute("SELECT session,k FROM event WHERE id=?", (rid,)).fetchone()
        if row is None:
            raise LookupError("no event to index")
        meta = dict(meta, session=row[0], key=row[1])
    labels = classify(meta)
    return tuple(labels[k] for k in AXES)


def index_matches(conn, rid, meta):
    row = conn.execute(
        "SELECT role,origin,form,context,evidence FROM catalog_v1 WHERE id=?", (rid,)
    ).fetchone()
    return row is not None and tuple(row) == _values(conn, rid, meta)


def index_event(conn, rid, meta):
    """Accept already verified metadata in the same transaction as the source event."""
    cur = conn.execute(
        """INSERT INTO catalog_v1(id,role,origin,form,context,evidence)
        VALUES (?,?,?,?,?,?)
        ON CONFLICT(id) DO UPDATE SET role=excluded.role, origin=excluded.origin,
        form=excluded.form, context=excluded.context, evidence=excluded.evidence
        WHERE (role,origin,form,context,evidence) IS NOT
        (excluded.role,excluded.origin,excluded.form,excluded.context,excluded.evidence)""",
        (rid, *_values(conn, rid, meta)),
    )
    return bool(cur.rowcount)


def _exists(conn, table):
    return bool(
        conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
        ).fetchone()
    )


def _describe(db, view, rid, cutoff, row):
    why = db.life_reason(row, cutoff)
    state = "inactive" if why else "current"
    if (
        why == "superseded"
        and db.db.execute(
            "SELECT 1 FROM retired WHERE old_id=? AND by_id<=? LIMIT 1", (rid, cutoff)
        ).fetchone()
    ):
        state = "superseded"
    out = augment(view, state=state)
    if why:
        out.update(life_reason=why, eligible_for_automatic_action=False)
    if view.get("life") == "lesson":
        out.update(memory_use="engineering_reference_only", eligible_for_automatic_action=False)
        out["guide"] += "工程經驗只供參考，不作續作依據。"
    gap = view["kind"] == "gap"
    if not gap and out["classification"]["context"] != "recovered":
        return out
    if not _exists(db.db, "sm5_recovery"):
        return out
    # Never show today's pending/excluded flags, which are not historical events.
    link = db.db.execute(
        """SELECT gap_id, repair_id FROM sm5_recovery
        WHERE gap_id=? AND outcome='repaired' AND repair_id<=?""",
        (rid if gap else _gap_id(view), cutoff),
    ).fetchone()
    if not link or not 0 < link[0] < link[1] or (not gap and link[1] != rid):
        return out
    other = link[1] if gap else link[0]
    row = db.db.execute("SELECT * FROM event WHERE id=?", (other,)).fetchone()
    if row is None or row["session"] != view["session"]:
        return out
    _, meta = db._check(row)
    from .recovery import _put_key

    original, restored = (view, meta) if gap else (meta, view)
    gap_key, restored_key = (view["key"], row["k"]) if gap else (row["k"], view["key"])
    if (
        original["kind"] == "gap"
        and restored_key == _put_key(gap_key)
        and original["turn"] == restored["turn"]
        and restored["version"] == "recovered"
        and restored["run"] == f"gap/{link[0]}"
        and original["source"] == restored["source"]
    ):
        out["repaired_by" if gap else "recovered_from"] = str(db.base + other)
        if gap:
            out["guide"] += "另有補錄，請依編號回查。"
    return out


def _gap_id(view):
    value = view["run"][4:]
    return int(value) if value.isascii() and value.isdigit() and len(value) <= 11 else 0


def describe(db, view, at=None):
    """Annotate a Journal view, without trusting a stale or foreign identifier."""
    rid, cutoff = db.local_id(view["sid"]), db.cutoff(at)
    row = db.db.execute("SELECT * FROM event WHERE id=? AND id<=?", (rid, cutoff)).fetchone()
    if row is None:
        raise LookupError("no such evidence at snapshot")
    if (
        view.get("sha256") != row["sha"]
        or view.get("key") != row["k"]
        or view.get("verified") is not True
    ):
        raise ValueError("not a verified journal view")
    text, meta = db._check(row)
    parent = db.base + row["parent"] if row["parent"] else None
    predecessor = view.get("supersedes")
    if (
        view.get("session") != row["session"]
        or any(view.get(k) != v for k, v in meta.items())
        or any(k in view and k not in meta for k in ("life", "expires_at", "depends_on"))
        or (
            predecessor is not None
            if parent is None
            else type(predecessor) not in (str, int) or str(predecessor) != str(parent)
        )
    ):
        raise ValueError("changed metadata")
    start, end = view["chars"]
    proof = dict(
        recorded_us=row["seen"],
        verified_scope="original_bytes_only",
        length=len(text),
        truncated=(start, end) != (0, len(text)),
        area="workspace",
        evidence="historical",
    )
    if (
        type(start) is not int
        or type(end) is not int
        or any(type(view.get(k)) is not type(v) or view[k] != v for k, v in proof.items())
        or view.get("text", text) != text
        or not (0 <= start <= end <= len(text))
        or view["excerpt"] != text[start:end]
    ):
        raise ValueError("changed content")
    return _describe(db, view, rid, cutoff, row)


@projected
def browse(db, *, filters=None, at=None, before=None, limit=10, history=False, exclude=None):
    """Seek by newest id first. Reuse snapshot and next_before on subsequent pages.

    No body, excerpt, identity, URL, path or free-form tag is returned. Use trace
    to request original content. The saved catalogue is optional during backfill.
    """
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("limit must be 1..100")
    if filters is None:
        filters = {}
    allowed = facets()
    if not isinstance(filters, dict) or any(
        k not in allowed or not isinstance(v, str) or v not in allowed[k]
        for k, v in filters.items()
    ):
        raise ValueError("invalid catalog filter")
    snap = at or db.freeze()
    cutoff = db.cutoff(snap)
    start = cutoff + 1 if before is None else db.local_id(before)
    if before is not None and start > cutoff:
        raise ValueError("cursor outside snapshot")
    use_index = any(k in filters for k in AXES) and _exists(db.db, "catalog_v1")
    if use_index:
        # A short index during initial catch-up must not silently drop old rows.
        use_index = bool(
            db.db.execute(
                "SELECT (SELECT count(*) FROM catalog_v1)=(SELECT count(*) FROM event)"
            ).fetchone()[0]
        )
    args = [start]
    if use_index:
        sql = "SELECT e.* FROM catalog_v1 c JOIN event e ON e.id=c.id WHERE c.id<?"
        for key in AXES:
            if key in filters:
                sql += f" AND c.{key}=?"
                args.append(filters[key])
    else:
        sql = "SELECT e.* FROM event e WHERE e.id<?"
    if "kind" in filters:
        sql += " AND e.kind=?"
        args.append(filters["kind"])
    if exclude:
        sql += " AND NOT (e.session=? AND e.turn=?)"
        args.extend(exclude)
    state = filters.get("state")
    if not history or state == "current":
        sql += """ AND e.kind NOT IN ('retire','close','gap')
            AND NOT EXISTS (SELECT 1 FROM retired WHERE old_id=e.id AND by_id<=?)"""
        args.append(cutoff)
    if state == "gap":
        sql += " AND e.kind='gap'"
    elif state == "closed":
        sql += " AND e.kind IN ('retire','close')"
    elif state == "superseded":
        sql += " AND EXISTS (SELECT 1 FROM retired WHERE old_id=e.id AND by_id<=?)"
        args.append(cutoff)
    # Page through rare categories without decompressing the entire journal.
    budget = max(limit * 4, 64)
    sql += " ORDER BY " + ("c" if use_index else "e") + ".id DESC LIMIT ?"
    hits, skipped, scanned, last, next_before = [], 0, 0, None, None
    for row in db.db.execute(sql, (*args, budget + 1)):
        if len(hits) == limit or scanned == budget:
            next_before = str(db.base + last)
            break
        last = row["id"]
        scanned += 1
        try:
            _, meta = db._check(row)
            view = dict(meta, session=row["session"], key=row["k"])
            item = _describe(db, view, last, cutoff, row)
        except (ValueError, TypeError, KeyError, zlib.error):
            skipped += 1
            continue
        cls = item["classification"]
        if not history and cls["state"] != "current":
            continue
        if any(cls[k] != value for k, value in filters.items() if k != "kind"):
            continue
        hit = dict(
            sid=str(db.base + last), kind=meta["kind"], classification=cls, guide=item["guide"]
        )
        for k in (
            "repaired_by",
            "recovered_from",
            "life_reason",
            "memory_use",
            "eligible_for_automatic_action",
        ):
            if k in item:
                hit[k] = item[k]
        hits.append(hit)
    return dict(
        schema=SCHEMA,
        snapshot=snap,
        life_partial=db.life_partial or db.life.probes >= MAX_FILES,
        next_before=next_before,
        hits=hits,
        skipped=skipped,
        scanned=scanned,
        verified_scope="original_bytes_only",
    )


@projected
def inspect_page(db, *, at=None, before=None, limit=64):
    """Count a bounded slice of the ledger. Return no bodies or user labels."""
    from collections import Counter

    if type(limit) is not int or not 1 <= limit <= 256:
        raise ValueError("limit must be 1..256")
    snap = at or db.freeze()
    cutoff = db.cutoff(snap)
    start = cutoff + 1 if before is None else db.local_id(before)
    if before is not None and start > cutoff:
        raise ValueError("cursor outside snapshot")
    counts = Counter()
    last = next_before = None
    for i, row in enumerate(
        db.db.execute("SELECT * FROM event WHERE id<? ORDER BY id DESC LIMIT ?", (start, limit + 1))
    ):
        if i == limit:
            next_before = str(db.base + last)
            break
        last = row["id"]
        try:
            reason = db.life_reason(row, cutoff, verify_body=True)
            meta = db._verified_meta(row)
            state = reason or ("lesson" if meta.get("life") == "lesson" else "candidate")
        except (LookupError, KeyError, ValueError, TypeError, RecursionError, zlib.error):
            db.life_partial = True
            state = "unverified"
        counts[state] += 1
    return dict(
        snapshot=snap,
        next_before=next_before,
        recent_sample=sum(counts.values()),
        disposition=dict(counts),
        external_probes=db.life.probes,
        life_partial=db.life_partial or db.life.probes >= MAX_FILES,
        mode="projection_only",
        deleted=0,
    )
