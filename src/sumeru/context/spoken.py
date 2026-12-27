"""Conservative interpretation of a single short hand-off in ordinary Chinese.

No model calls. Only a literal source span can supply a value. A pronoun needs
one grounded antecedent. The source events remain in their original order.
"""

import re
import unicodedata
from dataclasses import dataclass

from .decision import CANCEL, HEADER, IDENT, NEGATE, UNCERTAIN, Point, pieces

ROLES = {
    "負責人": r"負責人|负责人|承辦人|经办人|經手人|承辦|承办|主責|主责",
    "收件人": r"收件人|收貨人|收货人|簽收人|签收人",
    "聯絡人": r"聯絡人|聯繫人|联系人|對接人|对接人|聯絡窗口|窗口",
    "審稿人": r"審稿人|审稿人|審稿|审稿",
    "審核人": r"審核人|审核人|核准人|覆核人",
    "校對": r"校對人員|校对人员|校對|校对",
    "代班": r"代班人|代班|替班|頂班|顶班",
    "編輯": r"編輯|编辑",
    "主管": r"主管",
    "代稱": r"代稱|代称|別名|别名|暱稱|昵称",
    "地點": r"交貨地點|交货地点|集合地點|集合地点|地點|地点",
    "時間": r"集合時間|集合时间|開會時間|开会时间|報到時間|报到时间|時間|时间",
    "日期": r"交貨日期|交货日期|交期|截止日|日期",
    "預算": r"預算|预算",
}
QUESTIONS = {
    "負責人": r"誰.{0,4}(?:接(?:手|這|這單|了|啊|呀|$|[?？])|負責|處理|來做|承辦|來弄|在弄|在管|搞定)|(?:交|派|丟|轉|分|指派|交接|交辦)給誰|歸誰|找誰(?:接|處理)|(?:誰|哪位)來(?:接|處理|負責)|哪(?:個|位)人?接手|誰在做|誰做",
    "收件人": r"寄(?:給|去給)誰|誰(?:來)?(?:簽收|收貨|收件|收包裹)|(?:寄|寄件|送)給哪位|誰收[?？]|送到誰",
    "聯絡人": r"(?:聯絡|聯繫|對接|联系)誰|找誰(?:聯絡|對接)|跟誰(?:聯絡|對接)",
    "審稿人": r"誰.{0,3}審稿",
    "地點": r"(?:在哪|到哪|哪裡|哪邊|哪兒).{0,4}(?:見|碰頭|集合|交貨)|(?:集合|碰面|碰頭|見面|交貨).{0,3}(?:哪裡|哪邊|哪兒)",
    "時間": r"幾點|几点|幾時",
    "日期": r"哪一天|哪天|幾號",
    "預算": r"能花多少|撥了多少",
}
VERB = r"(?:先|後來|現在|這次|最後|還是|就|又|暫時)?(?:改成|改由|改為|改为|改給|改派|改用|改到|換成|換給|换成|更正為|更正为|修正為|換|交給|給|由|找|請|定在|訂在|約在|算是|就是|就用|是|為|为|叫|在|[:：=])"
TOKEN = r"[\u3400-\u9fffA-Za-z0-9][\u3400-\u9fffA-Za-z0-9._:+/-]{0,22}?"
END = r"(?=(?:就好|好了|沒錯|才對|喔|哦|啦|了|吧|啊|呀|就行|就可以|就對了|就好啦|呢)*\s*(?:[，,。;；!！\n]|$))"
CHANGE = re.compile(
    "更正|修正|改成|改給|改派|改由|改為|改为|改用|改到|換成|换成|換給|不是.+是|還是給|還是請|最後決定|以.+為準|搞錯|說錯|寫錯|記錯|換人|換個人|定案"
)
KEEP = re.compile("照(?:原來|舊|原本|之前)|就照原|維持(?:原|現)|不換人|不改了|不用換|照第一|沿用")
QUESTION = re.compile(
    "誰|哪位|多少|哪一天|哪天|幾點|幾號|幾時|哪裡|哪邊|哪兒|誰做|什么|什麼|哪個|[?？]|帮我查|幫我查|名字給我|告訴我|還記得"
)
DOUBT = re.compile(
    '好像|也許|說不定|應該|不一定|要不要|要是|萬一|打算|考慮|先等等|還沒敲定|有可能|猜|不確定|大概|比方|例如|(?:要|待|等).{0,6}(?:同意|回覆|答應|批准)|候補|備選|聽人說|轉述|據說|聽講|[「『“"].*[」』”"]'
)
PAST = re.compile(
    "改之前|更改前|改動前|改成.+之前|更正之前|更正前|上一版|最初|原來的|原本的|之前那個人|一開始|第一個|最早|當初|前一位"
)
UNASSIGNED = re.compile(
    "還沒人|沒人接|沒決定|沒定|不清楚|待定|不知道|待問|待確認|沒說|沒講|未知|不詳|未定|無人|尚未|不曉得|不確定|沒有人|還沒|再講|隨便|另一位|換人|^誰$|^他$|^她$|^你$|^我$|^那個|^之前|^原來|^上次|^找人|^其他|^別人|^那位|^同一|^原本|^以前|^誰|^沒有$|^沒定|^還在|^你們|^我們|^他們|^他人"
)
ACTIONS = {
    "負責人": (
        "負責|负责|接手|來接|接|去做|處理|处理|接下來|搞定|來弄|去弄|承辦|接這單|接這個|來做|做|在管",
        "交給|交给|派給|交由|改派|轉給|丟給|分給|改給|換給|交辦給",
    ),
    "收件人": ("收件|簽收|收貨|收包裹", "寄給|寄给|改寄給|送給"),
    "聯絡人": ("聯絡|聯繫|對接", "聯絡|聯繫|對接|窗口找"),
    "審稿人": ("審稿|审稿", ""),
    "校對": ("校對|校对", ""),
    "代班": ("代班|頂班|替班", ""),
    "編輯": ("編輯|编辑", ""),
    "地點": ("碰頭|集合|見面|碰面|交貨", "集合在|交貨到|交貨在|碰面在|地點訂在"),
    "時間": ("見面|碰頭|集合|開會|報到", ""),
    "日期": ("交貨|交件|截止", ""),
}


