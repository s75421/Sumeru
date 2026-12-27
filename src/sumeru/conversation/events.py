from pathlib import Path

from sumeru import Memory
from sumeru.conversation.policy import contextual

from .capture import learn
from .recall import recall, task


def handle(r):
    data = Path(r["data"])
    user = r.get("owner")
    private = data / "passive" / (user + ".sqlite3") if user else None
    shared = data / "vault.sqlite3"
    if r.get("manifest_receipt"):
        from sumeru.context.delivery import persist

        if (
            not private
            or not private.is_file()
            or (data / "passive-paused").exists()
            or (data / "context-paused").exists()
        ):
            return {}
        with Memory(private) as app:
            return persist(app, r["manifest_receipt"])
    if r.get("worksheet"):
        if (
            not private
            or not private.exists()
            or (data / "passive-paused").exists()
            or (data / "context-paused").exists()
        ):
            return {}
        from sumeru.conversation.derive import plan

        item = r["worksheet"]
        with Memory(private) as app:
            now = contextual(app, dict(text=item["text"]))
            if not now or now["context"] != item["context"]:
                return {}
            return dict(plan=plan(item))
    if r.get("verification"):
        from sumeru.conversation.objective import verify

        if not private or (data / "passive-paused").exists():
            return dict(state="無法確認", reason="被動收錄已暫停")
        with Memory(private) as app:
            return verify(app, r["verification"], (data / "context-paused").exists())
    if r.get("event"):
        if not private or (data / "passive-paused").exists():
            return dict(status="paused")
        if r["event"]["kind"] == "user":
            import re

            from sumeru.conversation.capture import parse
            from sumeru.conversation.witness import CLUE

            text = r["event"]["text"]
            base, ix = parse(text)
            if (
                ix
                and re.search(CLUE, text[ix:])
                and re.search("幫我找|回想|還記得|想不起|[?？]", text[ix:])
                and not re.search("請記住|請記錄|更正為", text[ix:])
            ):
                info = dict(
                    status="no_event", project=base["project"], subject=base.get("subject", "")
                )
                if private.exists() and not (data / "context-paused").exists():
                    from sumeru.conversation.witness import hints

                    with Memory(private) as app:
                        packet = hints(app, text)
                        if packet:
                            info["context_evidence"] = packet
                return info
        pre = learn(None, r["event"])
        if pre["status"] != "pending" and not private.exists():
            if r["event"]["kind"] == "user" and not (data / "context-paused").exists():
                from sumeru.conversation.spoken import followup

                if (ix and re.match("依我的紀錄，目前的", text[ix:])) or (
                    not ix
                    and followup(text)
                    and re.search(
                        "上次我|我之前|我剛才|我有說|我說過|我交代|我原本|我叫你|我的紀錄|我剛剛|之前說",
                        text,
                    )
                ):
                    pre["context_evidence"] = dict(
                        bank="個人",
                        status="無法確認",
                        memory_check=True,
                        evidence=[],
                        context=dict(
                            判定="無法確認",
                            原因="沒有可核對的個人庫原件，未證實使用者說過什麼或已執行",
                        ),
                    )
            return pre
        with Memory(private) as app:
            from sumeru.conversation.focus import indices

            indices(app.store)
            if pre["status"] == "pending":
                pre = learn(app, r["event"])
            if r["event"]["kind"] == "user" and not (data / "context-paused").exists():
                from .passage import lookup

                evidence = lookup(app, r["event"]) or contextual(app, r["event"])
                if not evidence:
                    from sumeru.conversation.witness import consult

                    evidence = consult(app, r["event"]["text"])
                if not evidence:
                    from sumeru.conversation.spoken import remember

                    evidence = remember(app, r["event"])
                if evidence:
                    pre["context_evidence"] = evidence
            return pre
    q = r.get("question", "")
    simple = task(q)
    if simple:
        return simple
    a = r["args"]
    bank = a.pop("bank", None)
    if "個人庫" in q:
        bank = "個人"
    elif "主庫" in q:
        bank = "主庫"
    if bank == "個人" and (not private or not private.exists()):
        return dict(status="未定位個人庫", evidence=[], lookup=False, bank="個人")
    if (
        not bank
        and private
        and private.exists()
        and shared.exists()
        and any(a.get(x) for x in ("sid", "fact", "piece"))
        and a.get("project") != "舊文件庫"
    ):

        def has(path):
            with Memory(path) as app:
                m = app.store
                sid = a.get("sid") or m.one("select sid from fact where id=?", a.get("fact"))
                row = m.row("select project from source where id=?", sid)
                return bool(row and (not a.get("project") or a["project"] == row[0]))

        u, h = has(private), has(shared)
        if h and u:
            return dict(status="兩庫編號重複，請指定主庫或個人庫", evidence=[], lookup=True)
        if h:
            bank = "主庫"
    path = (
        private
        if private
        and (
            bank == "個人" or bank != "主庫" and private.exists() and a.get("project") != "舊文件庫"
        )
        else shared
    )
    if not path or not path.is_file() or path.stat().st_size < 100:
        return dict(status="記憶庫不可用", evidence=[], error="database_missing")
    anchor = a.pop("anchor_project", None)
    with Memory(path) as app:
        if anchor and a.get("project") == "舊文件庫":
            from sumeru.vault.receipts import literal

            evidence = (
                literal(app.store, "舊文件庫", a.get("subject") or "文件", anchor, a.get("known"))
                if len(anchor) >= 3
                else []
            )
            if len(anchor) < 3:
                from sumeru.vault.receipts import recall as archive

                candidates = archive(
                    app, dict(project="舊文件庫", query=a["query"], known=a.get("known"))
                )
                evidence = [e for e in candidates["evidence"] if anchor in e["quote"]]
            packet = dict(
                version="3.7.0",
                status="原文候選" if evidence else "未找到匹配片段",
                evidence=evidence,
                project="舊文件庫",
                anchor=anchor,
                evidence_count=len(evidence),
                lookup=True,
                meaning="依原題專案名稱核對文件候選，只有名稱相符不能證明交接內容。",
            )
        else:
            packet = recall(app, a.copy(), q)
    if (
        path == private
        and not bank
        and not any(a.get(x) for x in ("sid", "fact", "piece"))
        and packet["status"] == "此範圍無已收錄資料"
        and shared.is_file()
        and a.get("project")
    ):
        with Memory(shared) as app:
            if app.store.one("select 1 from source where project=? limit 1", a["project"]):
                packet = recall(app, a.copy(), q)
                path = shared
    packet["bank"] = "個人" if path == private else "主庫"
    return packet


