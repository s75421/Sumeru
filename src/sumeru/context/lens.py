"""Counterfactual evidence inventory. Input is a question and scoped quotes only.
No model, target answers, network, dictionary of cases, or storage dependencies.
Offsets are Unicode positions in the supplied excerpt, exclusive at the right.
"""

import hashlib
import re
import unicodedata
from collections import Counter

from sumeru.context.tables import at, has, ids
from sumeru.conversation.ledger import units

ROLE = r"你.{0,11}(?:說|提|出|列|給|寫|回|想|建議|改|縮|答|挑|取|擬|排|畫|叫|推薦|選|編|唸|講)|助手|助理|你的|你那|你剛|你當|你原"
ACCEPT = r"(?:就|照|採|用|挑|改|按|照著|選|要|聽|走).{0,8}你.{0,9}(?:說|提|建議|那|第|給|的|寫|想|排|講|改|剛)|你.{0,7}(?:那個|那句|說的|建議|提的|推薦).{0,10}(?:好|用|就|可以|定|採|行|照|算)|就(?:選|用|照|採).{0,4}(?:第.|前者|後者|剛才)"
CUES = {
    "狀態": r"還沒|沒有|未[定決填知回查驗收核完給簽到]|再[說想看議確認]|先[別不擱緩]|沒[有說回聽看收到定給拿決見用寫講填查選找交]|不確定|待[確認補定查]|擱著|撤[回銷]|推翻|取消|作廢|不算|不是|別當|不代表|不採|不對|不一致|不一樣|打架|兜不起來|只[是有]|都不要|講講|光說|拒絕|不清楚|不知道|說不準|還在等|不一定|口頭|只是|請假",
    "規則": r"如果|假[使設如]|除非|平常|通常|要是|才[會能可以准行算有讓把]|一律|不然|否則|的話|以外|只(?:在|有|能|限|改|換|要)|唯[一獨]|例外|照舊|維持|照常|不[改動變換用]|沒[改動換變]|依舊|一樣|才改|照原|除了|其他|其餘|比照",
    "異動": r"更[正動新]|[說打寫看抄]錯|換[成掉回去到給來]|改[成為用回放給找叫在去由到拿變走]|[改換]了|定[案稿]|敲定|確定|拍板|改口|改主意|後來|最後|現[在行]|以.{0,9}為準|照[他她你我]|重[排訂來]|算了|算數|[臨突]時|改由|挪到|搬[去到]|移到|取代|頂[替上]|代[理班他她]|補[上位]|頂[。了，]|對調|調[換動]|[互交]換|反過來|顛倒|調過來|[第上下].{0,3}版",
    "起點": r"第[一1]|原[稿先來始本]|當初|起初|一開始|先[排用放把]|最[初早]|輪[流值班]|順序|一輪|從頭|照順|依序|排[班好]|本來|開頭|平時|舊[稿版表]",
    "實況": r"剛[才剛]|今天|已[經經收交到]|確實|真的|實際|親[口眼手自]|結果|[交做收送跑貼寄接處]完|簽[名收]|收到|到[帳貨場]|入帳|通知|回覆|回報|量過|回電|回信|有看到|確認過|傳來|說了|後面|有[講說回到]",
    "承接": ACCEPT
    + r"|那[一件句個份天筆班次時張套邊箱組款本]|剛[剛才]|這[一件句個份天筆班次時張套邊箱組款本]|上[次面]|前者|後者|照辦|同一|上面|前面|[他她它]的|跟著|一併",
}
SWAP = r"對調|調換|[互交]換|互調|位置.{0,3}換|顛倒|掉換"
SUB = r"頂[替上，。]|代[班他她]|補位|請假|接替|代替|換人|改由|代為|代打"
ORDER = r"輪[到流值]|下一[通班輪]|排到|輪誰|排班"
DENY = r"無關|兩回事|不相干|別混|不影響|另外一[張個台份]|另[一外]台|不算在|別搞混|分開算|看錯|聽錯|搞錯|非同一"
NONTARGET = (
    r"另外|那個，|對了|順便|題外|順帶|先不管|另外一|別的|隔壁|旁邊|還有那|這不關|晚點再|另一|其他組"
)
DECIDE = r"定[案了稿]|決[定議]|拍板|敲定|確定|定下|最後|算[不數]|說好|有[沒說要]|採[納用]|選[定了]|同意|作[數準]|結論|到底|用哪|誰來|現在|最終"
ACCURATE = r"究竟|確定|實[際際在]|真[的正]|已[經否]|現在|有沒有|到底|事實|成立|符合|現場|完成"