@dataclass(frozen=True)
class Intent:
    code: str
    field: str
    topic: str = ""


def normal(s):
    return unicodedata.normalize("NFKC", s).translate(
        str.maketrans("‐‑–—－谁给负责", "-----誰給負責")
    )


def codes(s):
    return list(dict.fromkeys(x.upper() for x in IDENT.findall(normal(s))))


def intent(q):
    body = normal(HEADER.sub("", q))
    if len(body) > 460 or re.search(
        r"\b(?:CSV|TSV|JSON)\b|查原文|列出所有|整理一下|有幾個|所有人", body, re.I
    ):
        return
    asks = [line for _, _, line in pieces(body) if QUESTION.search(line)]
    if not asks:
        return
    line = asks[-1]
    if re.search("如果|假設|假如|應不應該|建議|要不要|猜猜|認為|可以找誰|適合誰", line):
        return
    fields = {k for k, v in ROLES.items() if re.search(v, line)}
    if not fields:
        fields = {k for k, v in QUESTIONS.items() if re.search(v, line)}
    if len(fields) == 1 and any(
        k not in fields and re.search(v, line) for k, v in QUESTIONS.items()
    ):
        return
    if not fields and re.search("誰|哪位", line):
        fields = {
            k
            for k, (verbs, _) in ACTIONS.items()
            if k not in ("日期", "時間", "地點")
            and re.search(r"誰(?:會|在|來|要)?(?:" + verbs + ")", line)
        }
    ids = codes(line) or codes(body)
    if len(fields) != 1 or len(ids) > 1:
        return
    if PAST.search(body) and not PAST.search(line):
        return
    key = next(iter(fields))
    if key in ("地點", "時間", "日期"):
        topic = re.search(r"集合|碰頭|碰面|見面|交貨|報到|開會|交件", line)
        return Intent(ids[0] if ids else "", key, topic[0] if topic else "")
    return Intent(ids[0] if ids else "", key)


def valid(name, field):
    if not name or UNASSIGNED.search(name) or QUESTION.search(name) or CANCEL.search(name):
        return False
    if field == "時間":
        return bool(
            re.fullmatch(
                r"(?:上午|早上|晚上|下午|中午|傍晚)?(?:[01]?\d|2[0-3]):[0-5]\d|(?:早上|上午|下午|晚上|中午)?[一二三四五六七八九十兩零0-9]{1,3}點(?:半|[一二三四五六七八九十兩零0-9]{1,3}分?)?",
                normal(name),
            )
        )
    if field == "日期":
        return bool(
            re.fullmatch(r"\d{1,2}[月/]\d{1,2}[號日]?|(?:星期|週|禮拜)[一二三四五六日天]", name)
        )
    if field == "預算":
        return bool(re.fullmatch(r"\d{1,10}(?:元|塊|萬)?", name))
    if field == "地點":
        return len(name) <= 18 and not re.search(
            "改成|改到|取消|或|不在|原地|那裡|這裡|一樣|那邊", name
        )
    return bool(
        re.fullmatch(r"[\u3400-\u9fff]{1,6}|[A-Za-z][a-zA-Z0-9._-]{0,19}", name)
    ) and not re.search(
        "或者|還是|以及|跟|和|或|還有|代替|換成|負責|處理|接手|取消|交給|不是|不再|不用|不要|改為|改成|一樣|那邊|這邊|除非|自己|看看|一下",
        name,
    )


