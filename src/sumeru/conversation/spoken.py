"""Keep user wording separate from decisions. Never infer agreement from an unbound 'yes'."""

import re

from .capture import parse


def followup(q):
    if not isinstance(q, str) or len(q) > 330 or q.startswith(("【", "[")):
        return False
    if re.search(
        r"別查|不要查|不用查|不要找|不用找|不必找|翻譯|改寫|假設|不要記|別記|不用記|只看本題|不要參考|不查記憶",
        q,
    ):
        return False
    if not re.search(
        r"嗎|呢|咧|啥|幹嘛|了沒|要不要|什麼|甚麼|怎麼|怎樣|哪|[?？]|誰|多少|幾[項個次份題分筆天張頁種輪點組]|記不記得|有沒有|是不是|還記得|想不起|忘了|說過啥|說啥|幫我回想",
        q,
    ):
        return False
    if re.search(
        r"誰|哪|幾|為何|為什麼|多少|怎麼|是什麼|甚麼|有沒有|到底|剩下|怎樣", q
    ) and not re.search(
        "天氣|氣溫|新聞|今天星期|現在幾點|現在時間|幫我算|多少錢一|翻成|全世界|地球|查網路|上網", q
    ):
        return True
    return bool(
        re.search(
            r"說的|決定|給我|先前|我|你還|還記得|對了|那個|剛才|剛剛|前面|當時|先前|之前|上次|原本|到底|一樣|講過|說過|原話|那這|有提|說好的|是要|是叫|要放|提過|要求|哪個|是不是|已經|了沒|好了嗎|那要|有沒有|記得|決定|後來|還要|最後|以後|開機|^那|^所以|^一開始|^以後|^對|^先|要看|先拿|要擺|要留|要用|文字|整本|昨天|那時候|怎麼辦",
            q,
        )
    )


def lead(q):
    if not isinstance(q, str) or len(q) > 2400 or q.startswith(("【", "[")):
        return False
    if re.search(
        "不要記錄|不用記|不必記|不要記住|別記|不要收錄|不要保存|不要存|不要記|別存|翻成|譯成|翻譯|改寫|假設|只是假設|[?？]",
        q,
    ):
        return False
    # Clarifications may contain a rhetorical tail. They remain quotes, not accepted facts.
    if len(q) <= 320 and re.search(
        r"我(?:是說|說的是|講的是|指的是|要表達)|只有.{1,20}(?:才|而已)|我再想|我再考慮|以前那個|照舊|還是要|才是|除非|例外|更正|除了|這次的話|只有在|只限|一律|我只是說|剛才說的",
        q,
    ):
        return True
    if (
        4 <= len(q) <= 220
        and not re.search(
            "有沒有|怎麼|怎樣|多少|什麼|哪個|哪種|請問|幫我查|查一下|問一下|如何|是誰|範例|例如|舉例|原話|轉述|作為例子",
            q,
        )
        and re.search(
            r"原先|換|對調|位置|時段|平常|只有|剩下|前面|平時|買|取消|拿|先用|分別|不用|留著|改|例外|約定|說|[一二三四五六七八九十\d](?:個|份|場|輪|張|批|點|分|秒|層|格|號|次|頁|月|天|米|箱|杯|年)|一下|記得|找到|不算|已經|以後|一律|要的|剛剛|下次|後來|原來|決定|不要",
            q,
        )
    ):
        return True
    if (
        3 <= len(q) <= 360
        and not re.search(
            "請問|幫我查|查一下|問一下|哪種|哪個|什麼|甚麼|怎麼|多少|說過嗎|收錄了嗎", q
        )
        and re.search(
            r"我|先|改|現在|之後|決定|只是|打算|等我|等一下|等等|幫我|選|還沒|其實|等到|上次|就好|別把|說過|不對|不用|記得|要用|要給|放在|放到|放進|放回|就是|弄錯|取消|另外|都用|還是|請|交給|改回|維持|原本|叫他|想要|提醒|對了|昨天|明天|目前|這次|不要|暫時|的時候|說要|那個|講的|只有|最近|弄好|那份|那本|那批|可能|好像|已經|說他|說她|習慣",
            q,
        )
    ):
        return True
    return bool(
        re.search(
            r"我(?:是說|是要|才會|是想|不要你|自己換|看過再|還沒|在打|記不住|交代|要求|希望|不要|不想|想要|的意思是|要你|前面說|之前說|剛才說|跟你說|不喜歡|要的是|比較想|說的是)|做不到就|永久維持|一樣(?:請|讓|放|要|用|維持|照)|要知道|研究歷程|以後|往後|之後都|盡量|每次都|不要每次|之後一樣|請.{1,44}(?:協助|提供|維持|執行)|照上次|原來的做法|這次我要|^對[ ，,]|^不是[ ，,]|改成|交給|不對[ ,，]|還是照|^先.{1,120}(?:再|別|不要|不是|就好|一起|才|算了|等等)|也要留|就用我|先別|都給我|再跟著|這次先|先拿|先放|^幫我看|講完成",
            q,
        )
    )