def norm(s):
    return unicodedata.normalize("NFKC", s).casefold()


def focus(q):
    return re.split(
        "只[要回答寫填給]|直接回|不確定就|不知道就|沒講清楚|不清楚就|資料不夠|沒[說定]就|沒有就",
        re.sub("^【[^】]+】", "", q),
    )[0]


def grams(s):
    return {
        w
        for w in units(norm(s))
        if not has(
            "^(?:有說|到誰|誰來|後來|答案|確定|幾個|哪一|最後|有沒|到底|怎樣|那天|什麼|什麽|我還|知道|說是|改成|名稱|代碼|那時|那是|改了|要用|直接|只要|的時|再來|不知|哪裡|到哪|來的|但是|就是|一下|後的|想問|到底|的是|就好|現在|其他|有講|你幫|第一個)$",
            w,
        )
    }


def cut(msg):
    # Never split a table or a quoted span into a misleading orphan.
    if has(r"\n|\\n|「|『|“|”|[()（）]|[；;]", msg):
        yield 0, len(msg)
        return
    for m in re.finditer(r"[^。！？!?]+[。！？!?]*|[。！？!?]+", msg):
        if m[0].strip():
            yield m.start(), m.end()


def layout(s):
    # Descriptive list entries. Identify a shared column label and unlike subjects.
    m = re.fullmatch(
        r"([^。；!?！？\n]{1,35}?)([\u4e00-\u9fff]{2,9})(?:是|為|用|填)[ ]*([a-zA-Z0-9_-]{4,})(?:[，。].{0,8})?",
        s,
    )
    if not m or not re.search("[a-zA-Z]", m[3]):
        return ""
    return re.split(
        r"第[一二三四五六七八九十百0-9]+[項批箱件筆號份組]|[的，、]", s[: m.start(3)].strip()[:-1]
    )[-1]


def linked(query, leaves):
    """Protect transitive references (including a named alias on the RHS).
    Do not propagate the shared labels of a repetitive list as new entity names.
    """
    labels = Counter(layout(x["quote"]) for x in leaves)
    sets = []
    starts = set()
    for i, x in enumerate(leaves):
        s = x["quote"]
        s = re.sub("^(?:那個|還有那筆|對了|旁邊那一份|順便說一下|另外|欸)[，, ]", "", s)
        label = layout(s)
        if label and labels[label] > 1:
            s = s.replace(label, "")
        terms = grams(s)
        sets.append(terms)
        if (
            x["matches"]
            or x["ids"]
            or has(
                "參[照考]|[看查按]那|同[前上]|取自|查閱|引用|套用|別稱|簡稱|代稱|又名|為準|照辦|比照|對應|俗稱|另稱|沿用|代指",
                s,
            )
        ):
            starts.add(i)
    protected = set(starts)
    # Walk connected terms to fixed point. This is a keep-only safety net.
    pool = set().union(*(sets[i] for i in starts))
    while True:
        old = len(protected)
        for i, g in enumerate(sets):
            if i not in protected and g & pool:
                protected.add(i)
                pool.update(g)
        if old == len(protected):
            break
    return protected


