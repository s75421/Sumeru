"""Local evidence receipts. Dependencies point from this adapter to the Sumeru engine only."""

import re

from sumeru.vault.chinese import FIELD, canonical, tokens
from sumeru.vault.clock import iso, point
from sumeru.vault.integrity import require

VERSION = "3.1.0"
LIMIT = 8


def scope(m, project, subject, k, query):
    rows = [
        tuple(x)
        for x in m.db.execute(
            "select distinct project,subject from source where seen<=? order by project,subject",
            (k,),
        )
    ]
    if not project and subject and not any(s == subject for p, s in rows):
        if sum(p == subject for p, s in rows) == 1:
            project, subject = subject, ""
    if project and not any(p == project for p, s in rows):
        names = {p for p, s in rows if project in (p + "專案", p + "案卷", p + "計畫")}
        if len(names) == 1:
            project = names.pop()
    if not project:
        names = {p for p, s in rows if p in query}
        if len(names) == 1:
            project = names.pop()
    options = [
        (p, s) for p, s in rows if (not project or p == project) and (not subject or s == subject)
    ]
    if len(options) > 1 and not subject:
        names = {(p, s) for p, s in options if s in query}
        if len(names) == 1:
            options = list(names)
    return options


def receipt(m, t, record=None, piece=None):
    e = dict(
        sid=t["id"],
        source=t["kind"],
        actor=t["actor"],
        recorded=t["recorded"],
        quote=t["quote"][:520],
        chars=t["L5"]["chars"],
        raw_bytes=t["L5"]["raw_bytes"],
        mapping=t["L5"]["mapping"],
        verified=t["L5"]["verified"],
        sha256=t["L5"]["sha256"],
        truncated=len(t["quote"]) > 520,
    )
    if e["truncated"]:
        from sumeru.vault.positions import locate_excerpt

        val = (record or {}).get("value") or ""
        start = max(0, t["quote"].find(val) - 85)
        e["quote"] = t["quote"][start : start + max(520, len(val) + 85)]
        left = e["chars"][0] + start
        e["chars"] = [left, left + len(e["quote"])]
        e["raw_bytes"] = locate_excerpt(m, e["sid"], *e["chars"])
    if piece:
        e["piece"] = piece
    if record:
        e.update(
            event=record["id"],
            state=record["state"],
            op=record["op"],
            value=record["value"],
            valid=record["valid"],
            until=record["until"],
            family=record["root_group"],
        )
    if not e["verified"] or e["raw_bytes"] is None:
        e.update(verified=False, state="僅供定位，無原始引文", value=None, quote="")
    return e


def fields(app, p, s, field, valid, known):
    e = app.call("evidence", field=field, project=p, subject=s, valid=valid, known=known)
    active = [x for x in e["history"] if x["state"] in ("有效", "衝突")]
    rest = [x for x in e["history"] if x["state"] not in ("有效", "衝突")]
    # Prioritize distinct opposing values over repetitions of one source.
    unique = {}
    for x in active:
        unique.setdefault(x["value"], x)
    selected = list(unique.values())
    for x in rest:
        if len(selected) >= min(3 + len(unique), LIMIT):
            break
        if (
            not active
            or x["state"] in ("期限待確認", "有後續原話待核")
            or x.get("origin") in ("followup", "candidate")
        ):
            selected.append(x)
    if not selected:
        selected = rest[:3]
    evidence = []
    for x in selected[:LIMIT]:
        t = app.call("trace", sid=x["source"], fact=x["id"], known=known)
        require(x["quote"] == t["quote"] and x["range"] == t["L5"]["chars"], "引用定位不一致")
        item = receipt(app.store, t, x)
        item["origin"] = x.get("origin", "legacy")
        if item["truncated"]:
            item.update(state="引文過長，需展開原件", value=None)
        if x.get("origin") in ("candidate", "followup"):
            item.update(value=None, state="原話待核")
        evidence.append(item)
    return dict(
        field=e["field"],
        valid_at=e["valid_at"],
        known_at=e["known_at"],
        status=e["status"] if active or not rest else "有歷史，無有效值",
        families=e["family_count"],
        events=len(e["history"]),
        other_events=len(e["history"]) - len(evidence),
        historical_states={
            z: sum(x["state"] == z for x in rest) for z in sorted(set(x["state"] for x in rest))
        },
        omitted_values=max(0, len(unique) - LIMIT),
        evidence=evidence,
        meaning="只有有效及衝突列代表該日記載。衝突須並列。其他列為歷程。來源家族不等於獨立查證。",
    )


def literal(m, p, s, q, known):
    from .literal import exact

    if not q or not q.strip() or len(q) > 420:
        return []
    results = exact(m, q.strip(), p, s, known=known, top=LIMIT)
    return [
        dict(
            sid=h["id"],
            piece=h["piece"],
            source=h["kind"],
            quote=h["excerpt"],
            sha256=h["sha256"],
            actor=h["actor"],
            chars=h["chars"],
            raw_bytes=h["raw_bytes"],
            mapping=h["mapping"],
            recorded=h["recorded"],
            exact=True,
            events=h["facts"],
        )
        for h in results["hits"]
        if h["verified"]
    ]


