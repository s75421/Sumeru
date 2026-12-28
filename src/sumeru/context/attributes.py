"""Open labels taken from the author's sentences, without a domain dictionary.

A question has to identify a complete key (or object + relation) in the
record. Similar words, matching values and missing units do not suffice.
"""

import re
import unicodedata
from dataclasses import dataclass

from .decision import ACK, HEADER, IDENT, NEGATE, UNCERTAIN, Point, header, pieces
from .spoken import DOUBT, Intent, choose, codes, normal, reporting_policy

ASK = re.compile(
    r"哪|幾|多少|什麼|怎麼|啥|什么|怎么|何處|何种|何種|[?？]|\b(?:which|what|where|how)\b", re.I
)
REVISE = r"改成用|更正成|更正為|更正为|修正為|改為|改成|改採用|改用|改放到|改放在|改放|改走|改採|換成|改到|換用|改为|换成|换用|更换为|變成|改选|改選|改擺在|改擺到|搬到|移到|換到|改存到|改放进|改放進|改設為|調成|設回|\b(?:changed? to|updated? to|switched? to)\b"
ASSIGN = r"設定為|設定成|設為|設成|放在|放到|放進|放进|擺在|擺到|收到|收在|存在|存到|放|採用|使用|選用|選了|选用|用|走|挑|選|是|為|为|\bis\b|[:：=]"
CANCELLED = re.compile(
    r"撤回|取消|作廢|作废|撤銷|撤销|\b(?:withdrawn|cancelled|canceled|revoked)\b", re.I
)
# Prefer complete predicates to one-character verbs inside an arbitrary field name.
EXPLICIT = re.compile(
    rf"^(?P<key>.{{0,55}}?)(?P<op>{REVISE}|設定為|設定成|設為|設成|是|為|为|[:：=]|\bis\b)\s*(?P<value>.{{1,78}})$",
    re.I,
)
PAIR = re.compile(rf"^(?P<key>.{{0,55}}?)(?P<op>{REVISE}|{ASSIGN})\s*(?P<value>.{{1,78}})$", re.I)
HEDGE = re.compile(
    r"例如|如果|假設|只是舉例|參考用|不是|並非|不要|不用|不換|不改|未決|沒確定|備用|候選|傳聞|他說|她說|可能|大概|也許|暫時|或者|不一定|不再|暫停|没确定|不要|不确定|可能|还没定|也许|假设|\b(?:maybe|if|might|example|not|possibly|instead of|or|unless|probably|unconfirmed|consider)\b",
    re.I,
)
UNSET = re.compile(
    r"^(?:未定|那個|這個|原本|原來|之前|待問|一樣|不詳|未知|不確定|同上|那一個|原樣|原地|不變|沒有|保留|還沒|待定|unknown|tbd|none|same|it)$",
    re.I,
)
SKIP = re.compile(
    r"誰|谁|哪位|[?？].*[?？]|列出|查原文|所有|比較|建議|推薦|為什麼|为什么|分析|說明原因|假設|如果|假如|能不能|是不是|是否|應該|可以嗎|可不可以|哪個比較|更好|截至|目前實際|即時|\b(?:should|who|why|would|could|is it|csv|json|tsv)\b",
    re.I,
)
TRIM = re.compile(
    r"^(?:請記住|幫我記一下|記住|記一下|我前面說的|上次說的|我說的|我把|我那個|那個|這個|那支|這支|那個|這台|那台|昨天的|原先|最初|一開始|本來|先前|以前|原本|上次|更正|後來|改一下|現在|最后|最後|這次|這回|(?:the|my|our|update|correction)\s+)+",
    re.I,
)
TAIL = re.compile(r"(?:現在|後來|然後|最後|先|就|還是|本來|原本|改|目前|這次|的|定下來|後來就)$")
SPACE = re.compile(r"[\s的]+")
WHICH = re.compile(
    r"哪種|哪一種|哪款|怎麼|怎么|用哪|用啥|用什麼|哪個|哪套|什麼|哪一個|\b(?:how|what|which)\b",
    re.I,
)
PLACE = re.compile(
    r"在哪|到哪|放哪|放到|收哪|哪裡|哪邊|哪兒|哪里|什么地方|什麼地方|位置|何處|\bwhere\b", re.I
)
PRIOR = re.compile(
    r"上上次|以前是|上一筆|前一個|當時的|當時用|原先的|\b(?:old|first|original|previous|before)\b",
    re.I,
)


