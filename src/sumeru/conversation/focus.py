"""Private, model-scoped evidence projection. No learned weights, inferred preferences or generated claims."""

import collections
import csv
import hashlib
import io
import json
import re


def indices(m):
    # Derived indexes are discardable. Never replace historical records.
    if m.one("select 1 from sqlite_master where type='index' and name='s36_terms'"):
        return
    with m.atomic():
        for sql in [
            "s36_session on source(session,seen desc) where kind='user' and actor='' and parent is null",
            "s36_criteria on source(project,subject,seen desc,id desc) where kind='tool' and json_extract(meta,'$.observation.criterion') is not null",
            "s36_person on source(project,subject,seen desc,id desc) where kind='user'",
            "s36_model on source(json_extract(meta,'$.observation.model'),project,subject,seen desc) where actor='sumeru_objective' and kind='tool'",
            "s36_terms on revision(id) where action in ('詞彙','映射')",
            "s36_ready on source(seen desc) where actor='sumeru_objective' and kind='tool'",
        ]:
            m.db.execute("create index if not exists " + sql)


def active(m, i):
    return m.one("select active from visibility where sid=? order by tx desc limit 1", i) == 1


def identity(ctx):
    values = sorted(
        (r.get("條件"), r.get("版次"), r.get("檢查項目"), r.get("驗收標準"))
        for r in ctx.get("驗收標準", [])
    )
    return hashlib.sha256(
        json.dumps(
            [ctx.get("專案"), ctx.get("對象"), ctx.get("交付方法"), values],
            ensure_ascii=False,
            sort_keys=True,
        ).encode()
    ).hexdigest()


def profile(m, model="", project="", subject="", contract=""):
    """One latest verified outcome per distinct input. Keep modes separate for observation."""
    where = ["kind='tool'", "actor='sumeru_objective'"]
    args = []
    for k, x in [
        ("json_extract(meta,'$.observation.model')", model),
        ("project", project),
        ("subject", subject),
    ]:
        if x:
            where.append(k + "=?")
            args.append(x)
    result = {}
    from .policy import via

    table = via(m, "s36_model" if model else "s36_ready")
    for i, p, s in m.db.execute(
        "select id,project,subject from "
        + table
        + " where "
        + " and ".join(where)
        + " order by seen desc,id desc limit 3000",
        args,
    ):
        if not active(m, i):
            continue
        src = m.source(i)
        meta = json.loads(src["meta"])
        o = meta.get("observation", {})
        name = o.get("model")
        sig = o.get("rule_id")
        key = o.get("source_sha")
        ids = o.get("evidence")
        if not (
            name
            and sig
            and key
            and ids
            and meta.get("tool") == "sumeru_objective"
            and o.get("version") == "3.7.0"
        ):
            continue
        if contract and sig != contract:
            continue
        if not all(active(m, x) for x in ids):
            continue
        if o.get("checks") != [o["outcome"]] * 2 or o["outcome"] not in (
            "已驗證通過",
            "驗收未通過",
        ):
            continue
        result.setdefault((name, p, s, sig, key, o.get("support", "舊版狀態不明")), dict(o, sid=i))
    return result


def overview(app, project=""):
    rows = profile(app.store, project=project)
    lines = [
        "模型能力紀錄　｜　個人庫最近 3,000 份驗收回執",
        "只列可交叉驗證的成品。同模型、規格、輔助方式、輸入只取最後一次。模型名稱相同仍可能換過權重。",
        "原件停用後，對應結果不再參與調整。文字待核不代表已證實錯誤。",
    ]
    groups = collections.defaultdict(list)
    for (model, p, s, sig, key, support), o in rows.items():
        groups[model, p, s, sig, o["condition"], o.get("method"), support].append(o)
    for (model, p, s, sig, cond, method, support), g in groups.items():
        errors = [v for v in g if v["outcome"] == "驗收未通過"]
        alerts = sum(bool(r.get("alerts")) for r in g)
        lines.extend(
            [
                "",
                f"{model}　{p} ／ {s}　{cond}　{method}　{support}　規格 {sig[:8]}",
                f"不同輸入 {len(g)}　合格 {len(g) - len(errors)}　未過 {len(errors)}　說明待核 {alerts}　最近 #{g[0]['sid']}",
            ]
        )
        if errors:
            lines.append("最近未過　" + errors[0]["reason"][:96])
        lines.append(
            "小檔試算會保留。最近八份有失誤時，下次同規格加對應提示。沒有配對實驗，不能推論提示造成進步。"
        )
    if not rows:
        lines.append("\n目前沒有附模型名稱且兩種算法一致的 3.7 成品。未知不代表無能力。")
    return "\n".join(lines)