def forecast(q, quotes):
    """Predict loss of evidence functions and collisions, not truth or model certainty."""
    query = focus(q) or q
    qg = grams(query)
    targets = ids(query)
    ask = has(ROLE, query)
    decision = has(DECIDE, query)
    inputs = []
    for idx, (num, who, msg) in enumerate(quotes):
        for start, stop in cut(msg):
            s = msg[start:stop]
            inp = dict(turn=num, part=idx, start=start, stop=stop, speaker=who, quote=s)
            tags = {k for k, v in CUES.items() if has(v, s)}
            terms = grams(s)
            hit = {v for v in targets if at(v).search(s)}
            inp.update(tags=sorted(tags), matches=sorted(terms & qg), ids=sorted(hit))
            inputs.append(inp)
    if not inputs:
        return []
    counts = Counter(t for a in inputs for t in set(a["matches"]))
    related = any(a["matches"] or a["ids"] for a in inputs)
    family = has(ORDER, query) or any(has(SWAP, a["quote"]) for a in inputs)
    facts = []
    domains = []
    fields = Counter(layout(a["quote"]) for a in inputs)

    for i, x in enumerate(inputs):
        s = x["quote"]
        bot = x["speaker"] != "本人"
        tags = set(x["tags"])
        hit = x["matches"]
        anchor = bool(hit or x["ids"])
        token = bool(ids(s))
        dates = set(re.findall("[一二三四五六七八九十0-9]{1,2}月", query))
        otherdates = set(re.findall("[一二三四五六七八九十0-9]{1,2}月", s))
        outdated = (
            dates
            and otherdates
            and not dates & otherdates
            and not has("比|之前|上[一個月]|更[改正]|原本|沿用", query + s)
        )
        intervenes = has(DENY, s) and not has(
            "無關|哪個錯|看錯|影響|兩回事|存放|搞混|看成|誤|錯的|錯認", query
        )
        disjoint = bool(targets and token and not x["ids"])
        extraneous = not anchor and related and (has(NONTARGET, s) or token)
        locked = bool(
            (tags & {"狀態", "規則", "異動", "承接"})
            or bot
            or (family and has(ORDER + "|" + SUB + "|" + SWAP, s))
        )
        risk = bool(
            (intervenes and not has(SWAP + "|" + SUB, s))
            or outdated
            or (disjoint or extraneous)
            and not locked
        )
        # A probable collision is not permission to drop context. Require positive
        # separation, no dependencies and no shared query terms for automatic elision.
        x["omit_safe"] = bool(
            extraneous
            and not locked
            and token
            and not has(
                r"\n|\\n|[「」]|[；;]|提案|應該|可能|候選|備用|另有|替代|假如|跟著|原[來稿本]|還是|但是|因為|有誤|採用|提議|注意|補充|以[後前]|^[^，。]{0,5}但|跟|那筆以|不是|下次",
                s,
            )
            and has(NONTARGET, s)
            and not disjoint
            and not bot
        )
        roles = set()
        if not risk:
            roles.update("對象/" + m for m in hit)
            roles.update("編號/" + t for t in x["ids"])
            for t in tags:
                if t in ("狀態", "異動", "規則", "實況", "起點", "承接"):
                    roles.add(t + ("/" + str(i) if locked or family else ""))
            if bot and (ask or any(has(ACCEPT, a["quote"]) for a in inputs)):
                roles.add("發言/" + str(i))
            if family and has(SUB + "|" + SWAP + "|" + ORDER, s):
                roles.add("順序/" + str(i))
        field = layout(s)
        if (
            field
            and len(field) >= 2
            and fields[field] >= 2
            and len(inputs) >= 4
            and related
            and not anchor
            and not bot
            and not tags & {"狀態", "規則", "異動", "實況"}
            and not has(
                "原[先本來稿]|相同|沿用|作為|再給|以[前後]|延用|期[間限]|除了|全[部都]|暫時|先用|還有一個條件|才對|不|別|[問嗎？?]|[「」]|或是|備用|失效|順序|替代|補充|同上|比照",
                s,
            )
            and not has(
                "全部|所有|哪些|整理|比較|相同|各[自個]|幾[筆個份]|依序|多少[個筆]|整[批組]|另[外一]|[上下]一[個筆]|其[他餘]|照順序",
                query,
            )
        ):
            risk = True
            x["omit_safe"] = True
        x["risk"] = risk
        x["weight"] = round(
            sum(1 / counts[t] for t in hit)
            + len(x["ids"]) * 3
            + 3 * int("狀態" in tags and decision)
            + 2 * int("規則" in tags)
            + 2 * int("異動" in tags)
            + 4 * int(bot and bool(roles))
            + 4 * int(family and has(SWAP + "|" + SUB, s))
            + 1.5 * int("實況" in tags)
            + int("起點" in tags)
            + int("承接" in tags),
            3,
        )
        domains.append(roles)
        facts.append(norm(s).strip("。，！？!? "))
    # Analytical leave-one-out. A second literal copy by the same speaker supplies
    # identical content (but is never treated as independent corroboration).
    protected = linked(query, inputs)
    for i, x in enumerate(inputs):
        x["linked"] = i in protected
        if i in protected:
            x["omit_safe"] = False
            if not (x["matches"] or x["ids"]):
                x["risk"] = False
                domains[i].add("引用/" + str(i))
    totals = Counter(z for r in domains for z in r)
    repeats = Counter((x["speaker"], f) for x, f in zip(inputs, facts))
    for i, x in enumerate(inputs):
        loss = sorted({r.split("/")[0] for r in domains[i] if totals[r] == 1})
        if repeats[(x["speaker"], facts[i])] > 1:
            loss = []
        x["loss"] = loss
        x["class"] = "干擾候選" if x["risk"] else "缺句風險" if loss else "未分明"
        if x["risk"] and x["matches"]:
            x["omit_safe"] = False
        x["sha"] = hashlib.sha256(x["quote"].encode()).hexdigest()
    return inputs