@dataclass(frozen=True)
class Binding:
    name: str
    relation: str
    key: str
    point: Point


def request(q):
    """Check the question only, ignoring its output-format sentence."""
    body = HEADER.sub("", q)
    if len(body) > 400 or re.search(r"\b(?:CSV|JSON|TSV)\b|整理成|回我一行|寫入檔案", body, re.I):
        return
    asking = [s for _, _, s in pieces(body) if ASK.search(s)]
    if len(asking) != 1 or SKIP.search(asking[0]) or PRIOR.search(asking[0]):
        return
    if len(codes(body)) > 1:
        return
    return asking[0]


def fold(s):
    return SPACE.sub("", normal(s).casefold())


def label(text):
    k = TRIM.sub("", text.strip().removeprefix("的"))
    k = TAIL.sub("", k).strip()
    k = k.lstrip("把的").strip()
    if (
        k in {"先別", "先别", "先不", "不要", "暫不", "暂不"}
        or not 2 <= len(k) <= 44
        or not re.fullmatch(r"[\w\u0300-\u036f .:/+%（）()\-]{2,44}", k)
    ):
        return ""
    return k


def relation(op):
    if re.search("放|擺|移到|搬到|收在|收到|存到|存在", op):
        return "位置"
    if re.search("用|走|選|挑|採", op):
        return "選用"
    return ""


def mentions(b, query):
    field = fold(b.name)
    if not field or field not in fold(query):
        return False
    if field.isascii() and not re.search(
        r"(?<![\w.-])" + re.escape(normal(b.name)) + r"(?![\w.-])", normal(query), re.I | re.ASCII
    ):
        return False
    if field.isascii() and re.search(
        r"\b" + re.escape(normal(b.name)) + r"\s+(?!(?:for|is|on|of)\b)[a-z]",
        normal(query),
        re.I | re.ASCII,
    ):
        return False
    if not field.isascii():
        question = fold(IDENT.sub("", query)).strip("，, !！。?")
        prefix, suffix = question.split(field, 1)
        prefix = prefix.rstrip("，,")
        if prefix and not re.search(
            r"(?:我|我問|說|我想知道|幫|請|還|问|問|看|最後|现在|現在|最初|原來|更改前|更正前|之前|上次|剛才|先前|後來|那個|這個|那台|那把|到底|一下|欸|喔|查|麻煩|那支|這支|哪|記得|這件|那件|當初|剛剛|那張|這張|那款|這款|原本|原先|還記不記得|那顆|那包|這包|這把|這台|[，,:])$",
            prefix,
        ):
            return False
        if suffix and not re.match(
            r"^(?:[，,:?]|是|呢|叫|現在|现在|到底|之前|上次|最後|哪|什麼|什么|怎|幾|還|我|用|要|有|採|為|放|走|擺|收|更改前|最早|更正前|當初|原本|後來|選|最後|在|位置|定|改|從|存|多|可|得|該|那|剛|實際|目前|會|跑|挑|去哪|到哪|啥)",
            suffix,
        ):
            return False
    if re.search(
        r"(?:和|跟|及|以及|與|、|还有|還有|\band\b).{1,35}(?:什麼|多少|是哪|\?)",
        normal(query),
        re.I,
    ):
        return False
    if b.relation == "位置":
        return bool(PLACE.search(query))
    if b.relation == "選用":
        return bool(WHICH.search(query) and not PLACE.search(query))
    return True


