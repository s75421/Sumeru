"""3.9. Preserve source identity. Uncertain loss predictions keep the original turns."""

import json
import re

from sumeru.context.tables import KEY, clear, has, ids
from sumeru.context.tables import refine as select_table
from sumeru.conversation.continuity import chunks
from sumeru.conversation.ledger import history, window
from sumeru.conversation.seals import trust

from .lens import (
    ACCEPT,
    DECIDE,
    ORDER,
    ROLE,
    SUB,
    SWAP,
    focus,
    forecast,
    grams,
)

UNSET = r"還沒[決定選想說講好拍核確認回給敲挑簽]|未[定決]|擱著|等我決定|還不確定|沒[說定]要|沒有決定|再[想議]|沒有拍板|先別定|作廢|全部撤回"


def nearby(c, scope, e, q, proj):
    # Empty recall needs positive grounding: a question cue plus character or
    # domain overlap and an explicit recent sequence. Never guess a new subject.
    main = focus(q)
    if not has("哪|多少|怎麼|誰|幾|什麼|那張|那份|當時|後來|剛剛", main):
        return []
    if len(main) > 105 or ids(main):
        return []
    recent = history(c, scope, "user", 7, "", e["turn"])
    if not 2 <= len(recent) <= 6 or any((r["project"] or "一般") != proj for r in recent):
        return []
    notes = []
    for r in recent:
        v = json.loads(r["body"]).get("text", "")
        if not v or len(v) > 230 or trust(c, r) == "damaged":
            return []
        notes.append([r["id"], "本人", v])
    s = " ".join(x[2] for x in notes)
    common = (set(re.findall("[一-鿿]", main)) & set(s)) - set(
        "的上下有也我你他不現個到來那把剛後哪麼時是沒什這次再就啦幾幫先要誰想看還做一在之問"
    )
    classes = [
        r"貨|物流|運單|快遞|送達|掃描|包裹|配送|簽收|宅配",
        r"流程|順序|插在|原本|下一|上一|之前|之後|接著|接下來|然後|緊接",
        r"班|輪值|交接|輪到|代[理打]",
        r"檔名|原稿|草稿|檔案|版[次本]|檔[名案]",
    ]
    overlap = any(has(pat, main) and has(pat, s) for pat in classes)
    if (
        overlap and len(common) >= 1 or overlap and has("這[批份張次筆頁]|那[批份張次筆頁]", main)
    ) and has("原本|先|最[早前後晚下上]|時間|接著|插在|已經|然後|後來|剛才|前面|那時|當時", s):
        return notes
    return []


