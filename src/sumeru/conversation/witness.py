"""Conservative non-numeric checks. No LLM-generated facts, no rewriting answers."""

import json
import re

from sumeru.vault.chinese import FIELD, canonical
from sumeru.vault.clock import point

from .capture import parse
from .policy import scope


def check(m, p, s, k, row):
    """Compare an effective timeline row to the original bytes and fact."""
    src = m.source(row["source"])
    f = m.fact(row["id"])
    if (
        (src["project"], src["subject"], src["kind"]) != (p, s, "user")
        or src["actor"]
        or src["parent"] is not None
    ):
        return "不是本人可定位的原始陳述"
    if (f["sid"], f["field"], f["value"]) != (src["id"], k, row["value"]):
        return "欄位或來源不一致"
    if (src["sha"], f["op"], f["v0"], f["v1"]) != (
        row["sha256"],
        row["op"],
        point(row["valid"]),
        point(row["until"], None),
    ):
        return "版本或時間不一致"
    if f["op"] in ("建議", "假設", "歷史", "待確認", "推論", "撤回", "恢復"):
        return "未定案"
    if not m.one("select active from visibility where sid=? order by tx desc limit 1", src["id"]):
        return "已停用"
    _, body = m.decode(src)
    a, b = f["lo"], f["hi"]
    if (
        not (type(a) is int and type(b) is int and 0 <= a < b <= len(body))
        or not f["value"]
        or f["value"] not in body[a:b]
    ):
        return "原件找不到值"
    excerpt = body[a:b]
    if excerpt.lstrip().startswith(("「", "『", "“", '"')) or re.search(
        r"要是|假如|假使|搞不好|有待|得查證|口頭禪|台詞|別人說|只是舉例|誤記|未核准|我沒說|轉述|[?？]",
        excerpt,
    ):
        return "原句語氣或歸屬待核"
    # A different surface wrapper must not change a passively learned fact.
    if json.loads(src["meta"]).get("origin", "").startswith("hermes-passive-"):
        from .capture import dates
        from .interpret import classify

        meta, offset = parse(body)
        again = classify(body[offset:], offset, dates, p, "")[0]
        if not any(
            c.get("field") == k and c.get("value") == f["value"] and c["op"] == f["op"]
            for c in again
        ):
            return "新舊解析不一致"
    return ""


