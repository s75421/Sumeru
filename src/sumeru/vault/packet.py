"""Select human-readable original excerpts. No agent instructions or model calls."""

from .clock import iso, now, point
from .integrity import require, sha
from .literal import excerpt, locate
from .positions import locate_excerpt


def bundle(
    app, *, project, field="", query="", subject="預設", known=None, valid=None, budget=900, limit=8
):
    """Budget counts characters of the compact view. Receipts remain outside that view."""
    m = app.store
    require(
        not query or (query.strip() and len(query) <= 420), "原文查詢需為 1 至 420 字的非空白片段"
    )
    require(project and subject and bool(field) != bool(query), "請指定專案與一個欄位或一段原文")
    require(
        type(budget) is int and budget >= 1 and type(limit) is int and limit >= 1,
        "請指定正整數預算及筆數",
    )
    require(not query or valid is None, "請以欄位查詢生效時間")
    with m.atomic(False):
        cutoff = max(now(), int(m.one("select body from config where name='tx'") or 0))
        known = iso(point(known, cutoff, True))
        valid = iso(point(valid, cutoff, True)) if field or valid else None
        params = dict(
            project=project,
            subject=subject,
            field=field,
            query=query,
            known=known,
            valid=valid,
            budget=budget,
            limit=limit,
        )
        selected = {}
        if field:
            report = m.timeline(field, project, subject, valid, known)
            # Include competing values, the current event, its predecessor, and unresolved follow-ups.
            rows = report["history"]
            needed = [
                x
                for x in rows
                if x["state"] in ("有效", "衝突", "有後續原話待核", "舊版原文待核", "期限待確認")
            ]
            latest = max((x["known"] for x in needed), default="")
            needed += [
                x
                for x in rows
                if x["known"] >= latest and x["state"] not in ("未生效", "已過期", "舊文件")
            ]
            # Preserve the immediate predecessor of a correction, even for older rows without a ref.
            for event in needed.copy():
                if event["op"] in ("更正", "撤回", "恢復") and not event["ref"]:
                    prior = [
                        x
                        for x in rows
                        if x["actor"] == event["actor"]
                        and x["known"] < event["known"]
                        and x["state"] not in ("未生效", "舊文件")
                    ]
                    if prior:
                        needed.append(max(prior, key=lambda x: x["known"]))
            refs = {x["ref"] for x in needed if x["ref"]}
            while refs:
                extra = [x for x in rows if x["id"] in refs and x not in needed]
                needed.extend(extra)
                refs = {x["ref"] for x in extra if x["ref"]}
            for x in needed:
                selected[x["source"]] = x["state"]
        else:
            from .literal import exact

            hits = exact(m, query, project, subject, known=known, top=limit + 1)["hits"]
            for h in hits:
                selected[h["id"]] = "原文命中"
        cards = []
        for sid in sorted(selected, reverse=True)[:limit]:
            src = m.source(sid)
            _, text = m.decode(src)
            require(
                (src["project"], src["subject"]) == (project, subject)
                and src["seen"] <= point(known),
                "歸屬不符",
            )
            # Do not project a partial turn as a complete statement.
            lo, hi = 0, len(text)
            if query and len(text) > 420:
                lo, part, found = excerpt(text, query)
                require(found, "無法定位查詢文字")
                hi = lo + len(part)
                if lo or hi < len(text):
                    selected[sid] = "原文局部，另有上下文"
            role = src["actor"] or {"user": "使用者", "assistant": "助手", "tool": "工具"}.get(
                src["kind"], src["kind"]
            )
            cards.append(
                dict(
                    sid=sid,
                    source=src["kind"],
                    role=role,
                    quote=text[lo:hi],
                    chars=[lo, hi],
                    source_length=len(text),
                    partial=bool(lo or hi < len(text)),
                    raw_bytes=locate_excerpt(m, sid, lo, hi),
                    text_form="原文字元" if src["codec"] else "可定位的轉換文字",
                    recorded=iso(src["seen"]),
                    sha256=src["sha"],
                    state=selected[sid],
                )
            )
        cards.reverse()
        lines = [f"#{r['sid']} {r['role']}（{r['state']}） {r['quote']}" for r in cards]
        full = "\n".join(lines)
        complete = len(cards) == len(selected) and len(full) <= budget
        # A truncated correction chain is more misleading than an explicit request for more space.
        missing_raw = any(row["raw_bytes"] is None for row in cards)
        if missing_raw:
            complete = False
        if not complete:
            status = "無法定位原始內文" if missing_raw else "需要更多上下文"
            compact = ""
            cards = []
        else:
            status = "原文摘錄" if cards else "無可核對原文"
            compact = full
        result = dict(
            version=4,
            request=params,
            status=status,
            complete=complete,
            source_ids=sorted(selected),
            required_chars=len(full) if len(selected) <= limit else None,
            chars=len(compact),
            context=compact,
            evidence=cards,
        )
        return dict(result, digest=sha(result))


def verify_packet(app, packet, request=None):
    """Re-read original bytes, validate attribution and independently replay selection."""
    try:
        params = packet["request"]
        if request is not None:
            require(params == request, "請求與原先條件不符")
        m = app.store
        with m.atomic(False):
            require(
                packet["digest"] == sha({k: v for k, v in packet.items() if k != "digest"}),
                "封包已有變動",
            )
            for row in packet["evidence"]:
                src = m.source(row["sid"])
                raw, text = m.decode(src)
                lo, hi = row["chars"]
                require(
                    (src["project"], src["subject"]) == (params["project"], params["subject"]),
                    "歸屬不符",
                )
                require(
                    0 <= lo <= hi <= len(text)
                    and text[lo:hi] == row["quote"]
                    and row["sha256"] == src["sha"],
                    "引文不符",
                )
                require(row["raw_bytes"] is not None, "無法定位原始內文")
                if src["codec"]:
                    a, b = row["raw_bytes"]
                    require(raw[a:b].decode("utf8") == row["quote"], "位元組不符")
                if params["query"]:
                    require(locate(row["quote"], params["query"]) is not None, "缺少查詢文字")
            if params["query"] and packet["complete"]:
                # An independent pass through original sources also finds records absent
                # from a damaged index. Do not use index replay alone to certify coverage.
                from .literal import original_ids

                ids = original_ids(
                    m, params["query"], params["project"], params["subject"], point(params["known"])
                )
                require(ids == set(packet["source_ids"]), "原件與索引命中不一致，請逐份查漏")
            expected = bundle(app, **params)
            require(packet == expected, "缺少或混入其他原件，請重新取回")
            return dict(
                ok=bool(packet["complete"] and packet["evidence"]),
                replayed=True,
                status=packet["status"],
                sources=len(packet["evidence"]),
            )
    except Exception as exc:
        return dict(ok=False, replayed=False, reason=str(exc))