def exposure(q, base, extra):
    """Predict competition for the same answer slot independently of support.
    No removal follows from this estimate. A correction can score very high.
    """
    query = focus(q)
    premise = "\n".join(base)
    normq = grams(query)
    ng = grams(extra)
    context = grams(premise)
    hits = sorted(ng & normq)
    shared = sorted((ng & context) - normq)
    codes = set(ids(query))
    others = set(ids(extra))
    common = sorted(codes & others)
    sets = [
        r"編號|代號|序號|訂單|單號|標籤|[A-Z]\d{2,}",
        r"誰|人選|接[手班]|負責|人名|代班|姓|找誰|聯[絡繫]|交給|換人",
        r"在哪|哪[間邊裡一桌個區層站]|放[到在]|地點|地址|會場|倉庫|[樓區館店站廠室]",
        r"何時|哪天|幾[點時分月日號]|日期|時[刻間]|期限|星期|[早晚]上|[上下]午|[零一二三四五六七八九十\d]+(?:點|日|月|號|時|分)|週[一二三四五六日]|今天|明天|昨天",
        r"幾[份個組本張箱筆]|數[字量]|多少|[零一二三四五六七八九十\d]+(?:份|個|組|本|張|箱|筆|元|萬|件|台)",
        r"顏色|色系|色調|[紅黃綠白黑藍紫青灰橘]色|用色",
        r"檔[名案]|[.][a-zA-Z]{2,4}\b|資料夾|路徑|名字|標題|名稱|叫什麼",
        r"決定|拍板|採用|建議|候選|提案|定[案稿]|撤回|同意|確認|可以了",
        r"原來|原先|舊[表版]|新版|現行|最後|前一|最初|之前|以前|更正|作廢|取消|過期",
    ]
    overlaps = [i for i, k in enumerate(sets) if has(k, query) and has(k, extra)]
    scalar = bool(
        re.search(r"\d|[一二三四五六七八九十]+(?:[點件樓份個張天箱筆號])|「[^」]+」", extra)
    )

    def cn(s):
        return set(re.findall("[一-鿿]", s)) - set(
            "的嗎要我跟有你 是他那再個改上上下當之前到幫什麼一下哪這裡不沒在呢誰最把和們說訂用是了可還就多怎會先過他可以現在已經確認剛剛啦才"
        )

    singles = len(cn(query) & cn(extra))
    cross = len(cn(premise) & cn(extra))
    strength = (
        3 * min(4, len(hits))
        + 1.4 * min(5, len(shared))
        + 3 * min(2, len(common))
        + 1.8 * len(overlaps)
        + 0.55 * min(4, singles)
        + 0.3 * min(6, cross)
        + 0.35 * scalar
    )
    return dict(score=round(strength, 2), query=hits, shared=shared, fields=overlaps, codes=common)
