"""Extract attributable statements. Every accepted value must appear literally in the preserved source."""

import re

from sumeru.vault.chinese import canonical, mode

from .phrases import (
    _NUMBER,
    _SPOKEN,
    ALIAS,
    ASK,
    FIX,
    KEY,
    NEG,
    OTHER,
    PREF,
    PROJECT,
    QUAL,
    TEMP,
    TRANSFORM,
)


def project(raw):
    for expr in [
        r"(?:專案|項目|計畫|工作區)[：:=]\s*([^\s，。、；;：:「」【】\]\[|]{1,50})",
        r"(?:^|[\s，。])(?:這次|關於|針對|請查|請把|請記住|請記下|我們的|在|把|將|替|幫我記住)?[「『]?([\w.-]{2,20}?)[」』]?"
        + PROJECT
        + r"(?=的|[，。：:；、\s]|$|目前|最後|引擎|版本|預算|負責|確認|已|決定|正式|代碼|改|地點|用|我|先|請|本次|要|這次|這個|這項|有關|一律|現在|這回|最近|剛|經過|今天|決議|敲定|先前|本次|從|已經)",
        r"^((?:(?!專案)[\w.-]){2,12})(?<!方|提|檔|定|備)案(?=的|[，：:\s])",
        r"^([\w.-]{2,18})[：:]\s*(?=(?:" + KEY + r"))",
    ]:
        x = re.search(expr, raw)
        if x and x[1] not in (
            "更正",
            "注意",
            "請記住",
            "例句",
            "確認",
            "提案",
            "建議",
            "假設",
            "補充",
            "引擎",
            "版本",
            "代碼",
            "預算",
            "地點",
            "負責人",
            "偏好",
            "說明",
            "原文",
            "例如",
            "測試結果",
            "測試",
            "條件",
            "範例",
        ):
            return x[1].strip()
    return ""


def pieces(text):
    depth = []
    pairs = {"「": "」", "『": "』", "“": "”", '"': '"', "《": "》", "‘": "’"}
    start = 0
    for i, ch in enumerate(text):
        if depth and ch == depth[-1]:
            depth.pop()
        elif ch in pairs:
            depth.append(pairs[ch])
        elif not depth and ch in "。！？!?\n；;":
            yield start, i + int(ch in "？?")
            start = i + 1
    if start < len(text):
        yield start, len(text)


# Resolve ellipsis only when the same statement supplies an unambiguous
# referent, a literal value and a commitment. Keep the complete sentence as
# the supporting span (the cue may be on either side of the value).
def _spoken(original, offset, project_name):
    text = original.strip()
    if (
        not text
        or len(text) > 180
        or re.search(
            r"^(?:請|幫我|找|能|麻煩|查|如果)|有可能|傳言|據傳|隨便|說是|看起來|只有今天|沒有|不會|不同意|還要|待複核|待覆核|沒說|沒答應|沒同意|說說而已|未確認|先試|試試|是個例子|僅是|只作|示範|候選|沒打算|想過|好不好|其他專案|另一個專案|我猜",
            text,
        )
    ):
        return
    # 「這回批下來」 describes an approval event, not a temporary trial.
    test = re.sub(
        "^(?:這回|這次|本次)(?=(?:活動|計畫|展覽|專案|工程)?的?總?預算(?:已經|已)?(?:批下來|核定|核准|批准|通過))|這回(?=批下來|核准|核定)",
        "",
        text,
    )
    test = re.sub(
        r"這回(?=是正式的)|這次(?=是正式的|核准|核定)|^(?:這次|這回|本次)(?=我(?:正式)?指定|的預算我(?:定|訂|核定))|[，,]不再追加$",
        "",
        test,
    )
    if re.search("|".join((ASK, QUAL, TEMP, TRANSFORM, OTHER, NEG)), test):
        return
    if re.search(
        r'別案|隔壁|轉述|先用|還在|未決|誤記|偽造|等到|就算|除非|應該|誰|哪|好嗎|算了|再說|也許|不算|不對|未必|反話|玩笑|看錯|聽錯|搞錯|弄錯|沒定|再議|待定|假使|試算|我想|測試|假裝|仍需|其實沒|撤銷|作廢|撤回|據稱|有人|若|要是|才怪|前案|借用|[「『“"]',
        text,
    ):
        return
    for field, pattern in _SPOKEN:
        m = re.search(pattern, text)
        if not m:
            continue
        k = canonical(field or m["k"])
        v = text if k == "偏好" else m["v"].strip()
        if k != "偏好" and (
            not v
            or re.search(
                "未定|沒人|無人|還沒|未知|另外|待查|待核|不明|空白|不知道|未決|其他|說錯|打錯|開玩笑|^不|^沒|^請|^還|^別|或是|還是",
                v,
            )
        ):
            return
        if k == "偏好" and re.search(
            "聽人說|聽說|問我|說我|以為|自稱|聲稱|認為我|他人|他們|我的朋友|我的同事|偶爾|別人|看起來|被推斷|被認為|你以為|你覺得",
            text,
        ):
            return
        if k != "偏好" and not project_name and k in ("承辦", "設備"):
            return
        op = "偏好" if k == "偏好" else "更正" if re.search(FIX, text) else "新增"
        return dict(field=k, value=v, op=op, lo=offset, hi=offset + len(original))