def consult(app, q):
    m = app.store
    meta, off = parse(q)
    p = meta.get("project")
    if not p or p == "一般" or not off or set(meta) - {"project", "subject"}:
        return
    r = re.fullmatch(
        r"(?:請問|請查|幫我查|想知道)?(?:根據|依照|依|按照|照)?(?:我們|我|本案|以前|之前|過去|先前|原本|上次|歷史)?的?(?:紀錄|記錄|記憶|約定)?[，、, ]*(?:這個案子|本案|我|原本|目前|現在|之前|上次|原定|先前|的|已記錄|記得|指定|預設){0,5}("
        + FIELD
        + r")(?:是誰|是哪位|是什麼|為何|是甚麼|是哪些|有哪些|是在哪裡|在哪裡|是多少|呢|叫什麼|是啥)?[？?。]?",
        q[off:].strip(),
    )
    if not r or re.search("即時|機器上|現場|上次|之前|原本|以前|原定|先前|過去", q[off:]):
        return
    k = canonical(r[1])
    if k in ("引擎", "設備", "模型", "狀態", "版本", "位置", "檔案") and not re.search(
        "紀錄|記錄|記憶|約定", q[off:]
    ):
        return
    s = scope(m, p, meta.get("subject"))
    if not s:
        return
    t = m.timeline(k, p, s)
    active = [a for a in t["history"] if a["state"] in ("有效", "衝突")]
    ctx = dict(專案=p, 對象=s, 欄位=k, 範圍="使用者歷史紀錄，不能證明現場或未發生", 判定="無法確認")
    ev = []
    problems = []
    seen = set()
    quotes = []
    # Preserve the existence of alternate interpretations and recently reported uncertainty.
    if len(active) > 64:
        problems.append("同欄記載過多")
    if t["status"] == "衝突":
        problems.append("多個同時有效的說法")
    for a in active[:64]:
        if a["value"] in seen:
            continue
        seen.add(a["value"])
        problem = check(m, p, s, k, a)
        if problem:
            problems.append(problem)
            continue
        ev.append(dict(sid=a["source"], event=a["id"], state=a["state"]))
        quotes.append(dict(值=a["value"][:144], 原件=a["source"]))
        if len(a["value"]) > 144:
            problems.append("原件太長，需查全文")
    if len(seen) > 1 and k == "偏好":
        problems.append("有多個偏好，適用條件待核")
    if not quotes:
        problems.append("缺少可核對的有效原句")
    # Recover descriptive language without assigning it a fact or a permanent preference.
    if not t["history"] and not quotes and k in ("地點", "偏好", "路徑", "設備", "承辦"):
        keys = {
            "地點": "約妥|碰面|碰頭|會合|位置|集合|地點|場地",
            "偏好": "最愛|愛用|喜歡|最順眼|最對味|向來|一向|總愛|最想|習慣|最常|都用|偏好",
            "路徑": "資料夾|存進|存放|儲存|目錄|路徑",
            "設備": "裝的|就裝|機器|挑定|設備|器材|播放器",
            "承辦": "交給|負責|承辦|經手|接手|全權",
        }
        leads = []
        for (sid,) in m.db.execute(
            """select id from source where project=? and subject=? and kind='user' and actor='' and parent is null
            and (select active from visibility where sid=source.id order by tx desc limit 1)=1 order by seen desc limit 128""",
            (p, s),
        ):
            raw = m.decode(m.source(sid))[1]
            text = raw[parse(raw)[1] :]
            if (
                len(text) > 200
                or not re.search(keys[k], text)
                or not re.search("我|咱們|說好了|約好了|約妥", text)
            ):
                continue
            if re.search(
                r"假如|如果|假設|未定|還沒|以前|別人|朋友說|原話|只是|不是|沒有|推薦|示範|範例|排除|舉例|否認|更正|撤回|取代|他們|不再|不要|考慮|只是|已經改|[「」?？]",
                text,
            ):
                continue
            leads.append(dict(原件=sid, 原句=text))
            if len(leads) >= 3:
                break
        if leads:
            ctx["判定"] = "原文候選"
            ctx["原因"] = "可回看原句，欄位或適用期未證實"
            ctx["候選"] = leads
            return dict(
                bank="個人",
                status="原文候選",
                memory_check=True,
                context=ctx,
                evidence=[dict(sid=z["原件"]) for z in leads],
            )
    if len(quotes) > 3:
        problems.append("僅列部分記載")
    if active:
        newest = max(point(a["known"]) for a in active)
        for (sid,) in m.db.execute(
            """select id from source where project=? and subject=? and seen>? and kind='user' and not exists(select 1 from fact where sid=source.id) order by seen desc limit 20""",
            (p, s, newest),
        ):
            text = m.decode(m.source(sid))[1]
            if (
                k in text or (k == "偏好" and re.search("喜歡|習慣|改口|不再|撤回", text))
            ) and re.search("更正|撤回|後來|目前|改成|改為|不再|不用|不喜歡|不確定|已換", text):
                problems.append("有較新的待核原件 #" + str(sid))
                break
    if problems:
        ctx["原因"] = "、".join(dict.fromkeys(problems))
    else:
        ctx["判定"] = "原件相符"
    ctx["原句所記"] = quotes[:3] if not problems else []
    return dict(bank="個人", status=ctx["判定"], evidence=ev[:3], context=ctx, memory_check=True)