def grams(v):
    s = re.sub(
        r"我之前|上次|這次|剛剛|前面|之前|那個|那時候|什麼|到底|幫我|要求|說過|是不是|怎麼|一樣|有沒有|我要|我的|你的|應該|希望",
        " ",
        v.lower(),
    )
    return {u[i : i + 2] for u in re.findall(r"[\w]{2,}", s) for i in range(len(u) - 1)}


def words(s):
    # Retrieve by meaningful overlapping phrases. Aliases only change ranking, never stored quotes.
    import unicodedata

    s = unicodedata.normalize("NFKC", s).lower()
    for token, variants in (
        ("起動", "開機|自啟|啟動|開起來"),
        ("關閉", "開關|關掉|關閉"),
        ("照片", "相片|相簿|照片"),
        ("位置", "擺哪|放哪|放進|放在|存到|資料夾|路徑|位置|存放|放到"),
        ("機種", "千問|qwen"),
        ("交辦", "交給|誰做|負責|誰弄|找誰"),
        ("出題", "文字測試|文字的測試|測文字|文字題"),
        ("樣式", "格式|檔型|副檔名"),
        ("愛馬仕", "hermes"),
        ("執行", "跑完|執行|跑了"),
        ("結果", "得分|分數|幾分"),
        ("口語", "口吻|口氣|講話方式|說話方式"),
        ("圖片", "圖檔|影像"),
        ("原因", "為什麼|原因|怎麼回事"),
        ("已辦", "做完|弄完|好了|已經|完成|做了|交了|交付了"),
    ):
        s = re.sub(variants, token, s)
    s = re.sub(
        r"那一個|那個|剛才|之前|上次|之前說|本來|當時|前面|還記得|幫我|到底|我說|我有|我想|我叫|我是|有沒有|今天|昨天|那時|最後|還是|是不是|什麼|甚麼|怎麼|所以|一樣|到底|可以|我之前|現在|先前|那次|要求|我要|我的|自己|你說|那份|的時候|我講|說過|有說|請問|幾個|這個|你幫|照我|哪個|先把|要怎|你有|我有",
        " ",
        s,
    )
    for key, alias in [
        ("停車", "移車|牽車|停車|車停"),
        ("起點", "開頭|前面|最前面|片頭|一開始"),
        ("錯誤訊息", "錯誤訊息|報錯|錯誤提示"),
        ("星期", "禮拜|星期|週"),
        ("變更", "調換|對調|換完|換位置|換了|換好|換班"),
        ("上下", "上面|下面|上一格|下一格"),
        ("天數", "幾天|哪天|何時"),
        ("導出", "匯出|輸出"),
        ("收到", "收去|收回|收到|收進|收在"),
    ]:
        s = re.sub(alias, key, s)
    part = re.findall(r"[a-z0-9_.-]+|[\u3400-\u9fff]+", s)
    pairs = {w[i : i + 2] for w in part for i in range(len(w) - 1)}
    tags = {w for w in part if re.match("[a-z0-9]", w) and len(w) > 1}
    han = set("".join(re.findall("[\u3400-\u9fff]", s))) - set(
        "我你他她它的誰要是嗎有麼了個在哪不也再那把都說等吧這會呢沒還問對就先以到來好怎得請想可一和下能上過什時做啊用跟看著要能給為幫但吧而去又才嘛讓樣多也啊這其之則該叫請最把然他點天問"
    )
    return pairs, tags, han


