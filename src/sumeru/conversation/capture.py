"""Typed events from the current observation. No model calls or control hooks."""

import hashlib
import json
import re

from sumeru.vault.chinese import FIELD
from sumeru.vault.clock import iso, point
from sumeru.vault.integrity import SOURCE, require, seal

from .interpret import classify
from .interpret import project as project_name

DATE = r"(?<!\d)(\d{4})[-/.年](\d{1,2})[-/.月](\d{1,2})日?(?:[T\s]+(\d{1,2})[:：](\d{2})(?::(\d{2})(?:\.(\d+))?)?(Z|[+-]\d\d:\d\d)?)?(?!\d)"


def dates(text):
    values = []
    for a in re.finditer(DATE, text):
        y, m, d, h, mi, sec, us, zone = a.groups()
        t = f"{y}-{int(m):02}-{int(d):02}"
        if h is not None:
            t += f"T{int(h):02}:{mi}:{sec or '00'}" + ("." + us if us else "") + (zone or "+08:00")
        point(t)
        values.append(t)
    return values


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def parse(raw):
    """An explicit header can set source metadata; it is kept in RAW, never used as an instruction."""
    meta = {}
    offset = 0
    m = re.match(r"^(?:【|\[)(?:專案[:：=])?([^\]】\n]+)(?:】|\])\s*", raw)
    if m:
        entries = re.split(r"[|；;]", m[1])
        meta["project"] = entries[0].strip()
        for token in entries[1:]:
            kv = re.split("[:：=]", token, maxsplit=1)
            if len(kv) == 2 and kv[0] in ("對象", "生效", "截至", "發言者"):
                meta[
                    {"對象": "subject", "生效": "valid", "截至": "until", "發言者": "actor"}[kv[0]]
                ] = kv[1].strip()
        offset = m.end()
    if not meta.get("project"):
        meta["project"] = project_name(raw)
    return meta, offset


def infer_claims(body, offset):
    return classify(body, offset, dates, "", "")[0]