def summary(app, project=""):
    m = app.store
    fields = list(
        m.db.execute(
            """select distinct s.project,s.subject,f.field from source s join fact f on s.id=f.sid where kind='user' and (?='' or project=?) order by s.seen desc limit 80""",
            (project, project),
        )
    )
    lines = []
    for p, s, k in fields:
        t = m.timeline(k, p, s)
        active = [a for a in t["history"] if a["state"] in ("有效", "衝突")]
        reasons = []
        for a in active[:64]:
            why = check(m, p, s, k, a)
            if why:
                reasons.append("#" + str(a["source"]) + " " + why)
        if not active:
            reasons.append("沒有有效值")
        if t["status"] == "衝突":
            reasons.append("有矛盾")
        if len(active) > 64:
            reasons.append("僅核對前 64 筆")
        if k == "偏好" and len(t["values"]) > 1:
            reasons.append("偏好條件需比對")
        lines.append(
            f"{p} ／ {s} ／ {k}　"
            + ("、".join(reasons) or "與原件一致")
            + "　"
            + "、".join("#" + str(a["source"]) for a in active[:4])
        )
    return "\n".join(lines) or "此庫目前沒有可查的使用者欄位。"


CLUE = r"(?:記不清|想不起|忘了|說不出|只記得|還記得|幫我找回|找一下我|幫我回想|印象中|我以前提過)"


def hints(app, q):
    """Candidates only. Rank a bounded set of same-project personal statements, independently of effective values."""
    meta, off = parse(q)
    p = meta.get("project")
    m = app.store
    if not off or not p or p == "一般" or len(q) > 420 or len(re.findall(r"【|\[", q)) != 1:
        return
    body = q[off:]
    s = scope(m, p, meta.get("subject"))
    if (
        not s
        or not re.search(CLUE, body)
        or re.search(
            "不要查|不查|不要找|不必找|不用查|不要回想|別查|不用找|翻譯|改寫|假設|比如|「|」|別案|其他專案|另一案",
            body,
        )
    ):
        return
    if not re.search("找|回想|幫|[?？]|還記得|想不起|我以前提過", body):
        return

    def grams(v):
        v = re.sub(
            CLUE
            + r"|幫我|找一下|什麼|以前|之前|那個|是不是|是什麼|好像|我的|我說過|哪個|那次|東西|有關|當時|提過",
            " ",
            v.lower(),
        )
        return {u[i : i + 2] for u in re.findall(r"[\w]{2,}", v) for i in range(len(u) - 1)}

    tokens = grams(body)
    if not tokens:
        return
    groups = [
        set(x.split())
        for x in (
            "捷運 地鐵 地下鐵",
            "影片 視訊 影像",
            "耳機 耳塞",
            "照片 相片 相簿",
            "紙本 實體書",
            "座位 位子",
            "旅館 飯店 住宿",
            "飲料 飲品",
            "早餐 早飯",
            "散步 走路",
            "備份 備用 副本",
            "路徑 資料夾 目錄",
            "配色 色調 顏色",
            "分類 歸檔 整理",
        )
    ]
    candidates = []
    seen = set()
    for (sid,) in m.db.execute(
        """select id from source where project=? and subject=? and actor='' and kind='user'
      and parent is null and (select active from visibility where sid=source.id order by tx desc limit 1)=1
      order by seen desc limit 512""",
        (p, s),
    ):
        src = m.source(sid)
        _, text = m.decode(src)
        v = text[parse(text)[1] :]
        if text == q or len(v) > 360 or v in seen or re.search(CLUE, v):
            continue
        seen.add(v)
        g = grams(v)
        overlap = sorted(g & tokens)
        common = [x for x in groups if any(y in body for y in x) and any(y in v for y in x)]
        if not overlap and not common:
            continue
        candidates.append((len(overlap) + len(common), sid, v))
    candidates.sort(reverse=True)
    hits = [dict(原件=i, 原句=v) for score, i, v in candidates[:3]]
    ctx = dict(
        專案=p,
        對象=s,
        判定="原文候選" if hits else "無法確認",
        原因="相似線索不證明本人偏好或目前有效" if hits else "同案近期原件無符合線索",
        候選=hits,
    )
    return dict(
        bank="個人",
        status=ctx["判定"],
        memory_check=True,
        context=ctx,
        evidence=[dict(sid=h["原件"]) for h in hits],
    )