def match(q, items):
    from collections import Counter

    a, t, h = words(q)
    data = [(i, r, p, *words(r)) for _, i, r, p in items]
    freq = Counter(x for i, r, p, b, g, k in data for x in b)

    def rank(row):
        i, r, p, b, g, k = row
        score = sum(3 + 1 / freq[x] for x in a & b) + 6 * len(t & g) + 0.59 * len(h & k)
        return (score, i, r, p)

    scores = sorted((rank(z) for z in data), reverse=True)
    if not scores:
        return []
    top = scores[0]
    best = top[0]
    if best < 1.1:
        # A rare shared character plus compatible topic or a common classifier may be a clue.
        if (
            len(scores) > 1
            and best > 0
            and (
                len(h & words(top[2])[2]) >= 1
                and re.search("幾|誰|哪|剩|換|這個|怎麼|哪天|決定|最後|到哪", q)
            )
        ):
            matching = [x for x in scores if x[0] > 0]
            if len(matching) <= 2:
                return enrich(q, matching, scores)

        # A concrete topic with no correspondence must not fall back to a recent unrelated quote.
        nouns = r"模型|機種|照片|影片|顯卡|軟體|儲存|電腦|資料夾|路徑|偏好|報表|設備|引擎|檔案|負責人|早餐|電話|地點|會議|配樂|桌面|漫畫|影片|版本|角色|圖檔|地址|時間|密碼|遊戲|餐廳|顏色|費用|專案|預算|廠商|地圖|印表機"
        if (t or re.search(nouns, q)) and best == 0:
            return []
        if best == 0 and not re.search(
            "剛剛|剛才|上句|那個|那他|那她|那份|那次|那時|那我|做不到|要放哪|要擺哪|那整|那幾|要給|先拿|照我說的|我說什麼|我說了什麼|還記得我說|^所以|^那要|^對|^怎麼辦",
            q,
        ):
            return []
        if len(scores) == 1 and re.search(
            "我|之前|剛才|上次|說過|那個|那份|一樣|還記得|怎麼辦|要給|講|交代|所以|原來|那我|測文字|那他|那她|哪幾|那時候|^那|後來",
            q,
        ):
            return [top]
        if best > 0 and re.search("剛才|剛剛|上句", q):
            return [max(scores, key=lambda z: z[1])]
        return []
    keep = [top]
    rev = r"更正|改成|改用|改回|不對|作廢|換成|換回|不是|等一下|取消|先別|還沒|不算|剛才|說錯|前面那|我講錯|暫時|算了|等等|改一下|不要了|搞錯|打錯|先不要"
    for x in sorted(scores[1:], key=lambda z: z[1], reverse=True):
        near = abs(x[1] - top[1]) == 1
        if (
            x[1] > top[1]
            and re.search(rev, x[2])
            and (
                x[0] >= 1.1
                or near
                and len(x[2]) <= 48
                and re.match("等|改|不對|不是|算了|更正|我講錯|我說錯|打錯|取消|前面|剛才", x[2])
            )
        ):
            keep.append(x)
            break
    if len(keep) == 1 and len(scores) > 1:
        x = scores[1]
        if (
            x[0] >= max(1.1, best * 0.52)
            or re.search(rev, top[2])
            and x[0] >= 1.1
            or abs(top[1] - x[1]) == 1
            and re.match("對|不對|不是|更正|改|先別", top[2])
        ):
            keep.append(x)
    return enrich(q, keep, scores)