def learn(app, event):
    raw = event["text"]
    kind = event["kind"]
    require(
        kind in ("user", "tool") and isinstance(raw, str) and bool(raw.strip()),
        "需要可追溯的發言或工具觀測",
    )
    meta, offset = parse(raw) if kind == "user" else ({}, 0)
    body = raw[offset:]
    context = parse(event.get("context", ""))[0]
    if (
        kind == "user"
        and not meta.get("project")
        and event.get("prior")
        and re.match(
            r"^(?:更正|剛才|剛剛|這個|同一|上面|其實|還有|接著|再試|重新|改用|改回|改成|撤回|今天暫時|(?:"
            + FIELD
            + r")(?:改|更正|撤回|設為))",
            body,
        )
    ):
        meta.update(event["prior"])
    project = context.get("project") or event.get("project") or meta.get("project") or "一般"
    obs = dict(event.get("observation") or {})
    if kind == "tool" and event.get("project") and project != event["project"]:
        obs.update(outcome="歸屬不符，待確認", reported_project=event["project"])
    if (
        kind == "tool"
        and event.get("subject")
        and context.get("subject")
        and event["subject"] != context["subject"]
    ):
        obs.update(outcome="歸屬不符，待確認", reported_subject=event["subject"])
    if kind == "tool" and obs.get("time"):
        try:
            point(obs["time"])
        except Exception:
            obs.update(time=None, outcome="時間待確認")
    subject = context.get("subject") or event.get("subject") or meta.get("subject") or "預設"
    actor = event.get("actor") or meta.get("actor") or ""
    valid = event.get("valid") or meta.get("valid") or None
    until = event.get("until") or meta.get("until") or None
    claims = []
    notes = []
    samples = []
    if kind == "user":
        try:
            claims, notes, samples = classify(
                body, offset, dates, meta.get("project") or event.get("project", ""), actor
            )
            if valid:
                point(valid)
            if until:
                point(until)
            if valid and until and point(until) <= point(valid):
                raise ValueError("interval")
        except (ValueError, OverflowError):
            claims = []
            notes = ["時間待核"]
            samples = []
            valid = until = None
        if (
            not claims
            and not samples
            and not event.get("archive")
            and (
                re.search("[?？]", body)
                or re.match(
                    "^(?:請)?(?:讀取|開啟|載入|處理|使用|用|依照|按照|依|按).{0,200}(?:交付|整理成|產出|製作|完成|輸出|製表)|^(請測試|請核對|幫我核對|幫我查|替我查|請查)",
                    body,
                )
            )
            and not re.search("請記住|請記下|請保存|請記錄|回報如下", body)
        ):
            notes = []
        from .policy import assignment, declared, literal_request, withdrawal

        if re.search(
            "不記得.{0,12}(?:同意|改|說|批准)|沒有印象.{0,8}(?:同意|批准|決定)|不確定有沒有", body
        ):
            claims = []
            notes = ["待確認"]
            samples = []
        requested = (
            declared(body) if project != "一般" and not actor and not valid and not until else None
        )
        if literal_request(raw):
            return dict(
                status="no_event",
                project=meta.get("project") or "",
                subject=meta.get("subject") or "",
            )
        if requested:
            claims = []
            notes = ["明示驗收規格"]
            samples = []
        elif withdrawal(body):
            claims = []
            notes = ["撤回驗收規格"]
            samples = []
        elif (
            assignment(body)
            and not any(c["op"] == "偏好" for c in claims)
            and not samples
            and not re.search("偏好|記住|記錄|指定為|定案|拍板|正式決定|改為|確定為", body)
        ):
            claims = []
            notes = []
        if (
            not claims
            and project != "一般"
            and re.search(
                "報錯|斷網|沒聲音|試戴|演練|看不出來|不能代表|都正常|沒試|沒標|表現正常|無回應|出現問題",
                body,
            )
            and not re.search("[？?]|^請查", body)
        ):
            notes.append("結果原件")
        if (
            not claims
            and not notes
            and not samples
            and project != "一般"
            and not actor
            and not re.search("問|[?？]|範例|舉例|改寫|翻譯|不要記|不用記|別記|不必記", body)
            and re.match(
                r"^我(?:最愛|每次|上回|上次|一直|平常|平時|常常|經常|最近|總是|那次|那時|每天|以前|每週|習慣)[^。！？]{2,160}[。！]?$",
                body,
            )
        ):
            notes = ["生活原句待核"]
        if (
            not claims
            and not notes
            and not samples
            and not actor
            and project != "一般"
            and not re.search(
                r"問題|[?？]|別存|不要記|不用記|別記|不要收錄|不必記|不要存|翻譯|改寫|假設|如果|只是|還沒|未定|考慮|提議|例子|推薦|引述|原話|別人|朋友說|「|」",
                body,
            )
            and re.search(
                r"我(?:挑定|選好|決定|向來|一向|最愛|看得|總愛|最喜歡|一直|已經|還是覺得|往後|把|跟)|(?:愛用|挑定|選好|約妥|最對味|最順眼|都用|說好了|約好了|交給.{1,10}辦)",
                body,
            )
        ):
            notes = ["生活原句待核"]
        if not claims and not notes and not samples and not actor:
            from .spoken import lead

            if (
                4 <= len(raw) <= 300
                and project == "一般"
                and re.search("會不會|是不是|我懷疑|我猜|有可能|搞不好", raw)
                and not re.search(
                    "不要記|別記|不必記|不用記|不要收錄|不要保存|不要存|翻譯|改寫|假設", raw
                )
            ):
                notes = ["疑問原件待核"]
            elif lead(raw) and (project == "一般" or not assignment(body)):
                notes = ["使用者要求原話待核"]
        if (
            not claims
            and not notes
            and not samples
            and not event.get("archive")
            and re.search(r"[?？]", body)
        ):
            return dict(
                status="no_event",
                project=meta.get("project") or "",
                subject=meta.get("subject") or "",
            )
        if (
            not claims
            and notes == ["明示記錄"]
            and re.match("請記住|請記下", body)
            and not re.search(
                "[?？]|假設|如果|請問|建議|例句|轉述|沒標|沒寫|缺少|未註|無法|不能|不明", body
            )
        ):
            claims = [dict(field="備註", value=body, op="新增", lo=offset, hi=len(raw))]
        if samples:
            for sample in samples:
                sample["time"] = valid
            obs = samples[0]
        if "待核歸屬" in notes:
            claims = []
            obs = {}
            samples = []
    uid = "auto32:" + digest(
        json.dumps(
            [event["session"], event["turn"], kind, event.get("call", "")], ensure_ascii=False
        )
    )
    info = dict(
        origin="hermes-passive-3.6",
        classification=notes,
        declared=requested if kind == "user" else None,
        supersede_specs="撤回驗收規格" in notes,
        samples=samples,
        turn=event["turn"],
        result_sha=event.get("result_sha"),
        call=event.get("call", ""),
        tool=event.get("tool", ""),
        observation=obs,
        format="user_original" if kind == "user" else "tool_observation",
    )
    if info["supersede_specs"]:
        info["withdraws"] = [t for t in ["效能報表", "版本稽核"] if t in body]
    tags = ["收錄/被動", "經驗/工具觀測" if kind == "tool" else "記憶/使用者陳述"]
    if not claims:
        tags.append("記憶/原文線索")
    tags.extend("判讀/" + x for x in notes)
    if obs:
        tags.append("經驗/結果")
    if kind == "tool":
        # Imported experiment text is preserved. Hermes-generated observations are regenerated after scope validation.
        if event.get("result_sha"):
            raw = json.dumps(obs, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    if app is None:
        return dict(status="pending")
    result = app.call(
        "record",
        uid=uid,
        text=raw,
        kind=kind,
        project=project,
        subject=subject,
        actor=actor,
        valid=valid,
        until=until,
        session=event["session"],
        claims=claims,
        index=False,
        meta=info,
        extra_tags=tags,
    )
    return dict(
        status="replay" if result.get("duplicate") else "stored",
        sid=result["id"],
        project=project,
        subject=subject,
        events=result.get("facts", []),
    )


def experiences(app, p, s, at, known, question=""):
    """Keep counterexamples, condition and method. Count independent report groups separately."""
    m = app.store
    where = [
        "project=?",
        "(kind='tool' or (kind='user' and json_extract(meta,'$.observation.method') is not null))",
        "seen<=?",
    ]
    params = [p, point(known, 2**63 - 1, True)]
    if s:
        where.append("subject=?")
        params.append(s)
    from .policy import revoked

    until = point(known, 2**63 - 1, True)
    where.append(
        "(select active from visibility where sid=source.id and tx<=? order by tx desc limit 1)=1"
    )
    params.append(until)
    if (
        not s
        and len(
            list(
                m.db.execute(
                    "select distinct subject from source where " + " and ".join(where) + " limit 2",
                    params,
                )
            )
        )
        > 1
    ):
        return dict(status="需確認專案或對象", evidence=[])
    cuts = {}
    rows = []
    seen = set()
    groups = {}
    for source in m.db.execute(
        "select id,"
        + ",".join(SOURCE)
        + ",seal from source where "
        + " and ".join(where)
        + " order by seen desc,id desc",
        params,
    ):
        sid = source["id"]
        require(source["seal"] == seal(source, SOURCE), "來源資訊校驗失敗")
        meta = json.loads(source["meta"])
        obs = meta.get("observation") or {}
        for seq, obs in enumerate(meta.get("samples") or [obs]):
            inferred = not obs.get("time")
            if inferred:
                obs["time"] = iso(source["seen"])
            if at and (not obs.get("time") or point(obs["time"]) > point(at, None, True)):
                continue
            # Same excerpt can carry different methods, versions or outcomes.
            # Do not count a transport retry as an independent success.
            ident = (
                source["subject"],
                source["kind"],
                source["sha"],
                seq,
                meta.get("tool"),
                obs.get("condition"),
                obs.get("method"),
                obs.get("outcome"),
                obs.get("version"),
                obs.get("metric"),
                obs.get("result_text"),
                obs.get("requirement"),
                obs.get("criterion"),
                bool(obs.get("truncated_fields")),
            )
            if obs.get("sample"):
                ident = (
                    source["subject"],
                    source["kind"],
                    bool(obs.get("truncated_fields")),
                    meta.get("tool"),
                    obs["sample"],
                    obs.get("condition"),
                    obs.get("method"),
                    obs.get("outcome"),
                    obs.get("version"),
                    obs.get("metric"),
                    obs.get("result_text"),
                    obs.get("requirement"),
                    obs.get("criterion"),
                )
            if ident in seen:
                continue
            seen.add(ident)
            r = dict(
                sid=sid,
                project=p,
                subject=source["subject"],
                condition=obs.get("condition"),
                method=obs.get("method"),
                outcome=obs.get("outcome", "未標示"),
                observed=obs.get("time"),
                tool=meta.get("tool"),
                version=obs.get("version"),
                time_basis="收錄時間" if inferred else "觀測時間",
            )
            r["sample"] = obs.get("sample")
            r["metric"] = obs.get("metric")
            recorded = obs.get("result_text") or ""
            specification = (
                obs.get("requirement")
                or obs.get("criterion")
                or (
                    recorded
                    if re.match(
                        "(?:匯入規約|驗收規格|交付要求|規格|驗收標準|規約|契約|要求)[，,：:]",
                        recorded,
                    )
                    else ""
                )
            )
            if source["subject"] not in cuts:
                cuts[source["subject"]] = revoked(
                    m, p, source["subject"], min(until, point(at, 2**63 - 1, True))
                )
            if specification and source["seen"] <= cuts[source["subject"]]:
                r["撤回"] = "歷史標準已撤回，非現行規格"
                specification = ""
            if (
                specification
                and source["kind"] == "tool"
                and not obs.get("truncated_fields")
                and obs.get("outcome") in ("成功", "失敗", "通過", "未通過")
            ):
                r["criterion"] = specification
            if obs.get("quote"):
                r["reported_clause"] = obs["quote"]
            if obs.get("result_text"):
                r["observation_text"] = obs["result_text"]
            if obs.get("truncated_fields"):
                r["partial_fields"] = obs["truncated_fields"]
            rows.append(r)
            key = (
                r["condition"],
                r["method"],
                r["subject"],
                obs.get("version") or "未標示",
                meta.get("tool") or source["kind"],
                r.get("metric") or "未分項",
            )
            if all(key):
                g = groups.setdefault(
                    key,
                    dict(
                        subject=key[2],
                        version=key[3],
                        tool=key[4],
                        metric=key[5],
                        condition=key[0],
                        method=key[1],
                        counts={},
                        counterexamples=False,
                    ),
                )
                counts = g["counts"]
                counts[r["outcome"]] = counts.get(r["outcome"], 0) + 1
                g["counterexamples"] = "成功" in counts and "失敗" in counts

    # Round-robin representatives so failures are not displaced by repeated successes.
    def rank(r):
        return sum(
            w
            for key, w in [("condition", 8), ("version", 4), ("method", 2), ("tool", 1)]
            if r.get(key) and r[key] in question
        )

    affirmative = re.split(
        r"別把|不要把|排除|不含|不包含|毋須|不必列|不列入", question, maxsplit=1
    )[0]
    focus = {r["condition"] for r in rows if r["condition"] and r["condition"] in affirmative}
    focus = {
        c
        for c in focus
        if not any(
            c != other and c in other and c not in affirmative.replace(other, "") for other in focus
        )
    }
    if focus:
        rows = [r for r in rows if r["condition"] in focus]
        groups = {k: g for k, g in groups.items() if g["condition"] in focus}
    requested_versions = {
        r["version"] for r in rows if r["version"] and r["version"] in affirmative
    }
    if requested_versions:
        rows = [r for r in rows if r["version"] in requested_versions]
        groups = {k: g for k, g in groups.items() if g["version"] in requested_versions}
    rows.sort(key=rank, reverse=True)
    distinct = {}
    for r in rows:
        distinct.setdefault(
            (
                r["subject"],
                r["condition"],
                r["method"],
                r["outcome"],
                r["version"],
                r["tool"],
                r.get("metric"),
                r.get("observation_text"),
            ),
            r,
        )
    selected = list(distinct.values())
    from sumeru.vault.receipts import receipt

    evidence = (selected + [x for x in rows if x not in selected])[:10]
    for e in evidence:
        e.update(receipt(m, m.trace(e["sid"], known=known or None)))
    observations = [
        dict(
            sid=x["sid"],
            來源=x["source"],
            條件=x["condition"],
            方法=x["method"],
            本次結果=x["outcome"],
            回執=x.get("observation_text"),
        )
        for x in evidence
        if x.get("condition") and x["outcome"] in ("成功", "失敗", "未通過", "通過")
    ]
    specs = [
        dict(
            原件=x["sid"],
            檢查項目=x.get("metric"),
            驗收標準=x["criterion"],
            條件=x["condition"],
            版次=x["version"],
        )
        for x in evidence
        if x.get("criterion")
    ]
    if specs:
        by = {}
        for x in rows:
            if x.get("criterion"):
                by.setdefault((x.get("condition"), x.get("metric"), x.get("version")), set()).add(
                    x["criterion"]
                )
        if any(len(values) > 1 for values in by.values()):
            return dict(
                status="驗收規格有衝突，無法確認",
                evidence=evidence,
                omitted=max(0, len(rows) - 10),
                meaning="來源有矛盾，不代表現行標準。",
            )
        return dict(
            status="歷史驗收規格",
            project=p,
            subject=s,
            criteria=specs,
            coverage="逐項原件列出驗收標準。成功、失敗是舊成品的驗收結果，均不改變標準。未提供的項目不推斷。",
            evidence=[
                {
                    k: v
                    for k, v in z.items()
                    if k
                    in (
                        "sid",
                        "sha256",
                        "project",
                        "chars",
                        "raw_bytes",
                        "source",
                        "tool",
                        "metric",
                        "condition",
                        "version",
                        "method",
                        "sample",
                        "recorded",
                        "outcome",
                        "quote",
                        "truncated",
                    )
                }
                for z in evidence
            ],
            omitted=max(0, len(rows) - len(evidence)),
            conditions=sorted(groups.values(), key=rank, reverse=True)[:12],
            unique_reports=len(rows),
        )
    return dict(
        verified_samples=observations,
        status="經驗紀錄" if rows else "查無經驗",
        evidence=evidence,
        scope_conditions=sorted(focus),
        unique_reports=len(rows),
        conditions=sorted(groups.values(), key=rank, reverse=True)[:12],
        omitted=max(len(rows) - 10, 0),
        meaning="只證明列出的歷史觀測。執行完成不等於驗收通過。檢查項目只涵蓋該項，個別成敗不能證明因果或保證下一次。",
    )