def legacy(r):
    out = handle(r)
    if out.get("context_evidence") and r.get("event", {}).get("kind") == "user":
        from sumeru.conversation.focus import prepare

        path = Path(r["data"]) / "passive" / (r["owner"] + ".sqlite3")
        if path.is_file():
            with Memory(path) as app:
                prepare(app, r["event"], out)
    return out


def dispatch(r):
    from sumeru.conversation.continuity import operate

    data = Path(r["data"])
    user = r.get("owner")
    if r.get("route"):
        from sumeru.conversation.ledger import anonymous

        return {"root": anonymous(data, r["route"])}
    e = r.get("timeline")
    if e:
        return operate(data, user, e, r.get("manual", False))
    e = r.get("event", {})
    if e.get("kind") != "user" or (data / "passive-paused").exists():
        return legacy(r)
    import re

    from sumeru.conversation.capture import parse

    meta, _ = parse(e["text"])
    e["project"] = meta.get("project", "")
    # Fully scoped per-session capture. No import of chat logs or summary text.
    omit = bool(
        re.search(
            "別記|不要記|不必記|不用記|別存|不用存|不要存|不要收錄|不記錄|不留紀錄", e["text"]
        )
    )
    from .retention import retain

    # Preserve the existing 4.5 opt-out floor. Omission is a retention
    # decision only. Work evidence is looked up separately, without capture.
    if omit or not retain(e):
        return {"status": "omitted", "omit": True}
    try:
        ctx = operate(data, user, e)
    except Exception:
        ctx = {}
        e["_gap"] = True
    out = legacy(r)
    if e.get("_gap"):
        out["continuity_error"] = True
    if ctx:
        out["resume"] = ctx
    if out.get("project") or out.get("sid"):
        try:
            operate(
                data,
                user,
                dict(
                    e,
                    kind="scope",
                    body={k: out[k] for k in ("project", "subject", "sid") if k in out},
                ),
            )
        except Exception:
            out["continuity_error"] = True
    return out
