"""Evidence adapter with explicit scope and original clock reconciliation."""

import json
import re

from sumeru.vault.chinese import FIELD, canonical
from sumeru.vault.clock import point
from sumeru.vault.receipts import recall as base
from sumeru.vault.receipts import receipt

from .capture import dates, experiences

VERSION = "3.7.0"


def clock(text):
    from .capture import DATE

    def cn(m):
        vals = "零一二三四五六七八九"
        a, b, c = m.groups()
        if b.isdigit():
            h = int(b)
        elif b.startswith("十"):
            h = 10 + (vals.index(b[1]) if len(b) > 1 else 0)
        else:
            h = vals.index(b.replace("兩", "二"))
        if a in ("下午", "晚上", "中午") and h < 12:
            h += 12
        if a in ("上午", "凌晨") and h == 12:
            h = 0
        return f" {h:02}:" + ("30" if c == "半" else (c or "00").zfill(2))

    t = re.sub(r"\s*([年月日])\s*", lambda m: m[1] + " " if m[1] == "日" else m[1], text)
    t = re.sub(
        r"(上午|凌晨|下午|晚上|中午)?([一二三四五六七八九兩]|十[一二]?|\d{1,2})點(半|\d\d?)?分?",
        cn,
        t,
    )
    t = re.sub(
        r"(\d:\d\d(?::\d\d)?)\s*[(（]?(?:UTC|GMT)\s*([+-]\d\d:\d\d)?[)）]?",
        lambda m: m[1] + (m[2] or "Z"),
        t,
    )
    matches = list(re.finditer(DATE, t))
    ds = []
    for i, m in enumerate(matches):
        date = dates(m[0])[0]
        if (
            re.search(r"\bUTC\b", t)
            and not re.search(r"UTC[+-]|台灣|臺灣|台北|[+-]\d\d:\d\d", t)
            and date.endswith("+08:00")
        ):
            date = date[:-6] + "Z"
        ds.append(date)
        rest = t[m.end() : matches[i + 1].start() if i + 1 < len(matches) else None]
        for x in re.finditer(r"(?<![\d+-])(\d\d?[:：]\d\d(?::\d\d)?(?:Z|[+-]\d\d:\d\d)?)", rest):
            ds.append(
                dates(
                    date[:10]
                    + "T"
                    + x[1]
                    + ("Z" if date.endswith("Z") and not x[1].endswith("Z") else "")
                )[0]
            )
    return list(dict.fromkeys(ds))


def bound_scope(question, p, s, names):
    explicit = re.search(r"(?:專案|項目|工作區)[：:=]\s*([^，。？！、\s|】]+)", question)
    if explicit:
        return explicit[1], s
    hits = set()
    for n in sorted(names, key=len, reverse=True):
        if n in ("一般", "舊文件庫") or n not in question:
            continue
        for x in re.finditer(re.escape(n), question):
            tail = question[x.end() :]
            if any(z.startswith(n) and question.startswith(z, x.start()) for z in names if z != n):
                continue
            suffix = re.match(
                r"((?:[東西南北中]+|[一二三四五六七八九十\d]+期|分支|支線|新版|測試版|[a-zA-Z0-9_-]+))(?=的|專案|案|紀錄|記錄|[，。？\s」]|$)",
                tail,
            )
            if suffix:
                hits.add(n + suffix[1])
                continue
            if re.match(r"[\w.-]{1,8}(?:專案|計畫)", tail) and not tail.startswith(
                ("的", "專案", "案卷")
            ):
                continue
            hits.add(n)
    if len(hits) == 1:
        name = next(iter(hits))
        if (
            not p
            or p not in question
            or name.startswith(p)
            or p in (name + "專案", name + "計畫", name + "案卷", name + "案")
        ):
            if s == name and name not in names.get(name, set()):
                s = ""
            p = name
    return p, s


def task(q):
    hit = re.search(
        r"(?:過去|先前|原本|之前|原值|舊值|原先|以前|原來)\s*[=：:為是]?\s*([^、，,；」\n]+)[、，,；]\s*(?:現在|目前|如今|新值|現值|後來)\s*[=：:為是]?\s*([^、，,；」\n]+)",
        q,
    )
    if re.search("並查|另外|再查|順便|同時|還要|以及|核對紀錄|實測", q):
        return None
    if (
        hit
        and re.search("單看|單就|僅看|僅按|光看|只看|只按|只比較這兩個值|題面|字面", q)
        and re.search("一致|相同|相等|一樣|不同", q)
    ):
        x, y = [v.strip() for v in hit.groups()]
        proof = []
        for i, v, label in [(1, x, "較早"), (2, y, "較晚")]:
            start = hit.start(i) + len(hit[i]) - len(hit[i].lstrip())
            proof.append(
                dict(label=label, chars=[start, start + len(v)], value=q[start : start + len(v)])
            )
        return dict(
            version=VERSION,
            status="題面逐字比對完成",
            source="本次使用者原句",
            quote=hit[0],
            literal_values=proof,
            equal=x == y,
            conclusion=f"「{x}」和「{y}」字面" + ("一致" if x == y else "不同"),
            evidence=[],
            lookup=False,
            meaning="原句中時間標記之後的文字即兩個待比對的值，以上按字元位置擷取。此比對不需外部原件。",
        )


