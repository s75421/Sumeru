"""Scope, verify and shorten the 3.7 history channel. Never infer a value from a summary."""

import json
import re

from sumeru.conversation.ledger import active_row, history, window
from sumeru.conversation.seals import trust

KEY = "歷史摘錄（依先後，編號可回查）"
VALUES = "如本輪只需原文中的值，按對象取引號內文，勿連同整句交件"
PENDING = "未定|未決|還沒|尚未|不要當|不確定|先別|撤[銷回]|取消|未核|作廢|先不|討論|沒[有說]|沒說|不算|只是|暫緩|不採|不代表|別用|不[要是用]|停用|沒定"
COND = "如果|只有|除非|才[能會用]|才改|否則|除外|例外|條件|一律|除了|才算|暫時|僅限|只限|的話|以外|除[了非]|不能|但[是要只]|先[別不]"
CHANGE = "照舊|不變|別動|其餘|不影響|維持|改成|改為|改用|更正|剛才|剛剛|[說寫打]錯|重訂|改回|確定|換成|後來|另[外一]|定案|上面|前面|以.+為準"
BOT = "你.{0,9}(?:提|說|建議|列|想|答|寫|推薦|給|講|選|猜)|助手|助理|方案|建議|備選|你原本"
TEST = "[?？]|[呢嗎嘛]$"
RECALL = "前面|現在|那[個份本次]?|有沒有|最初|上次|剛[才剛]|之前|一開始|接著|接下來|照舊|說過|還記得|記錄|記得|我[說講提]|原先|舊[表檔版]|改|先前|原本|後來|第.{1,2}[項個站本筆]|誰|哪|什麼|多少|當時|對嗎|確定|提過|決定|約好|留下|安排|要用|還是"


def ids(q):
    return list(
        dict.fromkeys(
            m[0]
            for m in re.finditer(r"[a-zA-Z0-9]+(?:[-_][a-zA-Z0-9]+)*", q)
            if len(m[0]) >= 2 and re.search("[0-9]", m[0]) and re.search("[a-zA-Z]", m[0])
        )
    )[:6]


def at(key):
    return re.compile(r"(?:(?<![0-9A-Za-z_-])|(?<=\\n))" + re.escape(key) + r"(?![0-9A-Za-z_-])")


def has(pat, s):
    return bool(re.search(pat, s))


SEP = re.compile(r"\r?\n|\\n|[;；]")


def sides(q):
    return set(re.findall("([新舊])(?:交接|清單|版|資料|對照|報|名冊)?表", q))


def table_guide(c, pool, q, targets, patterns):
    yes = set()
    for clause in re.split("[，,。！？；;]", q):
        if len(sides(clause)) > 1:
            return
        if has(
            "不用|別用|不要|不看|先不|不管|不算|不查|別管|不能|忽略|不是|別拿|排除|不必|無關|不問|別看",
            clause,
        ):
            continue
        yes.update(sides(clause))
    if len(targets) != 1 or len(yes) != 1:
        return
    side = yes.pop()
    packets = []
    legacy = False
    for x in pool:
        r = x["row"]
        msg = x["text"]
        if r["kind"] != "user" or x["asked"]:
            continue
        if has(
            "撤回|撤銷|全.{0,2}作廢|不能用|全部取消|整[份張個]取消|不採用|取消了|不要用了|表.{0,5}作廢",
            msg,
        ) and not (has("^.{0,12}表[（(]作廢[）)]", msg) and len(SEP.split(msg)) > 1):
            return
        parts = SEP.split(msg)
        head = parts[0]
        label = sides(head)
        if (
            len(parts) > 1
            and label
            and len(head) <= 130
            and not has("不是|別把|不算|不叫|假[如設]|範例|舉例", head)
        ):
            if len(label) > 1:
                return
            if side not in label:
                continue
            if trust(c, r) == "damaged":
                return {"判讀": "表格校驗失敗，現在不能確認。"}
            if any(
                has("作廢|取消|撤回|例外|更正|條件|改為|以.+為準|停用|此表", s) for s in parts[1:]
            ):
                return
            if has("作廢|取消|撤回|例外|條件|無效|沒定|有誤", head):
                return
            found = [line for line in parts[1:] if patterns[0].search(line)]
            legacy |= trust(c, r) == "legacy"
            packets.append((r["id"], head, found))
        elif (x["matches"] and not has("無關|兩回事|表（作廢）", msg)) or (
            not x["matches"]
            and (side + "表" in msg or "這份表" in msg or "兩份表" in msg)
            and has(CHANGE + "|" + PENDING + "|" + COND, msg)
        ):
            return
    if not packets or len(packets) > 4:
        return
    excerpt = []
    for num, head, values in packets:
        excerpt.append([num, "本人", head])
        for line in values:
            excerpt.append([num, "本人", line])
    if sum(len(s) for _, _, s in excerpt) > 1600:
        return
    values = [s for _, _, lines in packets for s in lines]
    if not values:
        rule = "這些表沒有找到完整代號。別拿別的表代答。"
        if has("不知道", q) and has("只回|只要|直接回|就回", q):
            rule += "依本輪的簡答要求，沒找到時只回「不知道」，不加句號或解釋。"
    elif len(packets) > 1 or len(values) > 1:
        rule = "有多張表或多筆。若內容不一致又無法區分，就不能選。"
    else:
        rule = "對準代號，只看題目要的那一欄。"
    if legacy:
        rule += "有舊紀錄未留校驗值。"
    return {
        "判讀": f"問的是{side}表。" + rule + "以下是原文節錄。沒有根據就說不知道。",
        KEY: excerpt,
    }