def collect(c, root, e, quotes):
    q = e["text"]
    main = focus(q)
    proj = e.get("project") or "一般"
    ask = has(ROLE, main) and (
        has(
            "你.{0,12}(?:前|當時|剛|之前|那|說過|原|提過|最|第一|第二|縮短|給的|提的|建議|改寫|講的|寫的|有說|回答|想的|改的|列的|推薦)|助手|助理|怎麼寫|哪句|怎麼說|你說|你提|你改|你寫|你給|你剛",
            main,
        )
        or any(w != "本人" for _, w, _ in quotes)
    )
    if not quotes:
        quotes = nearby(c, window(c, root), e, q, proj)
    wants = has(DECIDE, main)
    link = r"你(?:的|原本|剛|提的|前面).{0,5}(?:兩|三|方案|提議|建議|主意|方法|計畫|選項|排法)|就照這[個樣]|第.{1,2}次這個|就用後者|選前者|我說收到只是|先聽你的|先前排第"
    references = [j for j, w, s in quotes if w == "本人" and has(link, s)]
    adopted = [
        num
        for num, who, s in quotes
        if who == "本人"
        and has(ACCEPT, s)
        and not has("你.{0,4}幫我|請你|可以.{0,3}嗎|想[一兩幾]個|先提|幫忙|能不能|你再", s)
    ]
    # A short question may need a lookup table in the other speaker's turn.
    # Keep the two roles explicit, including the distinction between report and decision.
    joint = bool(
        quotes
        and len(main) < 160
        and has(
            "誰|哪|什麼|幾|多少|那[個位條一張包支顆筆份邊些時篇家]|我說|怎麼|剛[才剛]|上次|[前後]來|名稱|叫做|之前|編號|接著|接下來|記得|[？?]",
            main,
        )
    )
    if not (
        joint
        or ask
        or adopted
        or references
        or (wants and quotes and not any(has(UNSET, s) for _, _, s in quotes))
    ):
        return quotes

    def same(r):
        return (r["project"] or "一般") == proj

    scope = window(c, root)
    known = {num for num, *_ in quotes}
    # Never take a bridge across distinct case names or outside the active owner/window.
    if any(
        not same(c.execute("SELECT project FROM agent37 where id=?", (i,)).fetchone())
        for i in known
    ):
        return quotes
    add = []
    if joint or ask or adopted or references:
        bots = history(c, scope, "assistant", 12, q, e["turn"])
        eligible = []
        raw = []
        for a in bots:
            if not same(a):
                continue
            b = json.loads(a["body"])
            s = b.get("text", "")
            if s or b.get("truncated"):
                raw.append(a["id"])
            if not s or b.get("truncated") or len(s) > 520:
                continue
            if trust(c, a) == "damaged":
                continue
            eligible.append([a["id"], "助手說法未驗", s])
        intact = {z[0] for z in eligible}
        if ask and raw and raw[-1] not in intact:
            return None
        if joint and not adopted and not references and eligible:
            # Use both directions (question -> person and person -> description).
            # A missing latest proposal must never authorize falling back to the earlier one.
            span = [i for i, w, _ in quotes if w == "本人"]
            people = [re.sub("^【[^】]+】", "", s) for i, w, s in quotes if w == "本人"]
            keyterms = grams(main)
            context = set().union(*(grams(s) for s in people))
            explicit = proj != "一般"
            short = bool(
                span and len(people) <= 6 and max(span) - min(span) <= 22 and len(raw) <= 4
            )
            cues = has(
                "剛|之前|上次|現[在況]|當[時初]|後來|最[後新慢快]|原本|哪[個一位]|那[個位條一張包支顆筆份邊張]|叫什麼|照[我那約盤規]|接著|下一|進度|狀[況態]|條件|規則|多少|幾|是誰|找誰|哪裡|哪[一個]|哪[張天種]|哪.{0,3}了",
                main,
            )
            spatial = r"頭尾|首尾|前[後段面半]|後[段面半]|第.{1,2}[個件項批段]|第一|中間|最後一|最[左右]|隔壁|旁邊|倒數"
            cues = (
                cues or has(spatial, "\n".join(people)) and has("哪|什麼|誰|這次|那個|我要", main)
            )
            selected = []
            # Keep a bounded chain. Do not equate a high similarity score with approval.
            anchored = set(context) | keyterms
            for i, w, s in eligible:
                if not span or len(s) > 320 or not (min(span) - 5 <= i <= max(span) + 6):
                    continue
                if any(r > i and r not in intact for r in raw):
                    continue
                if re.fullmatch(
                    "(?:[好嗯喔]|好[的啊哦]|了解|明白|知道了|收到|沒問題|記住了|記下了)[。！!？? ]*",
                    s.strip(),
                ):
                    continue
                terms = grams(s)
                overlap = terms & anchored
                strength = len(overlap) + 2 * len(terms & keyterms)
                if short and (
                    overlap
                    or (cues and explicit)
                    or has(
                        "選[第前後]|你的|照你的|兩種|候選|那一位|他[的說]|她[的說]|那台",
                        "".join(people),
                    )
                ):
                    selected.append((strength, i, w, s))
                elif strength >= 3:
                    selected.append((strength, i, w, s))
            joined = sorted(selected, reverse=True)[:2]
            if sum(len(x[3]) for x in joined) <= 440:
                add.extend([i, w, s] for _, i, w, s in joined)

        if ask:
            # Prefer topical matches and the most recent answer, e.g. successive edits.
            candidates = sorted(
                eligible, key=lambda z: (len(grams(main) & grams(z[2])), z[0]), reverse=True
            )
            if eligible and (
                quotes
                or grams(eligible[-1][2]) & grams(main)
                or has(
                    "你.{0,12}(幫我|改|寫|縮|給|想|提|講|說|答|回).{0,12}(那|句|名|字|什麼|哪|原|怎麼|第)",
                    main,
                )
            ):
                add += eligible[-1:] + candidates[:1]
        for num in (adopted + references)[-3:]:
            prior = [i for i in raw if i < num]
            if not prior and num not in adopted:
                continue
            if not prior or prior[-1] not in intact or num - prior[-1] > 16:
                return None
            add += [a for a in eligible if a[0] == prior[-1]]
            msg = next(s for i, w, s in quotes if i == num)
            # Explicit backward reference can skip an intervening reply. Preserve both.
            if (
                has(r"備案|先前|之前|第二次|前一|兩種|兩次|原先|第[一二]個|前者|後者", msg)
                and len(prior) > 1
            ):
                prior_candidate = next((a for a in eligible if a[0] == prior[-2]), None)
                if (
                    prior_candidate
                    and num - prior[-2] <= 18
                    and (has("第二次|兩次", msg) or grams(prior_candidate[2]) & grams(msg + main))
                ):
                    add.append(prior_candidate)
    if wants and quotes and len(quotes) >= 1 and not any(has(UNSET, s) for _, _, s in quotes):
        users = history(
            c,
            scope,
            "user",
            64,
            "還沒決定 尚未定案 未決 等我決定 先擱著 沒有決定 還沒選",
            e["turn"],
        )
        anchors = [j for j, w, s in quotes if w == "本人" and grams(main) & grams(s)]
        fits = []
        proposals = []
        if anchors:
            for a in history(c, scope, "assistant", 18, main, e["turn"]):
                if not same(a) or a["id"] < min(anchors):
                    continue
                msg = json.loads(a["body"])
                if (
                    not msg.get("text")
                    or msg.get("truncated")
                    or len(msg["text"]) > 460
                    or trust(c, a) == "damaged"
                ):
                    continue
                if grams(main) & grams(msg["text"]):
                    proposals.append((a["id"], grams(msg["text"])))

        for a in users:
            if not same(a) or a["id"] in known:
                continue
            s = json.loads(a["body"])["text"]
            if not has(UNSET, s) or len(s) > 220 or has(r"[?？]", s):
                continue
            if ids(s) and not set(ids(s)) & set(ids(main)):
                continue
            match = bool(grams(main) & grams(s))
            # Bridge a later pronoun-only decision through shared items of the assistant's
            # earlier proposal, rather than attaching any recent 'not decided' to a task.
            joined = any(
                num < a["id"] and len((terms & grams(s)) - grams(main)) >= 2
                for num, terms in proposals
            )
            if match or (joined and not ids(main)):
                if trust(c, a) != "damaged":
                    fits.append([a["id"], "本人", s])
        if len(fits) == 1:
            add += fits
    out = list(quotes)
    for a in add:
        if a[0] not in known and sum(len(s) for _, _, s in out) + len(a[2]) <= 2200:
            out.append(a)
            known.add(a[0])
    return sorted(out, key=lambda a: a[0])