def candidates(app, p, s, q, valid, known):
    exact = literal(app.store, p, s, q, known) if not valid else []
    if exact:
        return dict(
            status="原文候選",
            mode="精確全文",
            evidence=exact,
            warnings=[],
            meaning="逐字命中，僅供核對原文，不能證明已執行或仍有效。",
        )
    opts = dict(project=p, subject=s, known=known, valid=valid, query=q, top=4)
    result = app.call("search", semantic=False, **opts)
    mode = "全文"
    exact = [h for h in result["hits"] if h["exact"]]
    if exact:
        hits = exact
    else:
        mode = "混合"
        result = app.call("search", semantic=True, **opts)
        hits = [
            h
            for h in result["hits"]
            if h["exact"]
            or (
                "全文" in h["channels"]
                and any(len(t) >= 2 and t in h["excerpt"].casefold() for t in tokens(q))
            )
        ]
    rows = []
    for h in hits:
        if not h["verified"]:
            continue
        require(h["verified"] and h["project"] == p and h["subject"] == s, "片段歸屬錯誤")
        rows.append(
            dict(
                sid=h["id"],
                piece=h["piece"],
                source=h["kind"],
                quote=h["excerpt"],
                sha256=h["sha256"],
                actor=h["actor"],
                chars=h["chars"],
                raw_bytes=h["raw_bytes"],
                mapping=h["mapping"],
                recorded=iso(app.store.source(h["id"])["seen"]),
                exact=h["exact"],
                events=h["facts"],
            )
        )
    return dict(
        status="原文候選" if rows else "未找到匹配片段",
        evidence=rows,
        mode=mode,
        warnings=result["warnings"][:3],
        coverage=result.get("coverage", {}),
        meaning="只供核對原文。相似度不表示答案正確、現在有效或已經執行。未寫明的信息仍未知。",
    )