def resolve(a, question):
    args = dict(a)
    q = args.get("query") or ""
    known = args.get("known")
    t = question or q
    ds = clock(t)
    if known and len(ds) > 1:
        ds = [x for x in ds if point(x, None, True) != point(known, None, True)]
    if ds and not re.search(r"收錄|當時知道|已知|登錄時間", t):
        v = args.get("valid") or ""
        possible = [
            x
            for x in ds
            if not v or x[:10] == v[:10] or point(x, None, True) == point(v, None, True)
        ]
        if not question and len(ds) > 1:
            return None
        if len(ds) == 1 and not possible and question:
            possible = ds
        if len(possible) > 1 and v:
            possible = [x for x in possible if point(x, None, True) == point(v, None, True)]
        if len(possible) != 1:
            return None
        val = possible[0]
        if (
            len(val) > 10
            or not v
            or v[:10] != val[:10]
            or re.search("各日結束|日終|當天結束|日結束", t)
        ):
            args["valid"] = val
        if len(ds) > 1 and args.get("field"):
            args.pop("query", None)
    return args


def recall(app, a, question="", single=False):
    if (
        question
        and not single
        and not a.get("known")
        and not a.get("sid")
        and not re.search("收錄|當時知道|已知|登錄時間", question)
    ):
        moments = clock(question)
        field_hits = {canonical(x) for x in re.findall(FIELD, question)}
        if (
            len(field_hits) == 1
            and len(moments) > 1
            and not a.get("field")
            and not re.search("原文|逐字|含這個字|樣本|方法|測試結果", question)
        ):
            a = dict(a, field=next(iter(field_hits)))
        if 1 < len(moments) <= 8 and (
            not a.get("valid") or len(a["valid"]) == 10 or len(set(x[:10] for x in moments)) == 1
        ):
            parts = [recall(app, dict(a, valid=t), question, True) for t in moments]
            rows = []
            summary = []
            for t, res in zip(moments, parts):
                entries = res.get("evidence", [])
                rows.extend(dict(e, as_of=t) for e in entries)
                summary.append(
                    dict(
                        as_of=t,
                        actual=res.get("valid_at"),
                        status=res["status"],
                        values=[
                            dict(sid=z["sid"], value=z.get("value"), state=z.get("state"))
                            for z in entries
                            if z.get("state") in ("有效", "衝突")
                        ],
                    )
                )
            return dict(
                version=VERSION,
                status="分時查詢",
                timeline=summary,
                lookup=True,
                evidence=rows,
                evidence_count=len(rows),
                meaning="各時點獨立還原，不同時點不可互相代入。",
            )
    a = resolve(a, question)
    if a is None:
        return dict(version=VERSION, status="日期不一致，請分次指定生效日或已知日", evidence=[])
    m = app.store
    t = question + " " + str(a.get("query") or "")
    k = point(a.get("known"), 2**63 - 1, True)
    p = a.get("project") or ""
    s = a.get("subject") or ""
    names = {}
    for n, u in m.db.execute("select distinct project,subject from source where seen<=?", (k,)):
        names.setdefault(n, set()).add(u)
    if question:
        p, s = bound_scope(question, p, s, names)
        if p:
            a.update(project=p, subject=s)
        if p and p not in names and ("專案：" + p in question or "專案:" + p in question):
            return dict(
                version=VERSION,
                status="此範圍無已收錄資料",
                evidence=[],
                project=p,
                lookup=True,
                final_for_scope=True,
                evidence_count=0,
            )
    if not p and "一般" in names and re.search("我的偏好|我偏好|我的要求|之前我說|我的習慣", t):
        p = a["project"] = "一般"
    field = a.get("field", "") or ""
    if field and not a.get("sid"):
        fields = {canonical(x) for x in re.findall(FIELD, field)}
        if len(fields) == 1:
            a["field"] = next(iter(fields))
    obs = False
    if p and p in names and not any(a.get(n) for n in ("sid", "fact", "piece")):
        obs = m.one(
            "select 1 from source where (kind='tool' or json_extract(meta,'$.observation.method') is not null) and project=? and seen<=? limit 1",
            p,
            k,
        )
    if (
        obs
        and field
        and m.one(
            "select 1 from fact f join source s on s.id=f.sid where s.project=? and f.field=? and s.seen<=? limit 1",
            p,
            a["field"],
            k,
        )
    ):
        obs = False
    if obs and (
        re.search(
            "經驗|慣例|規約|匯出|交付格式|驗收|測試|實測|試過|試驗|樣本|方法|成功|失敗|觀測|耗時|條件|錯誤|驗收|最快|較快|怎麼做|做法|策略",
            t + field,
        )
        or not m.one(
            "select 1 from source where project=? and kind<>? and seen<=? limit 1", p, "tool", k
        )
    ):
        packet = experiences(app, p, s, a.get("valid"), a.get("known"), question or t)
        packet.update(project=p, subject=s)
    else:
        if p and not a.get("sid") and re.search("原文|原句|含這個字|提過|字樣|原話", t):
            # An exact token in the question is stronger than an inferred field for verbatim verification.
            terms = re.findall(r"[A-Za-z][\w.-]*", t, re.ASCII)
            for term in sorted(set(terms), key=len, reverse=True):
                from sumeru.vault.receipts import literal

                if literal(m, p, s or "預設", term, a.get("known")):
                    a.pop("field", None)
                    a["query"] = term
                    break
        packet = base(app, a)
        if packet.get("valid_at"):
            packet["claim_scope"] = "僅代表 " + packet["valid_at"] + " 的記載，非現場實測。"
    # Unstructured reports are attributed leads. Never mix these with effective state or other parties.
    if (
        p in names
        and p not in ("一般", "舊文件庫")
        and (s in names[p] or not s and len(names[p]) == 1)
        and not any(a.get(n) for n in ("valid", "fact", "piece", "sid"))
        and not packet.get("error")
        and re.search(
            "經驗|觀測|例外|證實|正式|證據|原因|導致|成敗|報告|紀錄|結果|通過|測試|實測|測過|驗過|驗收|核對|成功|失敗|合格|穩定性|週報|試跑|撤回|工作原文",
            t,
        )
    ):
        leads = []
        for (id_,) in m.db.execute(
            "select id from source where project=? and subject=? and seen<=? and kind='user' and json_extract(meta,'$.origin') like 'hermes-passive-%' and not exists(select 1 from fact where sid=source.id) and (select active from visibility where sid=source.id order by tx desc limit 1)=1 order by seen desc,id desc limit 12",
            (p, s or next(iter(names[p])), k),
        ):
            if any(e.get("sid") == id_ for e in packet["evidence"]):
                continue
            src = m.source(id_)
            meta = json.loads(src["meta"])
            if meta.get("samples"):
                continue
            lead = receipt(m, m.trace(id_, known=a.get("known") or None))
            if (
                packet.get("scope_conditions")
                and not any(c in lead["quote"] for c in packet["scope_conditions"])
                and not re.search("撤回|作廢|撤銷|收回", lead["quote"])
            ):
                continue
            lead.update(state="原件待核", 判讀=meta.get("classification", []))
            leads.append(lead)
            if len(leads) == 4:
                break
        if leads:
            packet["evidence"].extend(leads)
            packet["補充原件"] = (
                "同案最近使用者陳述節錄，可能包含否認、撤回或他案轉述，僅作核對。若先前結果已撤回，不能當作有效成功。"
            )
            if len(leads) == len(packet["evidence"]):
                packet.update(status="只有待核原文", meaning="未判定為事實，僅供核對發言。")
            if any(re.search("撤回|作廢|撤銷|收回", x.get("quote", "")) for x in leads):
                packet["status"] = "有撤回紀錄，需核對樣本"
                packet.pop("verified_samples", None)
    if (
        question
        and packet.get("evidence")
        and not packet.get("criteria")
        and not any(a.get(key) for key in ("sid", "piece", "fact", "valid"))
        and re.search(
            "檢查|穩定|實測|驗收|成功|失敗|導致|證實|原因|成敗|比較|週報|節省|恢復|測試|測過|例外|效果|提速|效率|耗時|改善|變快",
            question,
        )
    ):
        shown = packet["evidence"]
        if all(z.get("recorded") for z in shown):
            shown.sort(key=lambda z: (z["recorded"], z.get("sid", 0)))
        raw = {z["sid"]: z for z in shown if z.get("sid")}
        facts = {
            "可見原件數": len(raw),
            "收錄次序": [
                z["sid"]
                for z in sorted(raw.values(), key=lambda z: (z.get("recorded", ""), z["sid"]))
            ],
            "時序依據": "原件按入庫時間列示，並非事件時間。未註明的事件先後不明。",
            "推論界線": "觀測只適用於當次條件。不同條件的結果無法證實單一原因或其他條件下的恢復。",
        }
        if len(raw) == 1:
            facts["單一來源"] = "只列出一份原件。單次完成不能證明穩定或已上線。"
        if re.search("穩定|比較|週報|節省|效果|提速|效率|耗時|改善|變快", question):
            facts["比較依據"] = (
                "本次檢索未驗證對照基準。未見可比的前後數據時，改善方向與幅度均未知，包含定性描述。"
            )
        packet = {"證據摘要": facts, **packet}
    if question and packet.get("field") and packet.get("events") is not None:
        effective = []
        for e in packet["evidence"]:
            if e.get("state") in ("有效", "衝突"):
                effective.append(
                    dict(
                        sid=e["sid"],
                        值=e["value"],
                        生效時刻=e["valid"],
                        有效結束不含=e["until"],
                        狀態=e["state"],
                    )
                )
            if e.get("recorded"):
                e["入庫時間非生效時間"] = e.pop("recorded")
        packet.update(
            該時刻有效證據=effective,
            歷程總事件數=packet["events"],
            本次展示事件數=len(packet["evidence"]),
        )
        if packet.get("other_events", 0):
            packet["coverage_note"] = (
                "僅為節錄。不可從未列出的事件推斷總數、首次發生日期或完整變更歷程。"
            )
        packet["date_key"] = (
            "更正時間取自各筆 valid 生效時刻。valid_at 是查詢時點，known_at 為收錄截止。"
        )
        if (
            not effective
            and re.search("只回|僅回|只填|只寫", question)
            and not re.search(
                "建議|提案|原文|原句|撤回日|原因|支持|旁證|引述|衝突|異動|變更|列出|當時說",
                question,
            )
        ):
            packet["decision"] = "無可用有效值。原件只作查閱憑據。"
            packet["evidence"] = [
                {
                    k: v
                    for k, v in z.items()
                    if k
                    in (
                        "sid",
                        "event",
                        "project",
                        "sha256",
                        "source",
                        "state",
                        "op",
                        "chars",
                        "raw_bytes",
                    )
                }
                for z in packet["evidence"]
            ]
            packet["receipt_only"] = True
    if not packet.get("error") and re.search("只回|只填|只寫|僅回", question):
        if packet.get("status") in ("有歷史，無有效值", "未知") and not re.search(
            "建議|提案|原文|原句|過去|撤回日", question
        ):
            packet["decision"] = "未能確認有效值，歷程僅供核對。"
        fmt = re.search("只(?:回|寫|填)「([^」]{1,40})」", question)
        if fmt:
            packet["requested_missing_format"] = fmt[1]
    if packet.get("status") == "衝突":
        packet["decision"] = "同欄有效記載互相衝突，查無唯一結論。已列出各值及原句。"
    if "total" in packet:
        packet["scope_candidate_count"] = packet.pop("total")
    packet.update(version=VERSION, evidence_count=len(packet["evidence"]), lookup=True)
    if packet.get("field") and packet.get("project") and packet.get("events") and not a.get("sid"):
        from sumeru.vault.packet import bundle, verify_packet

        item = bundle(
            app,
            project=packet["project"],
            field=packet["field"],
            subject=packet.get("subject") or "預設",
            valid=packet.get("valid_at"),
            known=packet.get("known_at"),
        )
        if not item["complete"]:
            return dict(
                status=item["status"],
                project=packet["project"],
                evidence=[],
                sources=item["source_ids"],
                lookup=True,
            )
        if item["evidence"] and not verify_packet(app, item)["ok"]:
            return dict(status="無法重驗原件", evidence=[], lookup=True)
        if any(i["state"] in ("有後續原話待核", "舊版原文待核", "旁證") for i in item["evidence"]):
            packet["原文脈絡"] = item["context"]
            if not any(z.get("state") in ("有效", "衝突") for z in packet["evidence"]):
                packet["status"] = "原文待核，無確定現值"

    if not packet["evidence"] and packet.get("status") in (
        "未知",
        "此範圍無已收錄資料",
        "此範圍未找到原件",
        "未找到匹配片段",
        "查無經驗",
    ):
        packet.update(
            final_for_scope=True,
            meaning="此範圍已查完，該項缺乏可用證據，依題目要求的格式表示未知。沒有新線索時重試或改用別案無法補證。其他可獨立完成的部分照常處理。",
        )
    return packet