def cues(q, quotes):
    main = focus(q)
    text = "\n".join(s for _, _, s in quotes)
    bot = any(w != "本人" for _, w, _ in quotes)
    hints = []
    if (
        bot
        and has(ROLE, main)
        and has(r"說|想的|講|寫|縮|提|答|建議|改的|你給|你那|助手|助理", main)
    ):
        refs = "、".join("#" + str(i) for i, w, _ in quotes if w != "本人")
        hints.append(
            "助手原話在" + refs + "。問的是改寫當時回的文字，可以直接引用。"
            if has("縮|改寫|重寫|重取|短一點|精簡", main)
            else "分清助手提議和本人採用。若問助手原話，查" + refs + "。"
        )
    elif bot and has(ACCEPT, text):
        hints.append("按本人指定的選項或備案往前找。只有本人明確採用才算定案。")
    elif bot:
        hints.append(
            "查過去的紀錄時，把助手當時回報的資料與本人的指示對起來。建議不算決定，舊回報不保證現況。"
        )
    rule = has(
        "(?:原先|原本|原來|舊的?|原定|最初|一開始).{0,4}(?:規則|規定|約定|辦法|條件|算法|方法|標準|分法|流程|做法)",
        main,
    )
    if rule:
        hints.append("沿用的是判斷規則。先核對題目指定時間的實際情況，再套那條規則。")
    elif has(r"上上(?:一|個)?版|前前(?:一|個)?版|倒數第[三3]版|往前兩版", main):
        hints.append("從最後一版退兩次。總版數減二才是上上版。")
    elif has(r"上[一個]?版|前[一個]?版|倒數第[二2]版", main):
        hints.append("先定位題目說的版本，再往前退一版。總數說明不算改版。")
    elif has(
        "(?:收回|換掉|改口|改掉|[改換更]正?|搬走|調整|轉交|移交|變動|取消|撤回).{0,4}[之以]?前|原先|原本|最[早初]|一開始|起初",
        main,
    ):
        hints.append("問的是之前。先定位那次變動，再讀變動前的紀錄。")
    pre = not rule and has(
        r"本來|原先|原[本來]|以前|最初|當初|最早|一開始|之前|(?:交換|對調|互換|更正|代班|請假|換班)前",
        main,
    )
    conditional = has(
        r"(?:沒有?|未|不[要必會是用]?|別|先[不別])[^，。]{0,8}(?:"
        + SWAP
        + r")|暫停|假[如使設]|如果|要是|除非|等到|才會|可能|還要|可以嗎|作廢|取消|撤[回銷]|沒定|討論|建議|問[我你]|沒(?:有)?生效|不[算行]|沒成",
        " ".join(p for p in re.split("[。！？]", text) if has(SWAP, p)),
    )
    if has("插在|插[入到]|加在|插進|穿插", text) and has(
        "之[前後]|緊接|接[著下]|下一|上一|[先後]做|第[一二三]|順序", main
    ):
        hints.append("先把新增那一步排進去，再從新順序找前後相鄰的項目。")
    if has(SWAP, text) and not (pre or conditional):
        hints.append(
            "把指定的兩格互換。問其中一格，去另一格找原值。"
            if not has("不[要是必]?對調|沒[有]?互換|沒交換|不用交換", text)
            else "先核對互換有沒有生效。"
        )
    if not pre and (
        has(SUB, text)
        or has(ORDER, main + text)
        and has("班|接[電完]|輪[流值]|請假|下一通|誰接|[他她]那一|排到誰", main + text)
    ):
        hints.append(
            "按原順序走到題目要的那一班，再看那個人有沒有被代班。"
            if has(ORDER, main + text)
            else "算出接手的人，再查他後來有沒有被替換。"
        )
    if has(r"第.{1,2}[位個項欄把]", main) and has("只[改換動]|其[他餘].{0,4}[動變舊]", text):
        slot = re.search(r"第.{1,2}?[位個項欄把]", main)[0]
        hints.append("要的是" + slot + "。如果只換別的位置，請抄" + slot + "原本的值。")
    if bot and has(r"挑[甲乙丙丁]|選[甲乙丙丁]|方案[甲乙丙丁]|第[一二三]案", text):
        hints.append("先對照選項。如果問的是名稱或做法，回答選項的內容。")
    if has(r"如果|要是|假[如使設]|倘若|萬一", main):
        hints.append("題目假設成立。若該對象符合例外，就用例外。其餘才照平常。")
    elif has(
        "待補|未填|空白|沒填|沒回|沒看|還沒查|未核|還沒確認|答應|口頭|沒消息|沒通知|沒看到|沒收到|沒證據|未[知驗]|還沒驗",
        text,
    ):
        hints.append("先看有沒有證據證明條件成立。沒查就不能說有或沒有。未定、待補都不知道。")
    elif has(UNSET, text) and has(DECIDE, main):
        hints.append("找本人最後有沒有定案。只有提議或撤回，仍是未知。")
    if (
        not (pre or conditional)
        and has(SWAP, text)
        and has(SUB, text)
        and has("輪值|值班|請假|代班", text)
    ):
        hints = ["做兩步。互換後只算中間結果，若後來有人代班，再換成代班的人。"]
    if has(r"讀檔|讀取|查表|read_file|讀.{0,12}(清冊|表格|檔案)", q) and has(
        "只[回要給答]|直接[給回]", q
    ):
        hints.append("這輪要查值，就從本輪指定的原檔核對，按題目欄位回答。")
    return hints


