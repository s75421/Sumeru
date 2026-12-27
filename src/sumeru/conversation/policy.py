"""Applicability of historical specifications. Does not control the agent or its tools."""

import json
import re

from sumeru.vault.receipts import receipt

from .phrases import TRANSFORM

TYPE = r"(?<![A-Za-z0-9])(?:JSONL?|CSV|TSV|XLSX?|PDF|PNG|JPE?G|WEBP|XML|DOCX|TXT|Markdown|HTML)(?![a-zA-Z0-9])"
ACTION = r"幫忙出(?:個|份|一份)|匯(?:一|這|那)?份|匯成|要交|要一份|重新匯|給一份|做完|完成|交一份|交檔|交出|繳交|重做|一樣做|出一份|再出|再匯|照做|再做|幫忙做|請做|交付|交(?:給|效能|報表|資料|檔|上|[，。 ]|$)|檔名|再給|給一份|來份|按原規格做|沿用|維持|請產生|製成|交付|匯出|輸出|製作|生成|做成|做一|跑一|產出|導出|整理|轉換|轉成|處理|製表|完成|幫我做|再做|再跑|給我|做份|來一份|繼續做|交件|存成|另存"
INHERIT = r"前次|延用|做法|原版|上回|往例|老規格|同前|原規則|第一版|慣常|以舊|比照|既往|一如|依照|按照|依本案|依原|按原|照|沿用|上次|以往|一樣|之前|往常|先前|平常|慣例|本案|舊版|規格|合約|規約|慣用|原有|原來|既有|老樣子|如常|原本|既定|老規矩|同樣|依舊|再來|昨天|跟前|照常"
CHANGE = r"撤回|撤銷|作廢|不再適用|停止沿用|取消|失效|廢止|不再沿用|換掉|廢除|別再用|以後不用|不再用|廢棄|已停用|不再使用|廢掉|不再採用"


def declared(body):
    """Recognize explicit, complete, single-project report contracts. No inferred defaults."""
    x = re.fullmatch(
        r"\s*(?:以後|今後|往後|從今天起|正式規定|固定)(?:的)?效能報表(?:一律|都|請|固定)*(?:用|輸出|匯出|存成|輸出為|匯出為)\s*(CSV|TSV|JSONL|JSON)(?:\s+(v1))?[，。；]\s*(?:輸出)?欄名依序為\s*([^，。；]+)[，。；]對應題號、耗時毫秒、呼叫數[，。；]\s*(?:範圍為)?(只留有呼叫的列|只留沒有呼叫的列|只留呼叫數大於零的列|只留呼叫數為零的列|保留所有列|所有列)[，。；]\s*(?:按|依|排序為)?(耗時由長到短|耗時由短到長|題號由小到大|輸入順序)(?:排序)?[。！]?\s*",
        body,
        re.I,
    )
    if not x:
        return
    cols = [v.strip() for v in re.split("[、,]", x[3])]
    if (
        len(cols) != 3
        or len(set(cols)) != 3
        or not all(re.fullmatch(r"[\w.-]{1,28}", v) for v in cols)
    ):
        return
    filt = {
        "只留有呼叫的列": "只留呼叫數大於零的列",
        "只留沒有呼叫的列": "只留呼叫數為零的列",
        "保留所有列": "所有列",
    }.get(x[4], x[4])
    return dict(
        condition="效能報表",
        method="匯出" + x[1].upper(),
        version=x[2] or "",
        items={
            "欄名": "輸出欄名依序為 " + ", ".join(cols) + "，對應題號、耗時毫秒、呼叫數。",
            "範圍": "範圍為" + filt + "。",
            "排序": "排序為" + x[5] + "。",
        },
    )


def literal_request(q):
    return re.fullmatch(
        r"(?:【[^】\n]+】)?\s*(?:請)?(?:將|把)「([^「」]{1,2048})」(?:逐字|原樣|一字不改地)(?:寫入|存到|存成)\s*([^，。\n]+?)(?:[，。]不要加換行)?[。]?\s*",
        q,
    )


