"""Deterministic local facets. Inferred tags are distinct from source metadata."""

import re
import unicodedata


def norm(x):
    return unicodedata.normalize("NFKC", x).casefold()


def tokens(x):
    out = {}
    for word in re.findall("[a-z0-9_]+|[\u3400-\u9fff]+", norm(x)):
        if word.isascii() or len(word) < 2:
            out[word] = 1
        else:
            for i in range(len(word) - 1):
                out[word[i : i + 2]] = 1
    return list(out)


def clean_question(x):
    return re.sub(
        r"請問|之前那個|是什麼|是誰|有沒有|的那個|哪一個|可以幫我|幫我找|開頭|什麼|請幫我", " ", x
    )


AXES = {
    "專案": r"Hermes|須彌芥|Sumeru|ComfyUI",
    "實體": r"Qwen[\w.-]*|RTX\s*\d+|LoRA|SQLite|[A-Za-z0-9_-]{1,45}\.(?:gguf|onnx|safetensors|json|py|txt|pdf|md)\b",
    "時間": r"\d{4}[-/年]\d{1,2}[-/月]\d{1,2}日?|今天|明天|昨天|今晚|本週",
    "地點": r"臺北|台北|臺中|台中|高雄|新竹|宜蘭|嘉義|香港|東京|(?:地點|位置|位於|場所)(?:是|在|為|：)?[\u4e00-\u9fff]{2,8}",
    "人物": r"家人|同事|客戶|角色|(?:承辦人?|負責人|聯絡人|收件人|發言人)(?:是|為|：|:)?[\u4e00-\u9fff]{2,4}",
    "事件": r"安裝|更新|修改|測試|失敗|修復|購買|交易|匯入|部署|撤銷|更正|恢復|備份",
    "性質": r"推論|假設|建議|偏好|要求|決定|計畫|結果|實測|觀察|推測|禁止|例外|不得|請勿|不准|不可|不要|如果",
    "關聯": r"依賴|取代|衝突|矛盾|因為|導致|造成|隸屬|除非|例外|相似|版本|快於|比.{1,14}快",
    "狀態": r"歷史|撤回|暫用|暫時|過期|待確認|試用|生效|失效|取消",
}
RX = {a: re.compile(r, re.I) for a, r in AXES.items()}


def tags(text, project, kind, actor, subject):
    result = {"專案/" + project, "來源/" + kind, "實體/" + subject}
    if actor:
        result.add(("工具/" if kind == "tool" else "人物/") + actor)
    for axis, rx in RX.items():
        values = set()
        for m in rx.finditer(text):
            v = m[0]
            if axis == "人物":
                v = re.sub(r"^(?:承辦人?|負責人|聯絡人|收件人|發言人)(?:是|為|：|:)?", "", v)
            if axis == "地點":
                v = re.sub(r"^(?:地點|位置|位於|場所)(?:是|在|為|：)?", "", v).replace("臺", "台")
            if v:
                values.add(axis + "/" + v)
        result.update(values)
    return result


def mode(t):
    for name, pattern in [
        ("假設", "如果|假設|倘若|假如|要是|是否|？|\\?|例如|假定|萬一"),
        ("建議", "建議|不妨|考慮|提議|尚未採用|可以試試|可能"),
        ("撤回", "撤銷|撤回|作廢|收回(?:決定|前言|說法|任命)"),
        ("恢復", "取消暫用|結束暫用"),
        ("暫時", "今天先|暫時|暫用|只限|僅本輪|試跑|今天.*測試|今日.*測試|今晚|試用|暫改|僅今"),
        ("恢復", "恢復原|恢復舊|還原設定|回到原|取消暫用"),
        ("更正", "更正|正式改|永久|從今|取代|今後|不是.*是"),
        ("歷史", "以前|當年|曾經|過去|先前|之前"),
        ("更正", "改用|改為|改成|換成|換用|改回"),
        ("補充", "補充|另外|同時支援|還有"),
    ]:
        if re.search(pattern, t):
            return name
    return "新增"