def enrich(q, keep, scores):
    # One bounded local join. Explanations, corrections and totals can depend on an earlier turn.
    selected = list(keep)
    main = keep[0]
    before = words(main[2])
    cluster = re.search(
        r"剩|只要|合計|總共|加起來|一共|算進|分別|各自|換完|換過|總數|各幾|還要買|剩下|幾個|幾場", q
    )
    if cluster and any(
        re.search(
            r"買|省了|原本|改|先訂|不用|其中|不來了|兩個|兩邊|一共|一個|換|補|合計|各|另外|幾|剩|不算",
            x[2],
        )
        for x in keep
    ):
        for z in scores:
            if z in selected or abs(main[1] - z[1]) > 3:
                continue
            if re.search(
                r"其中|兩邊|總共|各|一個|原本|後來|最後|換|不算|補|剩|省了|不來|不用|訂|去程|回程|對調|沒換|那條|不夠",
                z[2],
            ) and (z[0] or re.search("其中|各|兩邊|不算|省了|對調|不夠", z[2])):
                selected.append(z)
    for z in sorted(scores, key=lambda x: x[1], reverse=True):
        if z in selected or abs(z[1] - main[1]) > 2:
            continue
        shared = before[0] & words(z[2])[0]
        later = z[1] > main[1]
        if later and re.search(
            "後來|改|等排|換好|調換|再講|確認|才算|還沒|等他|回覆|說錯|對調|又說|移車|補|重看|其實|只有|例外|原本|那個|不來了|決定|等通知|搞錯|有可能|我猜",
            z[2],
        ):
            if (
                shared
                or z[0] >= 1.1
                or re.search("他說等|我猜|他還沒|我還沒|我重看|對調|沒回覆|才算|搞錯", z[2])
            ):
                selected.append(z)
        elif shared and (
            re.search(
                "例外|原本|只有|不一樣|剛才|原來|單純|剩下|沒有|只要|不來|後來|換|回來|收|對調",
                q + main[2],
            )
            and len(
                shared
                - {
                    "自己",
                    "原本",
                    "不用",
                    "之前",
                    "我說",
                    "出來",
                    "我的",
                    "我想",
                    "以後",
                    "一次",
                    "拿到",
                    "交辦",
                    "給我",
                    "給他",
                    "交給",
                    "交付",
                    "處理",
                    "知道",
                }
            )
            > 0
        ):
            selected.append(z)
    # Bind time ranges, an exception, or a pending decision only when the question needs one.
    for z in scores:
        if z in selected or abs(z[1] - main[1]) > 2:
            continue
        if z[1] > main[1] and (
            re.search("拍板|確定|決定|定案|最後", q)
            and re.search("再想|再考慮|未定|還沒|沒定|再決定|還不確定|等回覆", z[2])
            or re.search("移|換到|搬|挪|位置|地址", main[2])
            and re.match("現在|剛改|目前|新的|改到", z[2])
        ):
            selected.append(z)
        elif (
            re.search("星期|週|禮拜", q)
            and re.search(r"平常|平日|每天|週末|[一二三四五六七][到至][一二三四五六七日天]", z[2])
            and re.search("點|早上|凌晨|下午|晚上|中午", q + main[2])
        ):
            selected.append(z)
        elif (
            re.search("對調|互換|換班|調班", main[2])
            and re.search("班|換|調|對調", z[2])
            and z[1] < main[1]
        ):
            selected.append(z)
    return sorted(selected[:3], key=lambda z: z[1], reverse=True)