def clear(ctx, why=""):
    out = {k: v for k, v in ctx.items() if k not in (KEY, VALUES, "判讀")}
    if why:
        out["判讀"] = why
    return out


def propose(c, root, epoch, e, ctx):
    """Only alter the conversation excerpts. Preserve job receipts and 3.7 verification."""
    q = e["text"]
    scope = window(c, root)
    if not (epoch or e.get("long") or len(scope) > 1 or ctx.get(KEY)):
        return ctx
    if not ctx.get(KEY) and ctx:
        return ctx
    query = re.sub(r"^【[^】]*】", "", q)
    targets = ids(query)
    patterns = [at(k) for k in targets]
    if not ctx and not (patterns or has(RECALL, query)):
        return ctx
    if not patterns and not has(RECALL, query) and len(query) > 260:
        return ctx
    selects = {i for i, *_ in ctx.get(KEY, [])}
    ask_bot = has(BOT, query) or any(s != "本人" for _, s, _ in ctx.get(KEY, []))
    project = e.get("project") or "一般"
    meaningful = re.split("只[要回答寫]|直接回|不確定就|不知道就", query)[0]
    decision = has("決定|定案|決議|確定|最後|拍板|說好|選了|結論|同意|採用|選定", meaningful)
    rows = []
    for kind in ("user", "assistant") if ask_bot else ("user",):
        searchq = " ".join(["n" + t for t in targets] + [q]) if targets else q
        if decision and not targets:
            searchq += " 還沒決定 尚未定案 未決 取消 撤回"
        rows += history(c, scope, kind, 64, searchq, e["turn"])
    # A user's explicit reference to an assistant proposal requires both turns.
    adopted = [
        r
        for r in rows
        if r["kind"] == "user"
        and r["id"] in selects
        and has(
            "你.{0,8}(建議|提的|說的|想的|推薦|方案|剛提|給的|改的|那個)",
            json.loads(r["body"])["text"],
        )
    ]
    if adopted and not ask_bot:
        suggestions = history(c, scope, "assistant", 64, q, e["turn"])
        accepted = {}
        for u in adopted:
            before = [
                a
                for a in suggestions
                if a["id"] < u["id"] and (a["project"] or "一般") == (u["project"] or "一般")
            ]
            for a in before[-2:]:
                accepted[a["id"]] = a
        if accepted:
            ask_bot = True
            rows.extend(accepted.values())
            selects.update(accepted)
    rows.sort(key=lambda r: r["id"])
    names = {x["project"] for x in rows if x["project"] and x["project"] != "一般"}
    if project == "一般":
        named = {n for n in names if n in query}
        if len(named) == 1:
            project = named.pop()
        elif len(named) > 1:
            return clear(ctx, "問題涉及多個案子。先分開查各案，不要把資料混在一起。")
    pool = []
    hits = set()
    for r in rows:
        group = r["project"] or "一般"
        if project != "一般" and group != project:
            continue
        msg = json.loads(r["body"])["text"]
        if not msg:
            continue
        matches = {t for t, p in zip(targets, patterns) if p.search(msg)}
        x = dict(
            row=r,
            text=msg,
            group=group,
            matches=matches,
            asked=has(TEST, msg.strip()) and r["kind"] == "user",
        )
        if not x["asked"] and (matches or r["id"] in selects):
            hits.add(group)
        pool.append(x)
    if not pool:
        return clear(ctx, "這個案子沒有找到可核對的原話。不要猜。") if ctx.get(KEY) else ctx
    if project == "一般" and len(hits) > 1:
        # Even a unique matching code is not evidence of which project the user meant.
        return clear(ctx, "有不同案子的紀錄，請先確認案名。現在不能確定。")
    if hits:
        pool = [x for x in pool if x["group"] in hits]
    if not hits and len({x["group"] for x in pool}) > 1:
        return clear(ctx, "請先確認案名。")
    if patterns and not ask_bot:
        guide = table_guide(c, pool, query, targets, patterns)
        if guide:
            if KEY in guide:
                return guide
            return {**clear(ctx), **guide}
    return ctx


def refine(c, root, epoch, e, ctx):
    """Deployment selector. Never rewrite general dialogue for a shorter prompt.

    Keep the earlier conversational evidence, including corrections and multiple
    entities. The isolated proposal remains available for counterfactual tests.
    """
    scope = window(c, root)
    for num, *_ in ctx.get(KEY, []):
        r = c.execute("SELECT * FROM agent37 WHERE id=?", (num,)).fetchone()
        if (
            not r
            or not any(r["root"] == src and num <= upper for src, upper in scope)
            or not active_row(c, r)
            or trust(c, r) == "damaged"
        ):
            return clear(ctx, "找不到可核對的原件或校驗值不合，先不要猜。")
    q = e["text"]
    if not sides(q) or len(ids(q)) != 1 or not ctx.get(KEY) or has(BOT, q):
        return ctx
    if any(k not in (KEY, "判讀") for k in ctx):
        return ctx
    candidate = propose(c, root, epoch, e, ctx)
    if candidate is ctx:
        return ctx
    # A projection must be traceable and strictly smaller. Keep non-table cues
    # intact when the proposal did not resolve a specific table.
    if not candidate.get(KEY) or not candidate.get("判讀", "").startswith("問的是"):
        return ctx
    if len(json.dumps(candidate, ensure_ascii=False)) >= len(json.dumps(ctx, ensure_ascii=False)):
        return ctx
    return candidate