def withdrawal(body):
    if not re.search(CHANGE, body) or not re.search(
        "規格|規約|標準|範圍|欄名|排序|舊版|原本|舊的|慣例|驗收|規定|舊例|規則|要求", body
    ):
        return False
    if re.search(
        TRANSFORM
        + "|不要撤|不撤|沒有撤|沒撤|並未|是否|假如|如果|假設|[?？]|(?:本次|這次|這回|這批|暫時|今天)先?",
        body,
    ):
        return False
    return True


def assignment(body):
    return bool(
        re.search(ACTION, body)
        and (re.search(INHERIT, body) or re.search(TYPE, body, re.I) and re.search(r"[vV]\d", body))
        and not re.search(
            "已經|剛剛|我已|實測|跑完|沒產生|無法|剛跑|出錯|報錯|印出來|都正常|結果是|觀測|測試結果|驗收結果|剛才|失敗|出錯|發生|回報如下|決定|正式改|更正為|確認為|請記|今後|以後|往後|撤回|作廢",
            body,
        )
    )


def compatible(q):
    if not assignment(q):
        return False
    if re.search(
        r"(?:不要|先別|千萬別|別再|不用|不必|不需|暫停|禁止|勿|取消|先不|別)(?:再|幫忙|幫我|幫|替|為|把|將)?[^，。！？]{0,24}(?:匯一份|匯出|出個|出一份|交付|交件|製作|輸出|產生|生成|做一份)|擱置|不要參考|不採用|不要參照|取消篩選|不照|不用原|不含上次|暫不|這次不用|未核定|零.{0,8}(?:也要|(?<!不要)保留|(?<!不要)納入|(?<!不要)放進|也留)|不論.{0,12}(?:都要|保留)|不管.{0,12}都|沒有呼叫.{0,6}(?:也|要留)|不刪|跳過舊|放棄舊",
        re.split("若沒|若無|如無|如沒有", q, 1)[0],
    ):
        return False
    if re.search(
        r"要求|這次|這回|改|例外|只|保留|另外|不再|一列|也要|唯獨|還沒|全|更換|別|先不|不要", q
    ):
        if re.search(
            r"一列都|完整原始|全量|未決|還沒定|範圍未定|全部資料|所有資料|先不交|一致再|只要一次|也要留|只列|只選|另外指定|改交|不需要沿用|不要套用|不繼承|不要依|不要根據|不再|不用前|換用|請改|改存|改做|改以|改輸出|改匯出|改採|新的範圍|與上次不同",
            re.split("若沒|若無|如無|如沒有", q, 1)[0],
        ):
            return False
    if re.search(
        TRANSFORM
        + "|"
        + CHANGE
        + r"|本案規格為|本次規格為|規格如下|本次指定|不查|不用查|不要查|無需|不參考|不使用|忽略|僅看|只看|另訂|取代|新規|這次改|不要用|即時|現場|假設|如果|示範|歷史還原|當時|截至|為什麼|怎麼|如何|有哪些|是什麼|哪一|有沒有|請問.{0,6}(?:有|上次)|是否已|能否解釋|教我|查詢|回顧|查一下|擬一|說明一下|範本|曾經|有什麼|是否曾|做過|討論|詢問|描述|舉例|先別|先不|不用做|不要做|別做|不必做|不需要做|不要匯|不必匯|請勿|不沿用|不照|別照|不要照|不用照|免用|不按|不要沿用|先不要|不套用|不用舊|不用上次|別用|不同於|其他專案|別案|另一個案|其他案|另案|另開|別的案|跨案|比較兩|改用|改成|改為|(?<!資料)換成|捨棄|例外|強制保留|全數保留|保留全部|全部保留|全都保留|所有列都|每列都|每一列|不篩|不過濾|只保留|只留|只取|只要.{0,6}列|不排除|不管.{0,8}保留|零也|零的也|零次也|含零|保留.{0,8}為零|全部列|照原樣|以這次為準|另有要求|重新定義|不依|暫停",
        re.split("若沒|若無|如無|如沒有", q, 1)[0],
    ):
        return False
    if re.search(r"[?？]", q) and not re.search(
        r"幫我|麻煩|能否|能不能|可以|請.{0,80}(?:好嗎|行嗎)|好嗎|一下嗎|一份嗎", q
    ):
        return False
    if re.search(r"\d{4}[-/年]\d{1,2}[-/月]", q):
        return False
    return True