def compose(q, quotes, inventory):
    groups = {}
    for x in inventory:
        groups.setdefault(x["part"], []).append(x)
    # Drop only intact, unrelated side notes in a repetitive multi-code batch.
    # No single unsupported pronoun, condition, clause or table cell may be cut.
    drops = [i for i, x in groups.items() if len(x) == 1 and x[0]["omit_safe"]]
    keep = [a for i, a in enumerate(quotes) if i not in drops]
    if len(drops) < 2 or len(keep) < 2 or not any(x["loss"] for x in inventory):
        keep = quotes
    # A pair of independent sentences with the same labelled predicate and
    # mutually exclusive subjects. Require actual, unique subject in the query.
    if (
        len(inventory) == 2
        and not has(
            "參[考照]|指的是|查|看|取自|借用|跟|等於|同[上前]|沿用|見|編[號碼]|轉[去給]|之[前後]|代[號碼]|門禁|等同|依[照據]|照[抄做]|[否如若沒非不非]|另[外一]|同樣|對應|照著|相同|一[致樣]|[交移]給|先後|兩[個邊份]|各自",
            "".join(x["quote"] for x in inventory),
        )
        and not has(
            "其他|另一|各|比較|相同|全部|不同|怎麼改|兩[者個份邊]|還有|依序|分別|不是|不[要看]|別管|除[非了]|以外|先不|不算",
            focus(q),
        )
    ):
        atoms = [x["quote"] for x in inventory]
        forms = [
            re.fullmatch(
                r"([\u4e00-\u9fff]{2,6}?)(?:這邊|那邊)?([\u4e00-\u9fff]{3,15}是)[ ]*([^。，；？!]+)(?:，幫我記著)?。?",
                s,
            )
            for s in atoms
        ]
        if (
            all(forms)
            and forms[0][2] == forms[1][2]
            and all(x["speaker"] == "本人" for x in inventory)
            and not has(
                "換|改|未|除|不是|都|只有|如果|比照|一樣|沒有|舊|新版|主[副從]|或|採用|錯|別|取消|其餘|更正|暫|當時|以前|複製|用上|前者|後者|相反|應該",
                "".join(atoms),
            )
        ):
            yes = [i for i, m in enumerate(forms) if m[1] in focus(q)]
            if (
                len(yes) == 1
                and forms[1 - yes[0]][3] not in focus(q)
                and all(forms[j][1] not in atoms[1 - j] for j in (0, 1))
                and all(
                    re.fullmatch(
                        r"[A-Za-z][0-9]{2,12}|[\u4e00-\u9fff]{2,8}、[\u4e00-\u9fff]{2,8}", m[3]
                    )
                    for m in forms
                )
            ):
                x = inventory[yes[0]]
                keep = [[x["turn"], x["speaker"], x["quote"]]]
    hints = cues(q, keep)
    suffix = (
        "不確定就只回「不知道」，不加標點。"
        if "不知道" in q and has("只[要回答寫填給]|直接回|就[寫回答]|不加標點|別加", q)
        else "沒根據的部分保留未知。"
    )
    if hints:
        hint = "本輪優先。歷史僅供查證。" + "".join(hints[:3]) + suffix
    elif keep != quotes:
        hint = "本輪優先。按對象核對更正與例外。歷史僅供查證。" + suffix
    else:
        hint = ""
    return keep, hint