def literal(s, field, follow):
    role = ROLES[field]
    patterns = [rf"(?<!舊)(?<!旧)(?<!原)(?<!副)(?:{role})\s*{VERB}\s*({TOKEN}){END}"]
    if field in ACTIONS:
        job, lead = ACTIONS[field]
        patterns.append(
            rf"(?:交給|交由|改由|改請|由|給了|給|換|請|派|找|讓|叫|在|到)\s*({TOKEN})\s*(?:(?:來|去|幫忙|幫我|來幫我))?(?:{job}){END}"
        )
        if lead:
            patterns.append(rf"(?:{lead})\s*({TOKEN}){END}")
    if follow:
        patterns.append(
            rf"(?:改為|改成|換成|改由|換到|改到|換給|改給|更正為|改用|改找|更正成|改派|改請)\s*({TOKEN}){END}"
        )
    for pattern in patterns:
        values = [m[1] for m in re.finditer(pattern, s) if valid(m[1], field)]
        if values:
            return values[0] if len(set(values)) == 1 else ""
    return ""


def reporting_policy(s):
    """A fallback for absent/withdrawn data is not a status change.

    Require both an instruction and a quoted fallback. Do not hide a real
    correction or an explicit subject in the same clause.
    """
    return (
        not codes(s)
        and not CHANGE.search(s)
        and not re.search(
            "我撤回|我取消|現在取消|現在撤回|這筆取消|這筆撤回|這張取消|這張撤回|剛撤回", s
        )
        and re.search(
            r"(?:查不到|無資料|不確定|不知道|沒查到|沒有就|找不到|無法查到|若|如果|如已|已經|已被|明確).{0,30}(?:寫|填|回|標|輸出|記)[入成為作上覆 ]{0,3}[「『“\"](?:待問|未知|撤回|取消|暫停|不明|不詳)[」』”\"]",
            s,
        )
    )


def parse_line(num, lo, hi, line, goal, focus, anchored):
    def pt(kind, value=()):
        return Point(num, lo, hi, line, kind, value)

    s = HEADER.sub("", line)
    ids = codes(s)
    if goal.code and ids and goal.code not in ids:
        return pt("other")
    if len(ids) > 1:
        return pt("unclear")
    if (
        QUESTION.search(s)
        or reporting_policy(s)
        or re.search("只回|不用做|僅供|無法確認就", s)
        and not re.search("改|換|交給|是", s)
    ):
        return pt("other")
    role = ROLES[goal.field]
    explicit = bool(re.search(role, s))
    other = any(k != goal.field and re.search(v, s) for k, v in ROLES.items())
    if other and not explicit:
        return pt("other")
    if (
        goal.topic
        and not re.search(goal.topic, s)
        and re.search("集合|碰頭|碰面|見面|交貨|報到|開會|交件", s)
    ):
        return pt("other")
    if re.search(r"(?:舊|旧|原|副)(?:" + role + ")", s):
        return pt("other")
    change = bool(CHANGE.search(s))
    cancel = bool(CANCEL.search(s))
    if (
        KEEP.search(s)
        and not change
        and not cancel
        and not re.search("如果|要不要|可能|未定|不照|不想|別照", s)
    ):
        return pt("keep")
    follow = anchored and (not goal.code or focus == goal.code)
    value = literal(s, goal.field, follow and not other)
    if not (value or explicit or change or cancel):
        return pt("other")
    if not ids and goal.code and not follow:
        return pt("unclear" if anchored and (focus is None or change or cancel) else "other")
    if re.search("隔壁|另一(?:張|單|組|案)|別案", s):
        return pt("other")
    if (
        UNCERTAIN.search(s)
        or DOUBT.search(s)
        or NEGATE.search(s)
        or re.search(
            "不是|不再|不用|別讓|不要|不給|先別|並非|還不能|說要|問我|他講|自稱|她講|不會|沒說|沒換|不改|未經|還不是|不想|別交|並不|別改|不要換|不由",
            s,
        )
    ):
        return pt("unclear")
    if cancel:
        return pt("cancel" if not value else "unclear")
    if value and value in line:
        if "、" in s or re.search(
            r"(?:與|還有|以及|或是|跟|和).{1,8}(?:都|一起|共同)|(?:改成|換成|交給|改為).{1,18}(?:改成|換成|交給|改為)",
            s,
        ):
            return pt("unclear")
        return pt("replace" if change or not num else "set", (value,))
    if explicit or change:
        return pt("unclear")
    return pt("other")