def classify(body, offset, dates, project_name, actor):
    out = []
    notes = []
    observations = []

    def mark(x):
        if x not in notes:
            notes.append(x)

    # An explicit request to annotate an observed discrepancy can mention
    # statistics without being a request to compute statistics.
    if (
        project_name
        and re.search(
            r"(?:註記|標(?:成|為|註)|列(?:成|為)|記(?:作|為|成)).{0,8}(?:待複核|待覆核|待查|待重驗|待重測|需重測|有誤)",
            body,
        )
        and not re.search(ASK, body)
    ):
        return [], ["待複核"], []
    if re.search(
        r"(?:這|那|上面|前面)(?:句|段|些|幾句|一段)?(?:話)?(?:只|僅)?是(?:個|一個|一段)?(?:例子|示範|別人的話|(?:同事|別人|他|她|朋友|主管|客戶)的原話)",
        body,
    ):
        return [], ["轉述或示例"] if project_name else [], []
    # A request for confirmation, an example value, or a selection predicate has no commitment.
    if re.search(
        r"不敢(?:認定|肯定|確定|斷言)|說不定|不見得|未必|聽岔|不足以|不宜據此|不可靠|不準[啊吧。！]?$|示範用|假值|假設值|虛構|佔位|占位|預填|亂填|隨手(?:點|選|填)|隨便(?:點|選|填)|用作示範|拿來示範",
        body,
    ):
        return [], ["未確認陳述"] if project_name else [], []
    if re.search(
        r"^(?:請|幫我|麻煩)?(?:把|將|查|搜尋|顯示|找|列|挑|篩|從|選出).{0,65}(?:列出|找出|挑出|篩出|列給|給我看|的列|的行|的項目|的那幾|的資料|的紀錄|的記錄|的檔案|的那些|彙整|統計|清單)",
        body,
    ):
        return [], [], []
    trans = bool(re.search(TRANSFORM, body) and re.search('[「『“"]', body))
    if re.search(
        "潤稿|翻譯下文|改寫下文|改寫以下|翻譯以下|以下是例子|以下僅為|以下都是假設|轉述如下|只是舉例",
        body,
    ):
        return [], ["引用"] if project_name else [], []
    if re.search(
        r"歸屬有誤|不屬於|和本案無關|別算到|隔壁.*專案|錯誤歸屬|不歸本案|與本案無關|誤貼|貼錯|此案無關",
        body,
    ):
        return [], ["待核歸屬"], []
    # Attribution can span more than one sentence. A later explicit independent
    # correction may supersede a rejected, quoted or merely historical clause.
    attribution = r"來信的引文|信件引文|廠商來信|代轉|代傳|轉寄|轉達|轉貼|轉給|轉發|轉抄|轉錄|如下所示|劇本|台詞|臺詞|主角|寫道|文中|書上|小說(?:裡|寫|中|內|角色|台詞)|假使|假若|假定|沒說過這句|我沒這樣說|模擬(?:對話|情境)|校標點|校對文字|報導中"
    rejection = r"我.{0,4}沒(?:有)?(?:這樣|那樣|如此)?(?:說|講|同意|認可|答應)|我未同意|沒有授權|猜的|猜測|只是推斷|只是推論|弄反|誤解|理解錯|否決|推翻|不成立|不正確|不屬實|無此事|這句.{0,6}(?:錯|撤|刪)|不採納|別列為|不列為|不當成|非我|我不承認|無此依據|別當作|不能定|誤會|並不代表|先別|仍未定|還沒同意|不代表我|別算成|不要推論|尚有疑問"
    conditional = r"哪怕|就算|若是|假使|假設|萬一|倘若|除非|等.{1,16}(?:才|再)|屆時|才算數|才切|時再|還在等|還得看|等回覆|待簽|如果|仍需|先放著|另行通知|備案|一旦|視情況|批准後|考慮中|未決項|沒拍板|還沒定|還在想|還沒切|待驗證|有條件"
    defect = r"待複核|待覆核|待重驗|待重測|印出來.{0,30}(?:全白|全黑|空白|沒字)|換紙後.{0,8}(?:全白|空白|全黑)|(?:逐欄|逐項|逐筆|逐一|報表|收據|帳單).{0,35}(?:多出|少掉|少算|短少|多算|差了|不一致)|閃退|當機|抽查|超出|重印|頁尾|裁掉|播不出|無影|有影無聲|看不到|打不開|卡在|停在|延遲|重複|花了|計時|更新完|解壓|拆開|內容空|空的|跑完|跑到|測試.{0,14}(?:失敗|還原|只限|照舊|恢復)|驗收.{0,8}(?:沒過|不過|未過|退件|通過|沒通過|失敗)|(?:輸出|執行|產出|寫入|跑完|格式|交付|轉檔|匯出|交來|檔案|下載|報表).{0,24}(?:失敗|出錯|錯誤|漏|空檔|不符|未過|沒過|沒產生|開不|打不|缺|少了|不見|無法|損壞|沒寫|退件|過了|不過|異常|亂碼)|壞掉|卡死|逾時|重試|失敗|無法重現|沒有通過|驗收完畢|沒成功|交不了|對帳.{0,6}差"
    if re.search(defect, body) and not re.search(ASK, body):
        mark("結果陳述")
    if re.search(attribution, body) and not re.search(
        r"我(?:正式|已經)?(?:確認|決定|拍板|更正)", body
    ):
        return (
            [],
            ["轉述"] if project_name or notes or re.search("請記|記錄|紀錄", body) else [],
            [],
        )
    if re.search(
        r"測完.{0,6}(?:還原|恢復)|結束後.{0,4}(?:照舊|還原)|收工後照舊|測試完就|已切回原|只限本次|本次結束即",
        body,
    ):
        return [], ["暫時", "歷程"], []
    if re.search(
        "請記錄|請保存|請留存|請保留|請記下|記錄一下|我已拍板|定案|未決|已撤回", body
    ) and not re.search(ASK, body):
        mark("明示記錄")
    # Distinguish instructions about language, questions about a reported assertion and direct assignments.
    editorial = r"(?:幫忙|幫我|替我|請|拿來|用來|以下|這段|這句|原稿|上面).{0,50}(?:例子|教學|教中文|文法|順一點|校對|挑錯|找錯|唸|讀起來|語氣|中文課|講法|造句|錯字|客氣|措辭|字句|修飾|改得)|(?:改個|換個|換一種|換種)(?:語氣|說法|講法|寫法)|樣板(?:原文|如下)|舊版的畫面|原始台詞|以下(?:是|僅為).{0,25}(?:引文|文章|內容|文字|原稿)"
    attribution_question = r"誰(?:跟.{1,12})?(?:說|提|告訴|決定|負責)|誰的說法|查一查|哪(?:裡|兒|邊|一份|本|次).{0,6}(?:看到|看過|記了|寫了|讀到|查到|得知)|從哪|怎麼知道|有根據|找來源|核實一下"
    disowned = r"別當真|別信|不作數|沒這回事|斷言.{0,30}太早|太早了吧|會不會|憑什麼|尚難認定|有待商榷|沒依據|無從認定|怎能|怎可|豈能|未免|說得太早|你(?:自己)?(?:補|加|猜|推|寫|想像|編)|我.{0,3}(?:沒|沒有|從未).{0,8}(?:報|訂|想要|講|批准|下過|說過|認可)|反過來了|根本沒|才怪|看反了|搞反了|記反了|是反話|不是真的|錯誤說法"
    if (
        re.search(editorial, body)
        or re.search(r'[「『“"].*(?:' + KEY + r').*[」』”"]', body)
        and not re.search(r"我(?:確認|採用|正式指定|決定)|(?:正式|更正)(?:改|為|成)", body)
    ):
        return [], ["引述原件"] if project_name or re.search("保存|記下|保留", body) else [], []
    if re.search(
        r"(?:互相矛盾|對不上|不同版本|紀錄不一致|相互衝突|兩個說法|兩份紀錄|矛盾|兩份.{0,6}不同)",
        body,
    ):
        return [], ["矛盾原文"], []
    if re.search(attribution_question, body) and not re.search("確認採用|正式改為|已定案", body):
        return [], ["查證問題"] if project_name else [], []
    if re.search(disowned, body) and not re.search("確認是|正式改為|實際是|應為|更正為", body):
        return [], ["否認原文"] if project_name else [], []
    if project_name and not re.search(
        r"請幫|幫我|請將|麻煩|怎麼|能否|可否|是否|請問|[？?]|^用 |^整理|^按|^依|^請查|^查|^請把|^給我",
        body,
    ):
        if re.search(
            r"開過|試過|剛才|剛剛|觀察到|收到|交的|拿到|檢查|實測|測試|驗收|已經|結果|畫面|顯示|產物|交付|輸出|紀錄|回覆|資料夾|進度|成品|完成|錯誤|意外|掉線|重開|退回|空檔|待查|異常|變成|遺失|中斷|斷電|無法|重做|卡住",
            body,
        ):
            mark("工作原件")
    if (
        re.search(r"(?:我|本案|報告|交付|往後|今後|以後).{0,36}(?:偏好|習慣|一律|都用|照辦)", body)
        and re.search(r"往後|今後|以後|一向|長期|習慣|比較喜歡|偏好", body)
        and not re.search(
            ASK
            + "|"
            + NEG
            + "|"
            + QUAL
            + "|"
            + OTHER
            + "|"
            + TEMP
            + "|這份|這次|一句|不代表|別列|只要|不能|先不|第一次|範例|這句|以為|未必|猜|只有|推定|引用|我沒|不是我|另說|暫定|他人|假使|別把|請替|的人|受訪|照抄|幫我查|要不要|假如|是否|單次|這次|別人",
            body,
        )
    ):
        if re.search(r"往後.{1,30}都|以後.{1,30}都|今後.{1,30}都", body) and not re.search(
            r"模型|引擎|版本|預算|路徑|代碼|承辦|地點|設備|檔案|規格", body
        ):
            return (
                [dict(field="偏好", value=body, op="偏好", lo=offset, hi=offset + len(body))],
                ["長期陳述"],
                [],
            )
    # Keep a named project report available as a lead even if its field cannot be assigned.
    if (
        project_name
        and re.search(
            r"了|仍然|還是|已經|結果|試跑|異狀|現象|發生|異常|故障|當時|依然|回報|出現|碰到|送出|遇到|正式|現用|拍板|交接|固定|定案|核定|驗完|分配|統一|交期",
            body,
        )
        and not re.search(
            r"[?？]|^請|^用 |^按|^幫我|^查|^依|^整理|^解釋|^翻|^把|^給我|^分析|^是否|^麻煩", body
        )
    ):
        mark("原件待核")
    # Qualifiers after a comma also apply to the preceding field. Do this
    # before either correction shortcut can bypass per-sentence checks.
    uncertainty = r"(?:還沒|沒有|尚未|待|未|還要再|仍需|要再|需再)(?:經過|經|正式|最後|最終|完全)?(?:定案|敲定|決定|核准|核定|確認|核實|核對|核可|拍板|簽核|同意|批准|證實)|(?:先|暫時|今天|當天|本週|當週|只)?借用(?:一下|而已|一天|一晚)|還要等|未必算數|只是暫借|只是試試|僅此一次"

    def uncertain(sentence):
        if re.search(
            r"(?:要是|假使|要不是|倘使|假如|說不準|或許|搞不好|萬一|假若|假設)|(?:還得|有待|仍須|尚須|還要|必須|需要|應當|得再|仍需|有必要)(?:再|進一步)?(?:查證|確認|核實|查清|驗明)|(?:是|為|屬於).{0,12}(?:口頭禪|台詞|臺詞|原話|引文|玩笑話|轉述|假設句|示例句)",
            sentence,
        ):
            return True
        if re.search(
            r"[?？]|對嗎|對不對|對吧|是嗎|確定嗎|有幾(?:個|筆|項|份|件|台|人|種)|有幾多|有幾條|有幾家|有幾張|可不可信|真的假的|你覺得呢",
            sentence,
        ):
            return True
        if re.search(
            r"(?:不是要|不是說要|並未|無須|不必|沒打算|先不|不打算|沒有要|別急著|並非要|不想|不用|否認|沒有|還沒|並不)(?:再|去|做|先)?(?:作廢|撤回|撤銷|收回|取消暫用|恢復原|結束暫用)",
            sentence,
        ):
            return True
        return bool(re.search(uncertainty, sentence))

    # Distinguish the corrected quantity from an earlier denied quantity.
    keys = {canonical(ALIAS.get(k, k)) for k in re.findall(KEY, body)}
    replace = re.search(
        r"(?:不是|並非|原先誤記)[^，,。]{1,30}[，,]\s*(?:而是|是|正確是|應為)\s*([^。；，,]+)", body
    )
    if not replace and re.search("看反|打錯|手誤|才怪|記錯", body):
        replace = re.search(r"(?:確認是|應為|應該是|實際是|核對為|正確是)\s*([^。；，,]+)", body)
    if (
        len(keys) == 1
        and replace
        and not uncertain(body)
        and not re.search(
            r"建議|傳聞|假設|聽說|可能|如果|暫時|這次先|待確認|[?？]|取消|撤回|提議", body
        )
    ):
        val = replace[1].strip(" 「」")
        if val and not re.search(r"未定|沒有|不確定|未知|尚未|猜|假設", val):
            return (
                [
                    dict(
                        field=next(iter(keys)),
                        value=val,
                        op="更正",
                        lo=offset,
                        hi=offset + len(body),
                    )
                ],
                ["修正"],
                [],
            )
    conditional = conditional.replace("先放著", "(?<!其他的)先放著")

    correction_context = False
    previous_key = None
    if (
        re.search(conditional, body)
        and not re.search("最終決定|正式改為|確認採用|我已拍板|我們決定|我決定|今天敲定", body)
        and not re.search(ASK, body)
    ):
        return [], ["待決條件"] if project_name or notes else [], []
    if re.search(rejection, body) and not re.search(
        r"(?:更正[成為]|真正負責|正式改|確定改|修正為|應該是|最後定的|正確.{0,6}是|而是)", body
    ):
        return [], ["否認或撤回"] if project_name or notes else [], []
    for left_index, h in pieces(body):
        original = body[left_index:h]
        if not original.strip():
            continue
        if re.search(
            r"^(?:我的?|咱)(?:哥|姐|姊|妹|弟|爸|媽|家人|老公|老婆|表弟|同學|鄰居|太太|先生|女兒|兒子|室友|上司|長輩|同事|朋友|客戶|助理|同伴|師父|老師|家貓|家狗|夥伴|那位朋友)(?:們)?(?:自己|個人|也|通常|一直|比較|特別|最)?(?:愛|偏好|習慣|喜歡|希望|想要)",
            original,
        ):
            if project_name:
                mark("他人陳述")
            continue
        if re.search(
            r'^[「『“"].+[」』”"](?:[，, ]|是|為|這|那|出|來|摘|取|屬|係|$)', original.strip()
        ) and not re.search("我(?:確認|正式採用|決定)", original):
            if project_name:
                mark("引用")
            continue
        if uncertain(original):
            if project_name or notes:
                mark("語境待核")
            continue
        if (
            re.search("實測|實驗|測試|驗收|工作報告", original)
            and not re.search("請問|幫我|有沒有|[?？]", original)
            and not re.match("^(?:用 |請|照|依)", original)
        ):
            mark("工作原件")
        if re.search(
            r"想問|請問|是.*還是|請替我找|請替我查|到底是|能不能請|不認同|不能據此|不能因為|別推定|不能因此|別因此|只是.*猜測|這是錯的|我沒確認|我沒有說|抄來的|不能斷言|缺乏|還要再核對|未經核對|我猜|不能推定|還沒驗證|從來沒有|與否未知|非本人|無法推斷",
            original,
        ):
            if not re.search(ASK, original) and re.search(
                "驗收|說法|原話|證據|實測|測試|猜|未確認|推定|未知", original
            ):
                mark("待確認")
            continue
        if project_name and not actor:
            direct = re.fullmatch(
                r"(?:這件案子|本案|這個專案|該案)(?:已決定|正式)?(?:使用|用|採用)「([\w.-]{1,28})」(?:當|作為)(?:代碼|代號)",
                original,
            )
            if direct:
                out.append(
                    dict(
                        field="代碼",
                        value=direct[1],
                        op="新增",
                        lo=left_index + offset,
                        hi=h + offset,
                    )
                )
                continue
        if project_name:
            local = re.search(
                r"(?:^|[， ])(?:隔壁|另一個|在)?([\w.-]{2,10}?)(?:專案|案卷|(?<!定|提|備|檔|方)案)(?:的|[，：:])",
                original,
            )
            if (
                local
                and local[1]
                not in (
                    project_name,
                    "是這個",
                    "就是這個",
                    "本",
                    "此",
                    "這個",
                    "該",
                    "這個專",
                    "本專",
                    "這件",
                    "這件專",
                    "這場",
                    "我看這",
                    "我看本",
                    "我處理這",
                    "我處理本",
                    "我整理這",
                    "我整理本",
                )
                and not local[1].endswith(project_name)
            ):
                mark("待核歸屬")
                continue
        if re.search(rejection, original) and not re.search(
            "真正負責|正式改|正確|更正為|修正為", original
        ):
            mark("待核對")
            continue
        if re.search(
            "說反|寫錯|打錯|說錯|記錯|有誤|應該是|才對|看錯|正確.{0,5}是|確認是", original
        ):
            correction_context = True
        if (
            re.search(TRANSFORM, original)
            or trans
            and re.search('[「『“"]', original)
            or re.match(r'\s*[「『“"].*(?:' + KEY + r').*[」』”"]', original)
        ):
            if project_name and re.search(KEY + "|測試|實測", original):
                mark("引用")
            continue
        if re.search(
            r"(?:(?:另|別|其他|不同)(?:一)?(?:個)?(?:案|專案)|不屬於|跟本案無關|與本案無關|不是本案|不要套用|錯案|誤植|貼錯|別案)",
            original,
        ):
            mark("待核歸屬")
            continue
        if re.search(OTHER, original) and not re.search("我(?:確認|決定|採用)|已核准", original):
            if project_name:
                mark("轉述")
            continue
        # The revoked value comes first. An explicit later binding for the
        # same field supersedes it; never apply the revocation to that value.
        renewed = re.search(
            r"(?:作廢|撤回|撤銷)[，,]\s*(?:現在|目前|最後|重新|現已)(?:確定|確認|核准|核定|敲定)的("
            + KEY
            + r")\s*(?:是|為)\s*([^，,。]+)$",
            original,
        )
        if (
            renewed
            and len(keys) == 1
            and not re.search(ASK + "|" + QUAL + "|" + NEG + "|" + TEMP, original)
        ):
            value = renewed[2].strip()
            if value and not re.search(
                "未定|未知|待|還沒|未明|另議|無法|若是|誰|不明|沒人|空白", value
            ):
                out.append(
                    dict(
                        field=canonical(ALIAS.get(renewed[1], renewed[1])),
                        value=value,
                        op="更正",
                        lo=left_index + offset,
                        hi=h + offset,
                    )
                )
                continue
        # A directional replacement names the old value first. Capture only
        # the destination, including it in the original text window.
        moved = re.search(
            r"("
            + KEY
            + r")\s*(?:已|正式|已經)?(?:由|從)\s*[^，,；。]{1,50}?(?:換成|改成|改用|改為|調整為|轉為|改到|移到)\s*([^，,；。]+)",
            original,
        )
        if (
            moved
            and len(keys) == 1
            and not re.search(
                ASK
                + "|"
                + QUAL
                + "|"
                + NEG
                + "|"
                + TEMP
                + "|"
                + OTHER
                + "|先試|試跑|暫借|借用|原本|以前|之前|過去|當初|未決|並未|並非|當時|曾經|若|比方|我想|想把|能不能|等到|^請|^幫我",
                original,
            )
        ):
            value = moved[2].strip().removesuffix("了").strip()
            if value and not re.search(
                "暫|借|或|未知|待定|未定|哪|誰|要再|看看|的話|之後|之前|時候|能否|如何|怎樣|可以|需要|好不好|再說|試試|試用",
                value,
            ):
                out.append(
                    dict(
                        field=canonical(ALIAS.get(moved[1], moved[1])),
                        value=value,
                        op="更正",
                        lo=left_index + offset,
                        hi=h + offset,
                    )
                )
                continue
        approved = re.fullmatch(
            r"(?:初稿|草稿).{1,24}作廢[，,]最終(?:批下來|核定|批准)的預算(?:是|為)\s*("
            + _NUMBER
            + r"元?)",
            original,
        )
        if approved and not re.search(ASK + "|" + QUAL, original):
            out.append(
                dict(
                    field="預算",
                    value=approved[1],
                    op="更正",
                    lo=left_index + offset,
                    hi=h + offset,
                )
            )
            continue
        spoken = _spoken(original, left_index + offset, project_name)
        if spoken:
            out.append(spoken)
            mark("口語陳述")
            continue
        if (
            re.search("作廢|撤回|撤銷", original)
            and re.search(FIX, original.split("，")[0])
            and "，" in original
        ):
            original = original.split("，")[0]
            h = left_index + len(original)
        if re.search(r"撤回|撤銷|作廢|收回|取消暫用|恢復原|結束暫用", original) and not re.search(
            ASK + "|" + QUAL, original
        ):
            k = re.search(KEY, original)
            if k and not re.search("沒有撤|不撤|沒撤|別撤|不要撤", original):
                out.append(
                    dict(
                        field=canonical(k[0]),
                        value=None,
                        op="恢復" if re.search("取消暫用|恢復原|結束暫用", original) else "撤回",
                        lo=left_index + offset,
                        hi=h + offset,
                    )
                )
            mark("操作")
            continue
        temporary = bool(re.search(TEMP, original)) and not re.search(
            "這回開會|這次會議|這次沒|這次沒有|正式敲定|敲定在", original
        )
        if re.search(
            "先試|暫定|臨時|只這|僅本|僅這|只限|本次測試|今天實測|測完|這趟|這批", original
        ):
            temporary = True
        if temporary:
            mark("暫時")
        if re.search(
            r"測試結果|實測|耗時\s*\d|驗收(?:未通過|失敗|成功|通過|結果)|跑過|試過|失敗|成功|通過|錯誤碼|未通過|回執|觀測|紀錄顯示|交付失敗|失敗原因",
            original,
        ) and not re.search(ASK, original):
            if not re.match("^(請|幫我|用 |把|替|查|需要|試著)", original.strip()):
                mark("結果陳述")
            if not re.search(QUAL + "|" + ASK, original):
                for x in re.finditer(
                    r"(?:在|條件[：:]|^)\s*([^。；，,]{1,22}?)(?:條件下?|環境下?|時|下|，)\s*(?:使用|採用|用|方法[：:])\s*([^。；，,]{1,30}?)(?:[，, ]\s*)?(?:測試結果|結果|實測|驗收|測試)?\s*(?:是|為)?(成功|失敗|未通過|通過)",
                    original,
                ):
                    a, b, c = x.groups()
                    observations.append(
                        dict(
                            condition=a.strip(),
                            method=b.strip(),
                            outcome={"通過": "成功", "未通過": "失敗"}.get(c, c),
                            quote=x[0],
                        )
                    )
        if re.search(
            r"建議|傳聞|據說|聽說|待確認|未知|待定|未核|未決|缺少|尚未|提案|不確定|沒有證據|撤銷|不再|沒改|取消|未採|不代表|批准|未明|明確否認|不等於|未驗收|未確認|還沒|未提供|並非|沒有改|不能推|沒說|過去|曾經|之前|暫定|不算|無法確認|無紀錄|留白",
            original,
        ) and not re.search(ASK, original):
            mark("待確認")
        if re.search(
            r"^(?:請)?(?:記住|記下|記得|幫我記下)|已確認|決定|已定案|正式採用|最終決議|敲定",
            original,
        ):
            mark("明示記錄")
        # Split clauses only at independent assertions. Conditions and quoted text have sentence scope.
        segments = list(re.finditer(r"[^，,]+", original))
        if re.search("就算|哪怕|如果|假設|倘若|假如|只要|除非|若是|萬一|假定", original):
            if project_name:
                mark("條件句")
            continue
        if re.search(r"更正|改成|修正|改為|不是.*(?:而是|才是)", original) and not re.search(
            ASK, original
        ):
            k = re.search(KEY, original)
            correction = re.search(
                r"(?:不是|並非|誤寫成|原本是|之前是|寫錯)[^，,]*[，,]\s*(?:而?是|改為|應為|正確(?:的)?(?:是|為)|應該是|現在是|要用|改成)\s*([^，,]+)",
                original,
            )
            if k and correction and not re.search(QUAL, original):
                out.append(
                    dict(
                        field=canonical(k[0]),
                        value=correction[1].strip(" 「」"),
                        op="暫時" if temporary else "更正",
                        lo=left_index + offset,
                        hi=h + offset,
                    )
                )
                continue
        prev_field = previous_key
        field_ref = re.search(KEY, original)
        if field_ref:
            previous_key = canonical(ALIAS.get(field_ref[0], field_ref[0]))
        amended = re.search(
            r"(?:最後定的(?:是|為)|確定要用|真正負責的是|最後確定的是|最後選擇|更正成|更正為|修正為|改正為|正確值是|正確應為|其實應為)\s*([^，,；。]+)",
            original,
        )
        if (
            amended
            and previous_key
            and not re.search(ASK + "|" + QUAL + "|" + NEG.replace("不是|", ""), original)
            and not re.search("拒絕|不要|沒同意", original)
        ):
            v = amended[1].strip(" 「」")
            for c in out:
                if c["field"] == previous_key:
                    c["op"] = "歷史"
            out.append(
                dict(
                    field=previous_key,
                    value=v,
                    op="暫時" if temporary else "更正",
                    lo=left_index + offset,
                    hi=h + offset,
                )
            )
            continue
        if (
            re.search(PREF, original)
            and not re.search(r"固定的.{0,5}(?:路徑|交付地|代碼|地點|設備|引擎)", original)
            and not re.search(QUAL + "|" + ASK + "|" + NEG + "|" + OTHER, original)
            and not re.search("請替|受訪者|找出|請找|主角|示範", original)
        ):
            if re.search("我|以後|往後|今後|長期|預設", original):
                pref_match = re.search(PREF, original)
                if pref_match and original[pref_match.end() :].strip(" ，、"):
                    out.append(
                        dict(
                            field="偏好",
                            value=original.strip(),
                            op="暫時"
                            if temporary
                            else "更正"
                            if re.search(FIX, original)
                            else "偏好",
                            lo=left_index + offset,
                            hi=h + offset,
                        )
                    )
                    continue
        for ii, z in enumerate(segments):
            s = z[0].strip()
            if re.search(ASK, s):
                continue
            ref = re.search(KEY, s)
            if ref:
                prev_field = canonical(ref[0])
            if correction_context and re.search(KEY, s) and re.search("說反|說錯|寫錯|記錯", s):
                prev_field = re.search(KEY, s)[0]
            if (
                ii
                and re.search(
                    QUAL.replace("打算", "(?<![兩一二三四五六七八九十])打算") + "|" + NEG,
                    segments[ii - 1][0],
                )
                and not re.search(FIX + "|確認|決定|其實|正式|而是", s)
            ):
                continue
            if (
                re.search(QUAL, s)
                or re.search(NEG, s)
                and not re.search("更正為|更正成|不是.*而是", s)
            ):
                if re.search(KEY + "|成功|失敗|偏好", s):
                    mark("待確認")
                continue
            if re.search(
                r"^(?:幫我|請把|請將|請幫|替我|請依|請用|請從|請整理|請確認|請核對|請測試|查出|查查|請問|請比對|設計|寫一|擬一)",
                s,
            ):
                continue
            op = mode(s)
            if re.search("以前|之前|過去|曾經|當年|原先|舊的|原本", s) and not re.search(FIX, s):
                op = "歷史"
            if (re.search(FIX, s) or correction_context) and op != "歷史":
                op = "更正"
            if temporary:
                op = "暫時"
            a = left_index + offset + z.start()
            b = left_index + offset + z.end()
            field = None
            v = ""
            if not temporary and not re.search(
                ASK
                + "|"
                + QUAL.replace("打算", "(?<![兩一二三四五六七八九十])打算")
                + "|"
                + NEG
                + "|"
                + OTHER
                + "|"
                + conditional,
                original,
            ):
                for key, rx in [
                    ("承辦", r"(?:歸|轉由|改歸|交由)\s*(\S{1,10}?)\s*(?:接手|負責|經手|承辦)$"),
                    (
                        "路徑",
                        r"(?:放|存到|放到|存入|交到)\s*([A-Za-z]:[\\/]\S+)$"
                        if re.search("固定|長期|統一|定案", original)
                        else r"(?!)",
                    ),
                    (
                        "設備",
                        r"(?:分到|分配到|分配給我們)\s*(.{1,20})$"
                        if re.search("設備|機器", original)
                        else r"(?!)",
                    ),
                    (
                        "預算",
                        r"(?:批了|核准|核定)\s*([零一二三四五六七八九十兩千百萬億\d,.]+元?)$"
                        if re.search("預算", original)
                        else r"(?!)",
                    ),
                ]:
                    x = re.search(rx, s)
                    if x:
                        field, v = key, x[1]
                        break
                if not field:
                    x = re.search(
                        "("
                        + KEY
                        + r"|交期)(?:那欄|這欄|統一|現在|目前|請|正式|其實|現已|已)*(?:改填|改寫為|拍板(?:為|在)?|定案為|延到|提前到|延至|調整至|減成|增加至|填|其實是)\s*(.+)",
                        s,
                    )
                    if x:
                        field, v = x.groups()
                        field = "期限" if field == "交期" else field

            pref = None if field else re.search(PREF, s)
            if pref and not re.search(
                "固定的.{0,5}(?:路徑|交付地|代碼|地點|設備|引擎)|他|對方|他人|同事|她|偏好設定檔", s
            ):
                field = "偏好"
                v = s
                if op == "新增":
                    op = "偏好"
            else:
                match = re.search(
                    "("
                    + KEY
                    + r")\s*(?:的|現在|今天|先|正式|才|長期|最終|已經|目前|改|已|確定|更新|更正|暫時|固定|修正|最後|原定|統一|調整|決定|預設|設定|改定|就|會|敲定)*(?:改為|改回|改用|換成|改成|設為|定為|為了|為|是|使用|採用|選用|換用|選擇|用|放在|改到|改由|交給|由|指派給|換成|訂在|定在|選在|在|到|[:：=])\s*(.+)",
                    s,
                )
                if match and not field:
                    field, v = match.groups()
                if not field:
                    for key, rx in [
                        (
                            "承辦",
                            r"(?:交給|交由|改由|負責人換|指派給|交予|由|讓|請)([^，。；\s]{1,14}?)(?:來)?(?:負責|承辦|處理|接手|經手|接洽|跟進|接管)(?:$|此案|本案)",
                        ),
                        (
                            "承辦",
                            r"(?:負責人|承辦人|窗口)(?:改|換|變更)?(?:給|成|為|是|由|交給|指定)\s*(\S+)",
                        ),
                        (
                            "引擎",
                            r"^(?:我|已|今天|現在|目前|暫時|正式|永久|先|更正|以後|本次|今天先|改為|確定|決定|最後|就|敲定|我們|一律|[\s，,])*(?:改回|改用|換用|換成|使用|採用|用)\s*([a-zA-Z][\w.+-]*?)\s*(?:測試)?$",
                        ),
                        (
                            "地點",
                            r"(?:會議|開會|聚會|碰面|集合)(?:地點)?(?:改在|定在|約在|在|改到|移到)(\S+)",
                        ),
                    ]:
                        m = re.search(rx, s)
                        if m:
                            field, v = key, m[1]
                            break
                if not field:
                    m = re.search(
                        "("
                        + KEY
                        + r")\s*(?:這邊|那邊|就|從現在起|從今天起|我|已經|目前|決定|正式|最後|現在|這次|我們|統一|固定|已|先|正式指定|指定)*(?:拍板為|指定為|選定|定成|敲定|訂為|確認為|設定成|改訂|定下|抓|決定用|確定用|為|是)\s*(.+)",
                        s,
                    )
                    if m:
                        field, v = m.groups()
                if not field:
                    m = re.search(
                        "("
                        + KEY
                        + r")\s*(?:我|這裡|這回|我們|就|正式|最後|這次|已經|統一|固定|現在|直接|從今天起)*(?:敲定在|確定在|定在|鎖定在|鎖在|鎖定|鎖|訂在|訂|定|抓|選|照我說的|挑|採|選擇|選好了|選用|指定為)\s*(.+)",
                        s,
                    )
                    if m:
                        field, v = m.groups()
                if (
                    not field
                    and prev_field
                    and re.match("就叫|就選|定為|叫做|確定是|我選|改為|應該是|就用", s)
                ):
                    field = prev_field
                    v = re.sub("^就叫|^就選|^定為|^叫做|^確定是|^我選|^改為|^應該是|^就用", "", s)
                if not field and prev_field and correction_context:
                    m = re.search(
                        r"(?:應該是|其實是|應為|更正成|更正為|修正為|改成|改為|正確是|要填)\s*(.+)",
                        s,
                    )
                    if m:
                        field, v = prev_field, m[1]
                if (
                    not field
                    and prev_field
                    and re.match("改為|改成|更正為|更正成|應為|正確的是|修正為", s)
                ):
                    field = prev_field
                    v = re.sub("^改為|^改成|^更正為|^更正成|^應為|^正確的是|^修正為", "", s)
            if not field:
                continue
            field = canonical(ALIAS.get(field, field))
            prev_field = field
            if field == "引擎" and re.match("^(?:用|使用)", s) and not project_name:
                continue
            v = v.strip(' 「」『』“”"')
            if field not in ("偏好", "要求", "限制"):
                v = re.sub(r"\s*(?:才對|才正確|了|吧|下訂|就好|才是正確的)$", "", v).strip()
            if field == "地點":
                v = re.sub("^在", "", v)
            if field == "承辦":
                v = re.sub(r"(?:來)?(?:負責|承辦|接手|處理|跟進|經手)$", "", v).strip()
            if field not in ("偏好", "要求", "限制", "任務目標"):
                v = re.split(
                    r"(?:[（(]|但|並且|而且|並非|(?:只是|僅供|先試|測試一下|暫用|測試$)|請記住|請記下)",
                    v,
                )[0].strip(" 「」")
            if (
                not v
                or v not in s
                or re.search(
                    r"待|未知|未定|不明|另議|尚無|未填|不確定|沒人|無人|沒有|留白|未核|誰|不詳|無法|^空$|未確定|已撤|不算|^好$|^否$|未選|未設",
                    v,
                )
            ):
                mark("待確認")
                continue
            if (
                field == "偏好"
                and not pref
                and not re.search("我的偏好|偏好是|偏好為|偏好[:：]", s)
            ):
                continue
            if field == "偏好" and re.search("^我偏好$|^我的偏好$|什麼|哪|不確定|猜", v):
                continue
            claim = dict(field=field, value=v, op=op, lo=a, hi=b)
            ds = dates(s)
            if ds and field != "期限" and re.search(r"起|生效|自|從", s):
                claim["valid"] = ds[0]
            if len(ds) >= 2 and re.search(r"至|到|截至", s) and field != "期限":
                claim.update(valid=ds[0], until=ds[1])
            if op == "更正":
                for c in out:
                    if c["field"] == field and c["op"] not in ("撤回", "恢復"):
                        c["op"] = "歷史"
            out.append(claim)
    if (
        not out
        and not notes
        and project_name
        and not re.search(ASK, body)
        and re.search(KEY + "|更正|採用|敲定|定案|改成|交付失敗|開不起|還原|期限|確認結果", body)
        and not re.match(r"請|幫|替|試著|把|找|讀取|用 |整理|分析|檢查|依照|根據", body.strip())
    ):
        mark("原文待核")
    return out, notes, observations