def original_span(s, actual, q, kind):
    if not s:
        return False
    if s == actual:
        return True
    cap = 900 if kind == "assistant" else 550
    if len(s) > cap + 2 or "…" not in s:
        return False
    return any(
        chunks(actual, q, n) == s for n in {cap, len(s), len(s) - 1, len(s) - 2} if 0 < n <= cap
    )


def refine(c, root, epoch, e, ctx):
    base = select_table(c, root, epoch, e, ctx)
    if base is not ctx or any(k not in (KEY, "判讀") for k in base):
        return base
    if not base.get(KEY) and (base or not (epoch or e.get("long") or len(window(c, root)) > 1)):
        return base
    q = e["text"]
    if len(q) > 1800 or not q.strip():
        return base
    original = base.get(KEY, [])
    try:
        for i, who, s in original:
            row = c.execute("SELECT * FROM agent37 WHERE id=?", (i,)).fetchone()
            actual = json.loads(row["body"]).get("text", "")
            if (
                who != ("本人" if row["kind"] == "user" else "助手說法未驗")
                or row["kind"] not in ("assistant", "user")
                or not original_span(s, actual, q, row["kind"])
            ):
                return clear(base, "引文或說話者無法核對。")
        quoted = collect(c, root, e, original)
        if quoted is None:
            return {
                KEY: [z for z in original if z[1] == "本人"],
                "判讀": "相關助手原話不完整。別把其他提案當成這一次，缺的部分保留未知。",
            }
        if not quoted:
            return base
        inventory = forecast(q, quoted)
        keep, hint = compose(q, quoted, inventory)
        if not hint and keep == original:
            return base
        package = {
            KEY: keep,
            "判讀": hint
            or base.get("判讀")
            or "本輪優先。助手說過不代表本人採用。未知就說不知道。",
        }
        ask = focus(q)
        if has(ROLE, ask) and has("縮短|改寫|重寫|精簡|縮[成到]|短一點|改短", ask):
            pairs = [
                (a, b)
                for a, b in zip(keep, keep[1:])
                if a[1] == "本人"
                and has("縮短|改寫|重寫|精簡|縮[成到]|短一點|改短", a[2])
                and b[1] != "本人"
                and 0 < b[0] - a[0] <= 3
                and len(b[2]) <= 120
            ]
            if len(pairs) == 1:
                a, b = pairs[0]
                package["改寫原文（出自助手回覆 #" + str(b[0]) + "）"] = b[2]
        code = ids(ask)
        if len(code) == 1 and has(SWAP, ask) and "\n" in "".join(v[-1] for v in keep):
            lines = [
                [i, line]
                for i, w, s in keep
                if w == "本人" and "\n" in s
                for line in s.splitlines()[1:]
                if re.match(r"^\s*" + re.escape(code[0]) + r"[\s,，|/、]", line)
            ]
            if len(lines) == 1:
                package["同號原始列，核對後續異動再答"] = lines[0]
        return package
    except (KeyError, TypeError, ValueError, IndexError, AttributeError):
        # A malformed optional hint must never undo the original trust checks.
        return base