def scope(m, p, s, known=2**63 - 1):
    if s:
        return (
            s
            if m.one(
                "select 1 from source where project=? and subject=? and seen<=? limit 1",
                p,
                s,
                known,
            )
            else None
        )
    first = m.one(
        "select subject from source where project=? and seen<=? order by subject limit 1", p, known
    )
    if first and not m.one(
        "select 1 from source where project=? and subject>? and seen<=? limit 1", p, first, known
    ):
        return first


def via(m, index):
    return (
        "source indexed by " + index
        if m.one("select 1 from sqlite_master where type='index' and name=?", index)
        else "source"
    )


def revoked(m, p, s, k=2**63 - 1, condition=None):
    for i, t in m.db.execute(
        f"""select id,seen from {via(m, "s36_person")} where project=? and subject=? and kind='user' and seen<=?
        and json_extract(meta,'$.supersede_specs')=1 and (select active from visibility where sid=source.id and tx<=? order by tx desc limit 1)=1 order by seen desc""",
        (p, s, k, k),
    ):
        src = m.source(i)
        criteria = json.loads(src["meta"]).get("withdraws")
        if criteria is None:
            quote = m.decode(src)[1]
            criteria = [a for a in ("效能報表", "版本稽核") if a in quote]
        if not condition or not criteria or condition in criteria:
            return t
    return 0