def remember(app, e):
    q = e.get("text", "")
    if not e.get("session") or not followup(q):
        return
    m = app.store
    meta, _ = parse(q)
    prior = e.get("prior") or {}
    p = meta.get("project") or prior.get("project")
    if p and p not in q and re.search("另外一案|新專案|另外那|別案|其他案|另開", q):
        return
    candidates = []
    seen = set()
    t = grams(q)
    rows = m.db.execute(
        """select id from source where session=? and project=? and (?='' or subject=?) and kind='user' and actor='' and parent is null
        and json_extract(meta,'$.turn')!=? and (select active from visibility where sid=source.id order by tx desc limit 1)=1
        order by seen desc limit 64""",
        (
            e["session"],
            p or "一般",
            prior.get("subject") or "",
            prior.get("subject") or "",
            e["turn"],
        ),
    )
    for (sid,) in rows:
        src = m.source(sid)
        if p and src["project"] != p:
            continue
        if not p and src["project"] != "一般":
            continue
        if prior.get("subject") and prior["subject"] != src["subject"]:
            continue
        raw = m.decode(src)[1]
        if (
            raw == q
            or raw in seen
            or len(raw) > 1250
            or (
                followup(raw)
                and not lead(raw)
                and not re.search("我懷疑|我猜|是不是|我想|搞不好|有可能|會不會", raw)
            )
        ):
            continue
        if not lead(raw) and not re.search(
            "是不是|會不會|我|已決定|確定|偏好|習慣|選用|改成|指定|記住|以後", raw
        ):
            continue
        seen.add(raw)
        g = grams(raw)
        score = len(t & g)
        candidates.append((score, sid, raw, src["project"]))
    if not candidates:
        return
    hits = match(q, candidates)
    if not hits:
        if re.search(
            "原本|我之前|我有說|還記得|那個我|我說過|我有講|我的紀錄|我上次|我剛|我交代|原先我", q
        ):
            return dict(
                memory_check=True,
                bank="個人",
                status="無法確認",
                evidence=[],
                context=dict(判定="無法確認", 原因="找不到能定位這項追問的原話，不能斷言有或沒有"),
            )
        return
    if sum(len(x[2]) for x in hits) > 680:
        return dict(
            memory_check=True,
            bank="個人",
            status="無法確認",
            evidence=[],
            context=dict(判定="無法確認", 原因="候選太長，請指定案名或細節再查原件"),
        )
    context = dict(
        專案=hits[0][3],
        判定="同次對話原文候選",
        原因="只核對說過的話，現況與長期偏好需另核",
        候選=[dict(原件=i, 使用者原話=v) for _, i, v, _ in hits],
    )
    if re.search(
        "完成|已經|了沒|好了|有沒有做|真的有|現在有|測過|實際|做了|改好|有開|裝了|執行過|通過|成功|現在是",
        q,
    ):
        context["執行狀態"] = "無法確認，這裡只有發言原件"
    if re.search("後來|結果|執行|幾分|現在|開機|驗過|哪幾點|過了|好了|重開|做完|已經|完成", q):
        context["執行狀態"] = "只有發言，當次執行及結果無法確認"
    if len(hits) > 1 or re.search("對[，, ]|這樣|那樣|一樣|照舊", hits[0][2]):
        context["尚缺"] = "需辨明指涉及前後條件，沒有提及的細節仍未知"
    # A question or a wish cannot serve as a receipt for an actual event.
    evidence = hits[0][2]
    focus = re.search(
        r"原因|有沒有|到底有|現在|實際|後來|確認過|驗證|測過|測試結果|查出|完成了|成功|過了|跑了|做了|能用|用了|分數|幾分|了沒|重開|做好|選哪|哪幾點|已經|還要自己|幫我挑|自動跑|怎麼辦|執行|現況",
        q,
    )
    uncertain = re.search(
        r"是不是|是否|會不會|有沒有|可能是|我猜|或許|大概是|搞不好|我懷疑|猜的|說不定|有可能|原因是什麼|到底是|[?？]",
        evidence,
    )
    unbound = re.search(
        r"等一下|晚點|再說|回來|先試|沒選|沒決定|還沒|再跟你說|再考慮|假如|如果|考慮|還沒定|可能會|你說|對[，, ]|那個|這樣|那樣|那件",
        evidence,
    )
    if focus:
        context["核對結論"] = (
            "無法確認原因。原話提出疑問或猜測，沒有診斷結果"
            if uncertain and re.search("原因|故障|怎麼了|查出", q)
            else (
                "無法確認。原話是疑問或推測，缺少獨立結果"
                if uncertain
                else (
                    "無法確認。僅有先前發言，缺少後續決定或執行證據"
                    if unbound
                    else "無法確認是否已實現。原話只能證明先前說法，沒有現況證據"
                )
            )
        )
        context.pop("執行狀態", None)
    elif uncertain:
        context["核對結論"] = "原話含疑問或猜測，不能證明其內容屬實"
    else:
        context["核對結論"] = "可核對原話，未核對現況"
    context["證據類型"] = "發言原件，不是工作完成回執"
    notes = [x[2] for x in hits]
    reason = "這是原話，只能證明說過的內容。"
    if focus:
        reason = "原話不能單獨證明後來的結果。欠缺的事實仍未知，不能反推沒有發生。"
    if uncertain:
        reason = "原話有疑問或猜測，沒有獨立查證。"
    if any(re.search("還沒|未定|等我|等一下|再決定|考慮|之後再|不確定|再說", v) for v in notes):
        reason += "留意尚未決定的部分。"
    if any(re.search("他說|她說|家人|朋友|我媽|我爸|我哥|我弟|同事|阿姨", v) for v in notes):
        reason += "分清楚是哪個人說的。"
    if any(
        re.search(
            "可能|我猜|大概|也許|好像|或者|聽說|應該是|還沒|再跟|想說|或許|印象中|說不定|懷疑", x
        )
        for x in notes
    ):
        reason += "記載中有未證實的說法，尚未確定的部分只能答無法確認。"
    if len(notes) > 1:
        reason += "同一件事如有更正，以較新原話為準，分清對象和例外。"
    minimal = {"使用者先前原話（由舊到新）": notes[::-1], "證據範圍": reason}
    return dict(
        memory_check=True,
        bank="個人",
        minimal=minimal,
        status=context["判定"],
        context=context,
        evidence=[dict(sid=row[1]) for row in hits],
    )