def _recall(app, a):
    require(
        isinstance(a, dict)
        and set(a) <= set("project subject query field sid piece fact valid known".split()),
        "參數不符",
    )

    def text(k):
        v = a.get(k)
        if v is None:
            return ""
        require(isinstance(v, str), "文字參數格式不符")
        return v.strip()

    p, s, q, field, valid, known = map(
        text, ("project", "subject", "query", "field", "valid", "known")
    )
    dates = {
        f"{y}-{int(mo):02}-{int(day):02}"
        for y, mo, day in re.findall(r"(?<!\d)(\d{4})[-/.年](\d{1,2})[-/.月](\d{1,2})(?!\d)", q)
    }
    if dates and not known:
        if len(dates) > 1 or valid and valid[:10] not in dates:
            return dict(version=VERSION, status="日期不一致，請分次指定生效日或已知日", evidence=[])
        if not valid and not re.search("收錄|當時知道|已知", q):
            valid = next(iter(dates))
    ids = [a.get(x) for x in ("sid", "fact", "piece")]
    require(all(x is None or type(x) is int and x > 0 for x in ids), "編號應為正整數")
    sid, fact, piece = ids
    require(not (fact and piece), "請指定事件或片段其中一種")
    require(sid or q or field or fact, "需要欄位、原文查詢或原件編號")
    for t in (valid, known):
        if t:
            require(re.match(r"^\d{4}-\d{2}-\d{2}(?:$|[T ])", t), "請使用 ISO 日期或時間")
    k = point(known, 2**63 - 1, True)
    point(valid, None, True)
    m = app.store
    packet = dict(
        version=VERSION,
        project=p,
        subject=s,
        evidence=[],
        boundary="歷史記載。未查現況，未執行任何修改。只按引文回答，未提及的會議、核准、因果和現況均無從推定。",
    )
    with m.atomic(False):
        if not sid and fact:
            sid = m.one("select sid from fact where id=?", fact)
            if not sid:
                return dict(packet, status="此範圍未找到原件")
        require(not piece or sid, "片段請同時指定原件")
        if sid:
            exists = m.row("select project,subject from source where id=? and seen<=?", sid, k)
            if not exists or p and p != exists[0] or s and s != exists[1]:
                return dict(packet, status="此範圍未找到原件")
            if valid:
                require(not piece and (field or fact), "按日期核對原件時需指定欄位或事件")
                if fact:
                    f = m.fact(fact)
                    require(
                        f["sid"] == sid and (not field or canonical(field) == f["field"]),
                        "事件與指定原件或欄位不符",
                    )
                    field = f["field"]
                result = fields(app, *exists, canonical(field), valid, known or None)
                packet.update(result, project=exists[0], subject=exists[1])
                packet["requested_evidence_returned"] = any(
                    e["sid"] == sid and (not fact or e["event"] == fact) for e in result["evidence"]
                )
                return packet
            t = app.call("trace", sid=sid, known=known or None, fact=fact, piece=piece)
            if field and not fact and not piece:
                ids = [x["id"] for x in t["L2"] if x["field"] == canonical(field)]
                if len(ids) == 1:
                    fact = ids[0]
                    t = app.call("trace", sid=sid, known=known or None, fact=fact)
            row = receipt(m, t, piece=piece)
            if fact:
                row["event"] = fact
            return dict(
                packet,
                status="原件節錄",
                project=t["project"],
                subject=t["subject"],
                evidence=[row],
                meaning="定位原件，不判定現行有效性。",
            )
        options = scope(m, p, s, k, q)
        if not options:
            return dict(
                packet,
                status="此範圍無已收錄資料",
                matched=False,
                meaning="已核對指定範圍，沒有對應原件。這是查詢結果，並非工具故障。其他專案的同名欄位不能填入本案，缺值保留未知。",
            )
        if len(options) != 1:
            return dict(
                packet,
                status="需確認專案或對象",
                total=len(options),
                meaning="查詢沒有唯一範圍。依原始問題明示的 project、subject 核對；不確定時保留未知。",
            )
        if not p and not s and options[0][0] not in ("一般", "舊文件庫") and options[0][0] not in q:
            return dict(
                packet,
                status="需確認專案或對象",
                meaning="缺少專案識別，資料庫只有一個專案也無法證明它是所問的專案。",
            )
        p, s = options[0]
        packet.update(project=p, subject=s)
        if a.get("subject") and not a.get("project") and a.get("subject") == p and p != s:
            packet["resolved_scope"] = "所給對象名只對應唯一同名專案，已按該專案定位，請核對範圍。"
        if a.get("project") and a["project"] != p:
            packet.update(requested_project=a["project"])
        if not field and q and p != "舊文件庫":
            matches = {canonical(x) for x in re.findall(FIELD, q)}
            if matches == {"預算", "金額"} and not m.one(
                "select 1 from fact f join source s on f.sid=s.id where s.project=? and s.subject=? and f.field=? and s.seen<=? limit 1",
                p,
                s,
                "金額",
                k,
            ):
                matches = {"預算"}
            if valid and len(matches) > 1 and re.search("暫用|臨時|暫時", q):
                active = {
                    x[0]
                    for x in m.db.execute(
                        """select distinct f.field from fact f join source s on s.id=f.sid
                    where s.project=? and s.subject=? and s.seen<=? and f.op='暫時' and f.v0<=? and f.v1>?""",
                        (p, s, k, point(valid, None, True), point(valid, None, True)),
                    )
                }
                if len(active & matches) == 1:
                    matches &= active
            if (
                len(matches) == 1
                and m.one(
                    "select 1 from fact f join source s on f.sid=s.id where s.project=? and s.subject=? and f.field=? and s.seen<=? limit 1",
                    p,
                    s,
                    next(iter(matches)),
                    k,
                )
                and len(q) < 45
                and not re.search("文件|檔名|逐字|包含|全文|提及", q)
            ):
                field = next(iter(matches))
        if field:
            packet.update(fields(app, p, s, canonical(field), valid or None, known or None))
            if not packet["evidence"]:
                packet["meaning"] = (
                    "此欄沒有可核對的結構化紀錄，不能推定沒有原文。可另用 query 查文件。"
                )
            return packet
        if q.startswith(p) and len(q) > len(p):
            q = q[len(p) :].strip() or q
        packet.update(candidates(app, p, s, q, valid or None, known or None))
        return packet


def recall(app, a):
    # Database defaults describe a storage scope, never an actor, prior value or prior decision.
    with app.store.atomic(False):
        packet = _recall(app, a)
        if packet.get("subject") == "預設":
            packet["subject"] = None
        if packet.get("status") == "原文候選" or packet.get("status") == "原件節錄":
            for row in packet["evidence"]:
                lo, hi = row["chars"]
                facts = []
                for (fid,) in app.store.db.execute(
                    "select id from fact where sid=? and lo<? and hi>? order by id",
                    (row["sid"], hi, lo),
                ):
                    if row.get("events") is not None and fid not in row["events"]:
                        continue
                    f = app.store.fact(fid)
                    facts.append(
                        dict(
                            event=fid,
                            field=f["field"],
                            op=f["op"],
                            valid=iso(f["v0"]),
                            until=iso(f["v1"]),
                        )
                    )
                if facts:
                    row["cited_intervals"] = facts[:8]
                    row["more_intervals"] = max(len(facts) - 8, 0)
        if packet.get("evidence"):
            for row in packet["evidence"]:
                row["project"] = packet["project"]
            packet["date_key"] = (
                "recorded 是收錄時間。valid 是記載的生效時間，until 為不含終點。未標示前值就不推斷前值。"
            )
            if packet.get("valid_at"):
                packet["claim_scope"] = (
                    "僅能證明 "
                    + packet["valid_at"][:10]
                    + " 的記載。若轉述或翻譯請保留日期和「記載」語氣（records list），實機運行仍未知。"
                )
        return packet