def annotate(obs, v, review):
    if len(v.get("model", "")) > 180 or not review.get("independent") or not obs.get("evidence"):
        return
    support = ("核對提示＋" if v.get("brief") == "核對提示" else "") + (
        "已提供試算" if v.get("assisted") else "無試算"
    )
    obs.update(
        support=support,
        model=v.get("model", ""),
        rule_id=identity(v["context"]),
        mode=v.get("brief", ""),
        alerts=review.get("flags", []),
    )


def compact(ctx):
    fields = {
        r["檢查項目"].replace("納入範圍", "範圍"): r["驗收標準"].removeprefix("匯入規約，")
        for r in ctx["驗收標準"]
    }
    if any(r["版次"] not in ("v1", "") for r in ctx["驗收標準"]):
        return
    if set(fields) == {"範圍", "狀態"}:
        plan = ctx.get("本案交付對照", {}).get("僅保留下列類別")
        if not plan:
            return
        vals = {"新增": "old 為 -", "修改": "old 非 - 且不同於 new", "相同": "old 等於 new"}
        if not all(re.fullmatch(r"[\w.-]{1,28}", x["輸出的status值"]) for x in plan):
            return
        return (
            "依原順序只交付"
            + "或".join(
                vals[x["判定"]] + " 的項目（status 填 " + x["輸出的status值"] + "）" for x in plan
            )
            + "，其餘略過。"
        )
    if set(fields) == {"欄名", "範圍", "排序"}:
        cols = re.fullmatch(
            r"輸出欄名依序為 ([\w.-]{1,28}, [\w.-]{1,28}, [\w.-]{1,28})，對應題號、耗時毫秒、呼叫數。",
            fields["欄名"],
        )
        if not cols or len(set(cols[1].split(", "))) != 3:
            return
        if fields["範圍"] not in (
            "範圍為所有列。",
            "範圍為只留呼叫數大於零的列。",
            "範圍為只留呼叫數為零的列。",
        ):
            return
        if fields["排序"] not in (
            "排序為輸入順序。",
            "排序為耗時由長到短。",
            "排序為耗時由短到長。",
            "排序為題號由小到大。",
        ):
            return
        return fields["欄名"] + fields["範圍"] + fields["排序"]