def collect(q, rows, goal):
    """Bind one unambiguous antecedent, never a model-generated summary."""
    points = []
    focus = ""
    seen = set()
    anchor = None
    supports = {}
    for num, text in [*rows, (0, q)]:
        if HEADER.match(text) and not HEADER.match(q):
            continue
        example = False
        for lo, hi, line in pieces(text):
            if re.search("假設|假如|只是舉例|以下範例|只是例子|模擬情況|只是假設|轉述一下", line):
                example = True
            if not num and (
                QUESTION.search(line)
                or re.search("只回|就回|請回|若無|回我|只要|格式|答案|不知道|沒有依據|說不出", line)
            ):
                continue
            ids = codes(HEADER.sub("", line))
            if ids:
                seen.update(ids)
                focus = ids[0] if len(ids) == 1 else None
            point = parse_line(num, lo, hi, line, goal, focus, anchor is not None)
            if example and point.op in ("replace", "set", "cancel"):
                point = Point(num, lo, hi, line, "unclear")
            if not ids and goal.code and point.op in ("replace", "set", "cancel") and anchor:
                if len(seen) != 1:
                    point = Point(num, lo, hi, line, "unclear")
                else:
                    supports[point] = anchor
            if point.op in ("set", "replace") and (ids or not goal.code):
                anchor = point
            points.append(point)
            if len(points) > 96:
                return [], {}, "overflow"
    if not goal.code and len(seen) > 1:
        return [], {}, "ambiguous"
    return points, supports, None


def choose(q, rows, goal, *, prepared=None):
    """Return a concise record or a reason why a record cannot settle the question."""
    from .decision import header, reduce_points, transition

    points, supports, problem = prepared or collect(q, rows, goal)

    def unknown(why, audit=None):
        reason = {
            "ambiguous": "有不只一張工單，還不能對上。",
            "unclear": "本人說法有衝突或尚未確認。",
            "missing": "找不到該欄位的明確原句。",
            "overflow": "原句超出本次逐句核對範圍。",
            "no_prior": "缺少可核對的舊值，不能用現值代替。",
        }
        return dict(
            kind="spoken",
            state=why,
            audit=audit or [],
            context=reason[why]
            if (header(q) or points) and not any(not p.num and p.op == "unclear" for p in points)
            else "",
            field=goal.field,
        )

    if problem:
        return unknown(problem)
    relevant = [p for p in points if p.op not in ("other", "keep")]
    if not relevant:
        if not header(q):
            return
        return unknown("missing")
    at = "最後指定"
    boundary = None
    if PAST.search(HEADER.sub("", q)):
        if relevant[0].op != "set":
            return unknown("no_prior")
        if re.search("最初|第一個|最早|當初|一開始", q):
            at = "最初紀錄"
            points = points[: points.index(relevant[0]) + 1]
        else:
            if len(relevant) < 2 or relevant[-1].op not in ("replace", "cancel"):
                return unknown("no_prior")
            at = "最近一次更正或撤回前"
            boundary = relevant[-1]
            points = points[: points.index(boundary)]
    state, keep, labels = reduce_points(points)
    basis = {supports[x] for x in keep if x in supports}
    audit = []
    for p in points:
        selected = p in keep
        trial = set(keep).symmetric_difference({p})
        other = transition([t for t in points if t in trial])
        linked = p in basis
        audit.append(
            dict(
                event=p.num,
                start=p.start,
                end=p.end,
                role=p.op,
                probe="remove" if selected or linked else "add",
                effect="antecedent" if linked else labels[p],
                changes=linked or state != other,
                alternative="ambiguous" if linked else other[0],
            )
        )
    if boundary:
        audit.append(
            dict(
                event=boundary.num,
                start=boundary.start,
                end=boundary.end,
                role=boundary.op,
                effect="boundary",
                probe="remove",
                changes=True,
                alternative="no_prior",
            )
        )
    if state[0] not in ("value", "cancel"):
        return unknown(state[0], audit)
    chosen = keep[-1]
    if not chosen.num:
        return dict(kind="quiet", state="current", context="", audit=audit)
    value = state[1][0] if state[0] == "value" else "撤回"
    key = goal.code or header(q) or "本對話"
    evidence = dict(field=goal.field, value=value, when=at, event=chosen.num, code=goal.code)
    references = list(dict.fromkeys(p.num for p in points if p in keep or p in basis))
    if boundary:
        references.append(boundary.num)
    return dict(
        kind="spoken",
        state=state[0],
        field=goal.field,
        when=at,
        audit=audit,
        refs=references,
        reading=evidence,
        context=f"須彌芥查到的本人紀錄（{at}）\n{key}｜{goal.field}｜{value}",
    )