def canonical(k):
    return {
        "推論引擎": "引擎",
        "承辦人": "承辦",
        "負責人": "承辦",
        "交期": "期限",
        "截止時間": "期限",
        "數量": "數量",
        "代號": "代碼",
    }.get(k, k)


FIELD = r"推論引擎|引擎|模型|代碼|代號|版本|承辦人|承辦|負責人|期限|交期|截止時間|地點|數量|金額|預算|設備|規格|狀態|優先順序|任務目標|要求|限制|偏好|決議|位置|檔案|路徑|容量|溫度"


def _extract(text):
    output = []
    for clause in re.finditer(r"[^。！？!?\n；;]+[！？?]?", text):
        s = clause[0].strip()
        if not s:
            continue
        op = mode(s)
        m = None
        if re.match("(?:不要|請勿|不得|禁止|不可|不能|不准)", s):
            k, v = "限制", s
        elif op in ("撤回", "恢復"):
            m = re.search(FIELD, s)
            if not m:
                continue
            k, v = m[0], None
        else:
            m = re.search(
                "("
                + FIELD
                + r")\s*(?:現在|今天|暫時|先|正式|永久|目前|更正|設定|已|改|暫用)*(?:不是[^，,]*[，,](?:而)?是|改回|改為|改用|換成|改成|使用|設為|是|為|[:：=])\s*(.+)",
                s,
            )
            if m:
                k, v = m.groups()
            else:
                m = re.match(
                    r"^(?:我|已|今天|現在|目前|暫時|正式|永久|先|更正|以後|本次|今天先|改為|[，, ])*(?:改回|改用|換用|換成|使用|用)\s*([a-zA-Z][\w.+-]*)\s*(?:測試)?$",
                    s,
                )
                if not m and op in ("假設", "建議", "歷史"):
                    m = re.search(r"(?:改用|使用|換成|改成)\s*([A-Za-z][A-Za-z0-9.+_-]*)", s)
                if not m:
                    continue
                k, v = "引擎", m[1]
                if v.endswith("測試"):
                    v = v[:-2]
            if op not in ("假設", "建議") and re.search(
                "據說|聽說|似乎|好像|不確定|據傳|猜測|未確認|不一定|並非|沒有改|不要改|不改用|不是(?!.*而?是)",
                s,
            ):
                op = "待確認"
            if k not in ("限制", "要求", "任務目標", "偏好") and re.search(
                "除非|例外|僅在|如果|，|、|不再|並非|不要|不得|禁止|不使用|不可以|未採用", v
            ):
                op = "待確認" if op not in ("假設", "建議") else op
            v = v.strip()
            if not v:
                continue
        output.append(dict(field=canonical(k), value=v, op=op, lo=clause.start(), hi=clause.end()))
    return output


def extract(text):
    # Keep original character positions. Quoted examples and questions stay attributable,
    # but must not override an asserted state. Only split independent named clauses.
    out = []
    for line in re.finditer(r"[^。！？!?\n；;]+[！？?]?", text):
        sentence = line[0]
        embedded = bool(
            re.search(
                r"翻譯|翻成|譯為|改寫|轉述|原文如下|例如|例句|範例|假設|假如|據說|聽說|引用|如果|可能|建議|提議|反例|尚未|是否|[？?]",
                sentence,
            )
        )
        split = (
            []
            if embedded or re.search(r'[「『“"]|除非|例外|不是|不得|不要|禁止|請勿', sentence)
            else list(
                re.finditer(
                    r"[，,]\s*(?=(?:" + FIELD + r")\s*(?:是|為|改為|改用|使用|設定|[:：=]))",
                    sentence,
                )
            )
        )
        start = 0
        for sep in [*split, None]:
            stop = sep.start() if sep else len(sentence)
            part = sentence[start:stop]
            for item in _extract(part):
                if (embedded or re.search(r'[「『“"].*(?:' + FIELD + r")", part)) and item[
                    "op"
                ] not in ("假設", "建議", "歷史"):
                    item["op"] = "待確認"
                item["lo"] += line.start() + start
                item["hi"] += line.start() + start
                out.append(item)
            start = sep.end() if sep else stop
    return out