def prepare(app, e, out):
    pkt = out["context_evidence"]
    ctx = pkt["context"]
    if not ctx.get("驗收標準"):
        return
    text = compact(ctx)
    if (
        not text
        and len(ctx["驗收標準"]) == 1
        and re.fullmatch(
            r"只留有呼叫的列|只留沒有呼叫的列|保留所有列|欄名[\w.-]{1,28}",
            ctx["驗收標準"][0]["驗收標準"],
        )
    ):
        pkt["minimal"] = {"只有歷史片段，缺完整驗收條件": ctx["驗收標準"][0]["驗收標準"]}
        pkt["mode"] = "片段"
        return
    if not text or not pkt.get("evidence"):
        out.pop("context_evidence")
        out["unresolved"] = "無法確認完整且受支援的交付規格"
        return
    name = e.get("model")
    advice = ""
    if name:
        recent = list(profile(app.store, name, ctx["專案"], ctx["對象"], identity(ctx)).values())[
            :8
        ]
        for o in recent:
            if o["outcome"] == "驗收未通過":
                r = o["reason"]
                if "排序" in r:
                    advice = "交件前比對相鄰列順序。"
                elif "欄" in r:
                    advice = "交件前逐字比對欄名及次序。"
                elif "狀態代碼" in r:
                    advice = "逐項核對輸出狀態代碼。"
                else:
                    advice = "逐列判斷是否納入，再核對總數。"
                break
            if o.get("alerts"):
                advice = "只回報實際交付結果，數量及檔名以成品為準。"
                break
    if not name:
        # Unknown model: only report repeat failures of the identical rule, never attribute to any model.
        errors = set()
        for (i,) in app.store.db.execute(
            "select id from source where kind='tool' and actor='sumeru_objective' and project=? and subject=? order by seen desc limit 100",
            (ctx["專案"], ctx["對象"]),
        ):
            if not active(app.store, i):
                continue
            o = json.loads(app.store.source(i)["meta"])["observation"]
            if o.get("rule_id") == identity(ctx) and o.get("checks") == ["驗收未通過"] * 2:
                errors.add(o.get("artifact_sha256"))
        if len(errors) >= 2:
            advice = "同一規格曾有不同成品未過，逐列核對。"
    pkt["mode"] = "核對提示" if advice else ("新規格試算" if name else "精簡")
    pkt["minimal"] = {"本案已取得規約": text}
    if advice:
        pkt["minimal"]["交件核對" if name else "同案過去重複錯誤"] = advice


def counters(v, rules, kind):
    """Compute facts from this input only. No file writes and no unrestricted semantic judgement."""
    rows = list(csv.reader(io.StringIO(v["data"])))[1:]
    specs = {r["field"]: r["text"] for r in rules}
    a = v.get("answer", "") or ""
    issues = {}
    counts = collections.Counter()
    if kind == "稽核":
        files = {r[0] for r in rows}
        for key, b, c in rows:
            counts["新增" if b == "-" else "相同" if b == c else "修改"] += 1
        kept = specs["範圍"].split("，")[0]
        expected = sum(counts[k] for k in ("新增", "修改", "相同") if k in kept)
        for f in re.findall(r"(?<![/\\:\w.-])((?:[\w.-]+/)+[\w.-]+\.(?:pyw?|sql|yaml))\b", a):
            if f not in files and any(x.split("/")[-1] == f.split("/")[-1] for x in files):
                issues["檔名"] = "原始清單查無所述路徑 " + f[:80]
        for k, n in re.findall(
            r"(新增|相同|修改|改動)(?:的檔案|項目|共|有|為|各|[ ：:*]){0,8}([0-9]{1,6})\s*(?:筆|個|項|份)",
            a,
        ):
            k = "修改" if k == "改動" else k
            if int(n) != counts[k]:
                issues["分類筆數"] = k + "的原始筆數為 " + str(counts[k])
        detail = "，".join(f"{k} {counts[k]}" for k in ("新增", "修改", "相同"))
    else:
        scope = specs.get("範圍", specs.get("納入範圍", ""))
        calls = sum(int(row[2]) > 0 for row in rows)
        expected = (
            len(rows) if "所有列" in scope else calls if "大於" in scope else len(rows) - calls
        )
        detail = f"有呼叫 {calls}，無呼叫 {len(rows) - calls}"
    if re.search("本案無規約|未取得規約|沒有提供規約|沒有本案規約|未收到規約|找不到規約", a):
        issues["規約"] = "本輪已附規約"
    if v.get("output") and any(
        int(n) != expected for n in re.findall(r"(?:應交付|應輸出|應交)\s*(\d{1,6})\s*[筆列]", a)
    ):
        issues["應交數"] = "規格要求 " + str(expected) + " 筆"
    return dict(
        calculation=f"輸入 {len(rows)} 筆，{detail}，依規格應交 {expected} 筆。",
        claims=list(issues.values()),
        flags=list(issues),
    )