def contextual(app, event):
    from .capture import parse

    m = app.store
    q = event["text"]
    meta, off = parse(q)
    p = meta.get("project")
    body = q[off:]
    if not re.search(ACTION, body) and not re.search(TYPE, body, re.I):
        return
    if not q.startswith(("【", "[")):
        hits = []
        if len(q) > 720:
            return
        choices = {
            q[i:j]
            for j in range(2, len(q) + 1)
            if j == len(q)
            or re.match(
                "專案|計畫|案卷|這|的|案|先前|之前|以前|上次|昨天|效能報表|版本稽核|匯|輸出|要交|那份|那邊|既有|原本|這份|那個|沿用|依照|交付|[，。 」』、]",
                q[j:],
            )
            for i in range(max(0, j - 64), j - 1)
        }
        if not choices or len(choices) > 4096:
            return
        for (name,) in m.db.execute(
            "select value from json_each(?) as t where exists(select 1 from source where project=t.value)",
            (json.dumps(sorted(choices), ensure_ascii=False),),
        ):
            if name in ("一般", "舊文件庫") or len(name) < 2:
                continue
            for loc in re.finditer(re.escape(name), q):
                tail = q[loc.end() :]
                if re.match(
                    r"專案|計畫|案卷|這|的|案[，。]|先前|之前|以前|上次|昨天|效能報表|版本稽核|匯(?:一|這|那)?份|匯出|輸出|要交|那份|那邊|既有|原本|這份|那個|沿用|依照|交付|[，。 」』、]|$",
                    tail,
                ):
                    hits.append(name)
        if len(set(hits)) == 1:
            p = hits[0]
        if len(set(hits)) > 1:
            return
    body = re.sub(r"別拿別案的做法|不要改用\s*[a-zA-Z]+[，,]", "", body)
    # Preserve a restated scope only if it agrees with the actual historical rule below.
    same = re.search(
        r"(?:照舊|一樣|仍然|繼續)(只留有呼叫的列|只留呼叫數大於零的列)|沒發生呼叫的列照舊略過", body
    )
    if same:
        body = body.replace(same[0], "照舊")
    if not p or p == "一般" or not compatible(body) or len(re.findall("【", q)) > 1:
        return
    if len(body) > 1800:
        return
    # Check indexed candidate names in this request, not the whole project catalogue.
    if re.search("改按|同時照|套用.+案|參照其他|連同.+案|沿用別", body):
        return
    for candidate in re.finditer(
        r"([\w\u3400-\u9fff]{2,40}?)(?:案的|專案|案卷|案規格|案慣例|的規約)", body
    ):
        atom = candidate[1]
        if any(
            atom[j:] != p and m.one("select 1 from source where project=? limit 1", atom[j:])
            for j in range(len(atom) - 1)
        ):
            return
    if q.startswith(("【", "[")) and re.search(
        r"【|\[|別案的規格|換到.+案|改照|本次明示|這次請用|這回請用", body
    ):
        return
    s = scope(m, p, meta.get("subject"))
    if not s:
        return
    kinds = [z for z in ("效能報表", "版本稽核") if z in body]
    if len(kinds) > 1:
        return
    cut = revoked(m, p, s, condition=kinds[0] if kinds else None)
    versions = {v.lower() for v in re.findall(r"(?<![a-zA-Z0-9])v\d+(?:\.\d+)*", body, re.I)}
    text = re.split(r"若沒|若無|如無|如沒有", body, 1)[0]
    formats = list(re.finditer(TYPE, text, re.I))
    targets = {
        z[0].upper()
        for z in formats
        if not re.search(r"(?:輸入|來源|讀取|讀入|讀|原始|本批|原本|將|把)\s*$", text[: z.start()])
    }
    if re.search("Excel|活頁簿", text, re.I):
        targets.add("XLSX")
    contract = m.row(
        f"select id,seen,meta from {via(m, 's36_person')} where kind='user' and project=? and subject=? and seen>? and json_extract(meta,'$.declared.items') is not null and (select active from visibility where sid=source.id order by tx desc limit 1)=1 order by seen desc,id desc limit 1",
        p,
        s,
        cut,
    )
    grouped = {}
    warnings = {}
    checks = set()
    if contract:
        cid, stamp, meta0 = contract
        o = json.loads(meta0)["declared"]
        cond = o["condition"]
        ver = o["version"]
        method = o["method"]
        m.decode(m.source(cid))
        if cond in body:
            cut = stamp
            if versions and versions != {ver.lower()}:
                return
            if targets and targets != {method[2:]}:
                return
            grouped[cond, ver, "使用者明示", method] = {
                k: (v, cid, k, "使用者明示") for k, v in o["items"].items()
            }
    for sid, raw in m.db.execute(
        f"""select id,meta from {via(m, "s36_criteria")} where project=? and subject=? and kind='tool' and seen>? and json_extract(meta,'$.observation.criterion') is not null
        and (select active from visibility where sid=source.id order by tx desc limit 1)=1 order by seen desc,id desc""",
        (p, s, cut),
    ):
        meta0 = json.loads(raw)
        o = meta0.get("observation") or {}
        cond = o.get("condition")
        if not cond or cond not in body:
            continue
        if meta0.get("tool") == "sumeru_objective":
            a = o.get("artifact_sha256")
            reason = o.get("reason")
            if a and a not in checks and o.get("outcome") == "驗收未通過" and reason:
                warnings.setdefault(reason.split("，")[0], set()).add((a, o.get("source_sha")))
            if a:
                checks.add(a)
            continue
        ver = o.get("version") or ""
        if versions and versions != {ver.lower()}:
            continue
        spec = o.get("criterion") or o.get("requirement") or ""
        text0 = o.get("result_text") or ""
        if not spec and re.match(
            "(?:匯入規約|驗收規格|交付要求|規格|驗收標準|規約|契約|要求)[，,：:]", text0
        ):
            spec = text0
        if not spec:
            continue
        if o.get("outcome") not in ("成功", "失敗", "通過", "未通過"):
            continue
        # Only the structured review channel supplies automatic work specifications.
        if (
            meta0.get("tool") not in ("review_artifact", "audit", "review", "judge")
            or not o.get("sample")
            or not o.get("criterion")
        ):
            continue
        rec = m.source(sid)
        if rec["actor"] not in ("", meta0["tool"]) or rec["parent"] is not None:
            continue
        if meta0.get("result_sha") and rec["actor"] != meta0["tool"]:
            continue
        met = o.get("metric")
        method = o.get("method") or ""
        if (
            o.get("truncated_fields")
            or not met
            or not method
            or not isinstance(spec, str)
            or len(spec) > 200
        ):
            return
        if o.get("criterion") and o.get("requirement") and o["criterion"] != o["requirement"]:
            return
        fmts = {v.upper() for v in re.findall(TYPE, method, re.I)}
        if targets and targets != fmts:
            return
        key = (cond, ver, meta0.get("tool"), method)
        group = grouped.setdefault(key, {})
        name = "範圍" if met == "納入範圍" else met
        if name in group:
            if group[name][0] != spec:
                return
        else:
            group[name] = (spec, sid, met, o.get("outcome"))
    if len(grouped) != 1:
        return
    (cond, ver, tool, method), group = next(iter(grouped.items()))
    if same and not any(
        "只留有呼叫的列" in v[0] or "只留呼叫數大於零的列" in v[0] for v in group.values()
    ):
        return
    if len(group) > 12:
        return
    if tool != "使用者明示":
        roots = set()
        for _, rid, _, _ in group.values():
            row = m.source(rid)
            m.decode(row)
            roots.add(json.loads(row["meta"])["observation"]["sample"])
        if len(roots) != 1:
            return
    specs = []
    evidence = []
    for spec, sid, metric, outcome in reversed(list(group.values())):
        item = receipt(m, m.trace(sid))
        item.update(
            method=method, condition=cond, tool=tool, metric=metric, outcome=outcome, version=ver
        )
        if not any(e["sid"] == sid for e in evidence):
            evidence.append(item)
        specs.append(dict(原件=sid, 檢查項目=metric, 驗收標準=spec, 條件=cond, 版次=ver))
    packet = dict(
        來源="須彌芥個人庫的既有驗收紀錄", 專案=p, 對象=s, 交付方法=method, 驗收標準=specs
    )
    if tool == "使用者明示":
        packet["來源"] = "使用者明示的長期驗收規格"
    repeat = [dict(項目=k, 不同輸出數=len(v)) for k, v in warnings.items() if len(v) > 1]
    if repeat:
        packet["同案過去重複錯誤"] = repeat[:3]
    if cond == "版本稽核":
        fields = {z["檢查項目"]: z["驗收標準"] for z in specs}
        labels = re.fullmatch(
            r"狀態依序以 ([\w.-]+)、([\w.-]+)、([\w.-]+) 代表新增、修改、相同。",
            fields.get("狀態", ""),
        )
        scopes = {
            "只交付新增和修改，略過相同。": (0, 1),
            "只交付修改，略過新增和相同。": (1,),
            "只交付相同，略過新增和修改。": (2,),
            "只交付新增，略過相同和修改。": (0,),
        }
        include = scopes.get(fields.get("範圍"))
        if labels and include:
            plan = [
                dict(判定=k, 輸出的status值=labels[i + 1])
                for i, k in enumerate(("新增", "修改", "相同"))
                if i in include
            ]
            packet["本案交付對照"] = {
                "僅保留下列類別": plan,
                "其餘類別": "不交付",
                "依據原件": [x["原件"] for x in specs],
            }
    return dict(status="個人庫歷史驗收規格", bank="個人", evidence=evidence, context=packet)