def gather(q, rows):
    query = request(q)
    if not query:
        return
    keys = codes(q)
    target = keys[0] if keys else ""
    journal = []
    seen = set()
    found = set()
    active = None
    links = {}
    spans = 0
    for num, text in [*rows, (0, q)]:
        if header(text) != header(q):
            continue
        hypothetical = False
        for lo, hi, line in pieces(text):
            spans += 1
            if spans > 96:
                return dict(kind="quiet", state="overflow", context="", audit=[])
            raw = HEADER.sub("", line).strip()
            # A trailing acknowledgement instruction does not belong to an
            # English statement, which might share the same line.
            raw = ACK.sub("", raw).strip()
            if not raw:
                continue
            if (
                ASK.search(raw)
                or reporting_policy(raw)
                or re.search(r"只回|只要回答|answer only|reply only|請回覆", raw, re.I)
            ):
                continue
            ids = codes(raw)
            if ids:
                seen.update(ids)
            if target and ids and target not in ids:
                active = None
                continue
            if len(ids) > 1:
                return dict(kind="quiet", state="ambiguous", context="", audit=[])
            body = IDENT.sub(" ", raw).strip("。.!！；; ，,")
            if len(body) > 150:
                return dict(kind="quiet", state="overflow", context="", audit=[])
            if re.search("假設|舉例|只是例子|轉述|例如", body):
                hypothetical = True
            doubtful = bool(
                hypothetical
                or UNCERTAIN.search(raw)
                or DOUBT.search(raw)
                or NEGATE.search(raw)
                or HEDGE.search(raw)
            )
            for phrase in re.split(r"[,，]", body):
                phrase = phrase.strip()
                if not phrase or phrase in (
                    "更正",
                    "修正",
                    "欸",
                    "喔",
                    "等等",
                    "等一下",
                    "嗯",
                    "不是啦",
                ):
                    continue
                cancel = CANCELLED.search(phrase)
                m = EXPLICIT.match(phrase) or PAIR.match(phrase)
                # Incomplete or conditional revisions without a subject must
                # not leave a previous value silently looking definitive.
                # Negation before a revision describes its status, not a
                # new field. A subjectless proposal cannot authenticate the
                # old value. Do not silently reuse it as a final decision.
                if journal and m and re.fullmatch(REVISE, m["op"], re.I):
                    left = m["key"].strip()
                    negative = re.search(
                        r"(?:別|别|未|勿|沒|没|不|莫|無|无)(?:先|要|能|想|再|急著|打算|確定|決定|准|會|願意|可以|同意|馬上|直接|真的){0,3}$",
                        left,
                    )
                    if negative:
                        subject = label(left[: negative.start()])
                        if not subject or not any(x.key == fold(subject) for x in journal):
                            return dict(kind="quiet", state="unclear", context="", audit=[])
                        journal.append(
                            Binding(subject, "", fold(subject), Point(num, lo, hi, line, "unclear"))
                        )
                        continue
                if doubtful and (cancel or re.search(REVISE, phrase, re.I)):
                    left = phrase[
                        : (m.start("op") if m else cancel.start() if cancel else len(phrase))
                    ].strip()
                    if re.fullmatch(
                        r"(?:(?:先|暫時|可能|也許|現在|還|要|如果|不要|不|才|並非|拿不定|別|考慮|尚未|不確定|先別|也许|暂时|不确定|maybe|if|not|do|[ ,，]))*",
                        left,
                        re.I,
                    ):
                        if journal:
                            return dict(kind="quiet", state="unclear", context="", audit=[])
                if not m and not cancel:
                    # A new subject cannot silently inherit a previous object's property.
                    if (
                        active
                        and (active.key in fold(phrase) or not ids)
                        and re.search(
                            "換|不用|改|撤|作廢|取消|停用|不再|不對|搬|移|作废|改为|待定", phrase
                        )
                    ):
                        journal.append(
                            Binding(
                                active.name,
                                active.relation,
                                active.key,
                                Point(num, lo, hi, line, "unclear"),
                            )
                        )
                    if len(phrase) > 5:
                        active = None
                    continue
                if cancel and not m:
                    name = label(phrase[: cancel.start()])
                    revised = True
                    value = ""
                    rel = ""
                else:
                    name = label(m["key"])
                    revised = bool(
                        re.fullmatch(REVISE, m["op"], re.I)
                        or re.search("更正|修正|correction", body, re.I)
                    )
                    value = re.sub(
                        r"(?:(?:才對|就好|好了|喔|啦|就行|就可以|吧|囉|哦))+$",
                        "",
                        m["value"].strip(),
                    )
                    rel = relation(m["op"])
                    if rel == "位置" and m["op"].endswith(("到", "進", "进")) and len(value) > 2:
                        value = value.removesuffix("了")
                    if not rel and revised and name and active and active.key == fold(name):
                        rel = active.relation
                parent = None
                if not name:
                    # Only an actual bare correction may follow a unique prior key.
                    if not active or not revised or len(found) != 1 or len(seen) > 1:
                        continue
                    if (
                        cancel
                        and not m
                        and phrase[: cancel.start()].strip()
                        not in ("", "先", "現在", "我", "我先", "這筆")
                    ):
                        continue
                    if m and m["key"].strip() not in (
                        "",
                        "就",
                        "還是",
                        "這次",
                        "後來",
                        "現在",
                        "最後",
                        "我",
                        "我把",
                        "那就",
                        "更正",
                    ):
                        continue
                    parent = active
                    name = active.name
                    rel = rel or active.relation
                if target and not ids and parent is None and active and fold(name) == active.key:
                    if len(seen) != 1 or len(found) != 1:
                        return dict(kind="quiet", state="ambiguous", context="", audit=[])
                    parent = active
                if target and not ids and parent is None:
                    continue
                if len(fold(name)) < 2 or re.search(
                    r"^舊|^旧|^原來|^上一|^原本的|^(?:old|previous)\b", name, re.I
                ):
                    active = None
                    continue
                uncertain = (
                    doubtful
                    or (cancel and m is not None)
                    or (
                        not cancel
                        and (
                            not value
                            or len(value) > 60
                            or value not in raw
                            or UNSET.search(value)
                            or re.search(
                                r"(?:不要|然後|而且|還有|或是|還是|只能|再改|先別|應該|待確認|請你|記得|[、【】<>`\r\n])",
                                value,
                            )
                            or re.search(REVISE, value, re.I)
                            or any(unicodedata.category(ch).startswith("C") for ch in value)
                        )
                    )
                )
                kind = (
                    "unclear"
                    if uncertain
                    else "cancel"
                    if cancel
                    else "replace"
                    if revised
                    else "set"
                )
                p = Point(num, lo, hi, line, kind, (value,) if kind in ("replace", "set") else ())
                b = Binding(name, rel, fold(name), p)
                found.add((b.key, rel))
                if parent:
                    links[p] = parent.point
                if parent is None:
                    active = b
                journal.append(b)
    matching = [b for b in journal if mentions(b, query)]
    if not matching:
        return
    if not target and len(seen) > 1:
        return dict(kind="quiet", state="ambiguous", context="", audit=[])
    fields = {(b.key, b.relation) for b in matching if b.point.op != "cancel"}
    candidate = next((b for b in matching if b.relation), matching[0])
    if any(not b.point.num for b in matching):
        return dict(kind="quiet", state="current", context="", audit=[])
    # Two parses of one verified sentence do not create two witnesses.
    # Keep the sentence available but do not infer a field or authorise work.
    p = candidate.point
    if (
        len(fields) == 1
        and len(matching) == len(journal) == 2
        and {b.point.op for b in matching} == {"set", "unclear"}
        and all(
            (b.point.num, b.point.start, b.point.end, b.point.quote)
            == (p.num, p.start, p.end, p.quote)
            for b in matching
        )
        and len(candidate.key) >= 3
        and len(p.quote) <= 280
        and not HEDGE.search(p.quote)
        and any(num == p.num and text[p.start : p.end] == p.quote for num, text in rows)
    ):
        from sumeru.conversation.ledger import enc

        return dict(
            kind="quote_only",
            state="unclear",
            refs=[p.num],
            context="同一段原話有多種解讀，僅供核對，不能據此認定已定案或執行。\n" + enc(p.quote),
            audit=[dict(event=p.num, start=p.start, end=p.end, effect="historical_quote")],
        )
    if (
        len(fields) > 1
        or len({(b.point.num, b.point.start, b.point.end) for b in matching}) < len(matching)
        or any(candidate.key in b.key and candidate.key != b.key for b in journal)
    ):
        return dict(kind="quiet", state="ambiguous", context="", audit=[])
    # A second entity or a longer field name in the question must not select
    # just the common suffix from another object's label.
    if not target and not header(q) and len(candidate.key) < 3 and not candidate.relation:
        return dict(kind="quiet", state="ambiguous", context="", audit=[])
    relevant = [
        b
        for b in journal
        if b.key == candidate.key and (not b.relation or b.relation == candidate.relation)
    ]
    if not relevant:
        return
    points = [b.point for b in relevant]
    if len(points) > 96:
        return dict(kind="quiet", state="overflow", context="", audit=[])
    display = candidate.name + (" · " + candidate.relation if candidate.relation else "")
    return choose(q, [], Intent(target, display), prepared=(points, links, None))
