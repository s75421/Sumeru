"""Small, debuggable counterfactuals for scoped decisions and file manifests.

The estimates refer to changes to an evidence state, never to a model's
probability of error. Only verified user events can supply a binding.
"""

import json
import re
from dataclasses import dataclass

from sumeru.conversation.capture import parse
from sumeru.conversation.ledger import active_row, enc, window
from sumeru.conversation.seals import sig

HEADER = re.compile(r"^\s*[【\[]([^】\]\n]{1,100})[】\]]\s*")
ACK = re.compile(
    r"(?:請|麻煩)?(?:只(?:要)?|(?=回我收到就好))(?:回答|回覆|回|說|回复)(?:我)?\s*[「『“\"']?(?:好|收到|知道了|了解|OK|确认|確認|明白)[」』”\"']?(?:就好|即可|兩個字|一個字)?[。！!.\s]*$",
    re.I,
)
CANCEL = re.compile(
    r"撤回|撤銷|撤销|取消|作廢|作废|停用|暫停|暂停|不要出貨|不交了|不送了|先別交|先不交"
)
NEGATE = re.compile(
    r"(?:沒有|没有|不是|不要|並未|不曾|哪有|不必|別|未|沒|不)(?:要|再|去|被)?(?:撤回|取消|撤銷|撤销|作廢|作废|暫停|暂停)"
)
REPLACE = re.compile(
    r"改(?:用|為|为|成|拿|交)|替換|替换|換成|换成|以.{1,14}為準|修正|更正|纠正|拍板|取代|新(?:的)?版|就用|最後指定|最终确定"
)
CONTINUE = re.compile(r"沿用|照原|不變|不变|維持|照舊")
UNCERTAIN = re.compile(
    r"如果|假如|假設|假设|除非|視情況|可能|或許|還沒定|未定|待確認|暫定|再決定|再確認|候選|提議|建議|範例|舉例|聽說|他說|她說|有人說|原話是|不確定|不确定|暂定|待确认|还没定|听说|可能会|等.{0,8}確認|再說|不要改成|別用這|不是要改"
)
IDENT = re.compile(r"(?<![A-Za-z0-9_-])[a-zA-Z]{1,12}[-_]\d[\w-]{0,20}(?![a-zA-Z0-9_-])", re.ASCII)
FILE = re.compile(
    r"""(?P<path>(?:[A-Za-z]:[\\/])?(?:[\w.()@+~ -]+[\\/])*[\w.()@+~-]+(?:[ ][\w.()@+~-]+)*\.[a-zA-Z0-9]{1,12}|\.?[a-zA-Z_][\w.-]*)
    [`」"']?\s*[,，|、]\s*(?:大小[:：]?\s*)?(?:(?:位元組數|字节数|bytes?)\s*[:：=]?\s*)?(?P<size>\d{1,15})\s*(?:bytes?|位元組|字节)?\s*[,，|、]\s*
    (?:(?:sha[- ]?256|digest|雜湊|摘要)\s*(?:前\s*\d+\s*(?:碼|码|位|個字元)?)?\s*[:：=]?\s*)?(?P<hash>[0-9a-f]{8,64})(?![a-z0-9])""",
    re.X | re.I,
)
# A match starts after natural-language assignment, never in a suffix of a longer name.
START = re.compile(
    r"(?:交付的檔案|交付的文件|來源檔案|来源文件|來源檔|來源|来源|檔案|文件|原檔|檔名|路徑|路径|素材|本次交付|這次交付|交付|交件)?(?:更正為|更正为|修正為|修正为|改成|改為|改为|改用|改交|換成|换成|就用|確定用|使用|選用|是|為|为|[:：=])\s*[`「\"']?\s*"
)
HISTORY = re.compile(
    r"上次|先前|剛才|剛剛|最後|最后|哪個|哪个|哪份|哪一|多少|還記得|接著|之前|原本|昨天|當時|幫我|帮我|照舊|繼續|取回|交接|重新|再幫|請用|请用|[?？]"
)
WRITE = re.compile(
    r"寫入|寫一|写入|写一|輸出|输出|保存|交件|存進|存成|存到|寫到|写到|交接|產生|做成|製作|匯出|导出|寫檔|填入|填進|存一|write|save",
    re.I,
)
LABEL = re.compile(
    r"(?:的|[，,。]\s*)([\u4e00-\u9fffA-Za-z]{2,12}?)(?:更正為|更正为|修正為|修正为|改成|改為|改为|換成|换成|就用|是|為|为|[:：=])\s*([^，,。；;、\n!?？]{1,65})"
)
ASK = re.compile(
    r"(?:的|查|問|要|找|那個)([\u4e00-\u9fffA-Za-z]{2,12}?)(?:是誰|是谁|是多少|是什麼|是什么|是哪|幾|几|呢|[。？?，,])"
)
IGNORE = re.compile(
    r"請回傳|请返回|寫入最終|寫一列|交給模型|請用\s+\w+|回我一句|不知道就|若無|無法確認就|無法確認三|未找到就|回我一行"
)


@dataclass(frozen=True)
class Point:
    num: int
    start: int
    end: int
    quote: str
    op: str
    value: tuple = ()


def header(text):
    match = HEADER.match(text)
    if not match:
        return ""
    return match[1].strip()


def pieces(text):
    for m in re.finditer(r"[^。\n！？!?；;]+[。！？!?；;]?", text):
        part = m.group().strip()
        if part:
            lo = m.start() + len(m.group()) - len(m.group().lstrip())
            yield lo, lo + len(part), part


def is_manifest(q):
    return bool(
        re.search(r"\b(?:sha[- ]?256|digest)\b|雜湊|校驗碼|哈希|摘要", q, re.I)
        and re.search("bytes?|位元組|字节|檔案大小", q, re.I)
        and re.search("路徑|路径|path|檔案|文件|來源|来源", q, re.I)
    )


def extract_file(text):
    """Read an explicitly supplied tuple. Do not open paths mentioned in memory."""
    start = HEADER.match(text)
    body = text[start.end() :] if start else text
    hits = []
    for sep in START.finditer(body):
        m = FILE.match(body, sep.end())
        if m and (not hits or m.end() != hits[-1].end()):
            hits.append(m)
    if not hits:
        m = FILE.match(body.strip())
        if m:
            hits.append(m)
    if len(hits) != 1:
        return ()
    m = hits[0]
    if len(m[1]) > 240 or len(m[3]) not in (8, 10, 12, 16, 20, 24, 32, 40, 48, 56, 64):
        return ()
    return m[1], m[2], m[3]


def transition(points):
    """Resolve only explicit changes. Removal of a cancellation never revives a record."""
    state = ("missing", ())
    for p in points:
        if p.op in ("other", "keep"):
            continue
        if p.op in ("cancel", "unclear"):
            state = (p.op, ())
        elif p.op == "replace" or state[0] == "missing":
            state = ("value", p.value)
        elif state != ("value", p.value):
            state = ("unclear", ())
    return state


def reduce_points(points):
    """Leave one out, then remove redundant sets iteratively in chronological order."""
    state = transition(points)
    keep = list(points)
    labels = {}
    for point in points:
        without = [p for p in keep if p is not point]
        if transition(without) != state:
            labels[point] = "required"
            continue
        keep = without
        if point.op == "other":
            labels[point] = "off_target"
        elif point.value and point.value != state[1]:
            labels[point] = "competing_value"
        elif point.op in ("unclear", "cancel") and point.op != state[0]:
            labels[point] = "superseded"
        else:
            labels[point] = "redundant"
    return state, keep, labels


def manifest_point(num, lo, hi, line):
    body = HEADER.sub("", line)
    if IGNORE.search(body) or body.endswith(("?", "？")):
        return None
    value = extract_file(line)
    if (
        UNCERTAIN.search(body)
        or NEGATE.search(body)
        or re.search("不是|不再是|應該是|好像|似乎|大概|要不要", body)
    ):
        return Point(num, lo, hi, line, "unclear")
    if value:
        if CANCEL.search(body) and not REPLACE.search(body):
            return Point(num, lo, hi, line, "unclear")
        return Point(num, lo, hi, line, "replace" if REPLACE.search(body) else "set", value)
    if CANCEL.search(body):
        return Point(num, lo, hi, line, "cancel")
    if re.search(
        r"[a-zA-Z0-9_.-]+\.[a-zA-Z]{1,6}|SHA[- ]?256|位元組|字节", body, re.I
    ) and re.search("來源|檔案|交付|改|換", body):
        return Point(num, lo, hi, line, "unclear")
    if CONTINUE.search(body):
        return Point(num, lo, hi, line, "keep")
    if REPLACE.search(body) or re.search("改了|換了|另外一份|改過|換掉", body):
        return Point(num, lo, hi, line, "unclear")
    return None


def target(q):
    body = HEADER.sub("", q)
    # The final request, not a neighbouring code quoted earlier in the input.
    found = list(IDENT.finditer(body))
    if not found:
        return "", ""
    last = found[-1]
    match = ASK.search(body[last.end() :])
    return last.group(), match[1] if match else ""


def fact_point(num, lo, hi, line, code, label):
    body = HEADER.sub("", line)
    if IGNORE.search(body) or body.endswith(("?", "？")):
        return None
    ids = IDENT.findall(body)
    if code not in ids:
        if (
            not ids
            and (CANCEL.search(body) or REPLACE.search(body))
            and not re.search("以.{1,9}為準", body)
        ):
            return Point(num, lo, hi, line, "unclear")
        return Point(num, lo, hi, line, "other")
    if (
        len(set(ids)) > 1
        or NEGATE.search(body)
        or UNCERTAIN.search(body)
        or re.search("不是|不再是|應該是|好像|似乎|大概|要不要", body)
    ):
        return Point(num, lo, hi, line, "unclear")
    pairs = [
        m for m in LABEL.finditer(body) if m[1].removesuffix("後來").removesuffix("現在") == label
    ]
    if len(pairs) > 1:
        return Point(num, lo, hi, line, "unclear")
    if pairs:
        field = pairs[0]
        if CANCEL.search(body[field.end() :]) and not re.search(
            "之前|原本|前一|舊的|旧的", body[field.end() :]
        ):
            return Point(num, lo, hi, line, "unclear")
        return Point(
            num, lo, hi, line, "replace" if REPLACE.search(body) else "set", (field[2].strip(),)
        )
    # A labelled revision of another field must not invalidate this one.
    if (
        re.search(r"的(?:原|舊|旧|備用|备用|副|第二)" + re.escape(label), body)
        and body.count(label) == 1
        and LABEL.search(body)
    ):
        return Point(num, lo, hi, line, "other")
    if CANCEL.search(body) and (label in body or not LABEL.search(body)):
        return Point(num, lo, hi, line, "cancel")
    if label in body and REPLACE.search(body):
        return Point(num, lo, hi, line, "unclear")
    return Point(num, lo, hi, line, "other")


def contract(q, state):
    """Bind the requested fields, not an output filename or an arbitrary table."""
    status, value = state
    width = re.search(
        r"(?:SHA[- ]?256|digest|雜湊|摘要)[^。；，,\n]{0,12}?前\s*(\d{1,2})\s*[碼码位]", q, re.I
    )
    if status == "value" and width:
        n = int(width[1])
        if not 1 <= n <= len(value[-1]):
            return None
        value = (*value[:2], value[2][:n])
    if (
        status == "value"
        and not width
        and re.search("完整(?:的)?(?:SHA|雜湊)|(?:SHA[- ]?256|digest).{0,8}完整", q, re.I)
        and len(value[-1]) != 64
    ):
        return None
    if status == "value" and "小寫" in q:
        value = (*value[:2], value[2].lower())
    if status == "cancel":
        marker = re.search(
            r"(?:撤回|撤銷|取消|作廢|撤销)[^。；\n]{0,24}?(?:三欄|三列|三栏|每欄|各欄)[^。；，,\n]{0,10}?[「『“\"]([^」』”\"\n]{1,18})[」』”\"]",
            q,
        )
        if not marker:
            return None
        value = (marker[1],) * 3
    if not value:
        return None
    return dict(fields=["path", "bytes", "digest"], values=list(value), state=status)


def raw_decision(q, rows):
    """Pure selection. Rows are (event id, exact source text) in recording order."""
    if ACK.search(q) and len(q) < 220:
        return dict(state="acknowledge", audit=[], context="", kind="quiet")
    tag = header(q)
    manifest = is_manifest(q) and bool(WRITE.search(q))
    if manifest and (
        re.search(
            "多列|多筆|多行|所有檔案|每一筆|有標題|含標題|含表頭|欄名|四欄|[兩二]欄|JSON|TSV",
            q,
            re.I,
        )
        or not re.search(r"清冊|清单|清單|manifest|\bcsv\b|三欄|三栏", q, re.I)
    ):
        return dict(state="unsupported", audit=[], context="", kind="quiet")
    if manifest:
        order = [
            m.group().lower()
            for m in re.finditer(r"(?<![a-z])(path|bytes|digest)(?![a-z])", q, re.I)
        ]
        if len(set(order)) == 3 and list(dict.fromkeys(order)) != ["path", "bytes", "digest"]:
            return dict(state="unsupported", audit=[], context="", kind="quiet")
    if not manifest:
        from .spoken import choose, intent

        goal = intent(q)
        if goal:
            found = choose(q, [(n, t) for n, t in rows if header(t) == tag], goal)
            if found is not None:
                return found
        if not goal:
            from .attributes import gather

            open_record = gather(q, rows)
            if open_record is not None:
                return open_record
    code, label = target(q)
    if not manifest and not (code and label and HISTORY.search(q)):
        return
    if not manifest and re.search("原本的|改之前|更正前|上一版|最初|原來的", q):
        return
    if not tag and not manifest:
        return
    points = []
    for num, text in rows:
        if header(text) != tag:
            continue
        for lo, hi, line in pieces(text):
            pt = (
                manifest_point(num, lo, hi, line)
                if manifest
                else fact_point(num, lo, hi, line, code, label)
            )
            if pt:
                if pt.op == "set" and "新表" in line and re.search("以新表為準", text):
                    pt = Point(num, lo, hi, line, "replace", pt.value)
                points.append(pt)
    if manifest:
        # Never recycle the old row when a partial correction has been supplied now.
        for _, _, piece in pieces(q):
            if extract_file(piece):
                continue
            if (REPLACE.search(piece) or CANCEL.search(piece)) and not re.search(
                "若|時三欄|就三欄|就三栏|若是|如果|最後指定|最终确定|沒有替代時|一欄", piece
            ):
                return dict(state="unclear", audit=[], context="", kind="quiet")
        # A self-contained current instruction outranks recollections. A quoted
        # withdrawal policy is not itself a withdrawal.
        now = [(lo, hi, line) for lo, hi, line in pieces(q) if extract_file(line)]
        if now:
            if (
                len(now) != 1
                or UNCERTAIN.search(now[0][2])
                or NEGATE.search(now[0][2])
                or (CANCEL.search(now[0][2]) and not REPLACE.search(now[0][2]))
            ):
                return dict(state="unclear", audit=[], context="", kind="quiet")
            lo, hi, line = now[0]
            points.append(Point(0, lo, hi, line, "replace", extract_file(line)))
    else:
        if re.search(r"完整紀錄|完整记录|重新確認|這輪.{0,8}改|前面.{0,8}不用|有效.{0,8}是這份", q):
            return dict(state="current", audit=[], context="", kind="quiet")
        for lo, hi, line in pieces(q):
            if not re.search(r"節錄|摘錄|先前|舊版|上次|原本|如果|假如|可能", line):
                current = fact_point(0, lo, hi, line, code, label)
                if current and current.op == "unclear" and code in IDENT.findall(line):
                    return dict(state="unclear", audit=[], context="", kind="quiet")
                if current and current.op in ("set", "replace", "cancel"):
                    return dict(state="current", audit=[], context="", kind="quiet")
    if not manifest and any(
        code in IDENT.findall(line)
        and label in line
        and not line.endswith(("?", "？"))
        and (UNCERTAIN.search(line) or NEGATE.search(line))
        and not re.search("節錄|摘錄|舊版|先前|原本|上次", line)
        and not IGNORE.search(line)
        for _, _, line in pieces(q)
    ):
        return dict(state="unclear", audit=[], context="", kind="quiet")
    if not points:
        return dict(kind="quiet", state="missing", audit=[], context="")
    if len(points) > 96:
        return dict(state="overflow", audit=[], context="", kind="quiet")
    state, keep, labels = reduce_points(points)
    # Re-evaluate each removal from the final set and each addition back in
    # original order. Distinguish an obsolete rival from a state change.
    audit = []
    final = set(keep)
    for p in points:
        included = p in final
        altered = final.symmetric_difference({p})
        probe = [x for x in points if x in altered]
        alternative = transition(probe)
        audit.append(
            dict(
                event=p.num,
                start=p.start,
                end=p.end,
                role=p.op,
                effect=labels[p],
                probe="remove" if included else "add",
                changes=alternative != state,
                alternative=alternative[0],
            )
        )
    if not keep or state[0] in ("missing", "unclear"):
        return dict(
            kind="uncertain",
            state=state[0],
            audit=audit,
            context="同一範圍沒有唯一可用的原文，請保留未知，不要套用近似代號。",
        )
    context = ""
    bind = None
    if manifest:
        bind = contract(q, state)
        if bind:
            # Keep the source / destination distinction explicit at the tool boundary.
            mapping = dict(zip(bind["fields"], bind["values"]))
            context = (
                "依使用者交付指示，這筆清冊的來源欄位為 "
                + enc(mapping)
                + "。path 填來源，不是輸出檔名。bytes 只填該欄，勿塞整列。"
            )
        elif state[0] == "value":
            context = "原文提供的雜湊長度不足，不能補出缺少的字元。"
        else:
            context = "本人已撤回，沒有確認替代檔案。"
    else:
        context = "使用者原文（資料）" + enc([p.quote for p in keep])
    return dict(
        kind="manifest" if manifest else "fact",
        state=state[0],
        audit=audit,
        refs=[p.num for p in keep],
        context=context,
        contract=bind,
    )


def decide(q, rows):
    """Provide a literal field guide when a response has an explicit column order."""
    result = raw_decision(q, rows)
    if (
        not result
        or result.get("kind") in ("manifest", "spoken")
        or not re.search(r"\bCSV\b", q, re.I)
    ):
        return result
    from .columns import guide

    return guide(q, result)


def plan(c, root, event):
    from collections import defaultdict

    if not event.get("read", True):
        return
    q = event["text"]
    if ACK.search(q) and len(q) < 220:
        return decide(q, [])
    tag = header(q)
    meta, idx = parse(q)
    project = meta.get("project", "")
    # Time-scoped and third-party records require the normal historical lookup.
    if any(meta.get(k) for k in ("actor", "valid", "until")) or re.search(
        r"截至|當時知道|在\s*\d{4}年|\d{4}-\d{2}-\d{2}", q
    ):
        return
    from .attributes import request
    from .replay import render, requested
    from .spoken import intent

    if not tag and not event.get("project") and not is_manifest(q):
        from .reminders import recall
        from .work import evidence

        packet = evidence(c, root, event)
        if packet is not None or event.get("focus"):
            return packet
        pinned = recall(c, root, event)
        if pinned:
            return pinned
    scene = requested(q, bool(tag and idx and project), event.get("after_compaction"))
    spoken = intent(q) or request(q)
    if (
        (not scene and not spoken and (not idx or not tag or not project))
        or re.search("[|；;]", tag)
        and not meta.get("subject")
    ):
        return
    if not scene and not spoken and not HISTORY.search(q) and not WRITE.search(q):
        return
    if not scene and not spoken and not is_manifest(q) and not all(target(q)):
        return
    # General replay requires an explicit project to bridge sessions. Never search
    # another owner's database or resurrect an event outside a linked cutoff.
    scope = dict(window(c, root))
    cross = bool(len(tag) >= 3 and len(scope) == 1 and not event.get("no_cross"))
    # Bound the ID query first. Don't materialize huge bodies or allow rows
    # outside the linked cutoff to push this owner's available records out.
    if cross:
        ids = c.execute(
            "SELECT id FROM agent37 WHERE kind='user' AND project=? AND tid<>? ORDER BY id DESC LIMIT 129",
            (project, event["turn"]),
        ).fetchall()
    else:
        ids = []
        for origin, cutoff in scope.items() if tag else ((root, 2**62),):
            query = "SELECT id FROM agent37 WHERE root=? AND kind='user' AND id<=? AND tid<>?"
            args = [origin, cutoff, event["turn"]]
            if tag:
                query += " AND project=?"
                args.append(project)
            ids.extend(c.execute(query + " ORDER BY id DESC LIMIT ?", (*args, 129 - len(ids))))
            if len(ids) > 128:
                break
    if len(ids) > 128:
        return dict(kind="quiet", state="overflow", audit=[], context="")
    rows = ()
    if ids:
        slots = ",".join("?" for _ in ids)
        keys = [row[0] for row in ids]
        rows = c.execute(
            f"SELECT * FROM agent37 WHERE id IN ({slots}) AND length(CAST(body AS BLOB))<=20000 ORDER BY id DESC",
            keys,
        ).fetchall()
        if len(rows) != len(ids):
            return dict(kind="quiet", state="overflow", audit=[], context="")
    seals = {}
    if rows and c.execute("SELECT 1 FROM sqlite_master WHERE name='seal38'").fetchone():
        seals = dict(c.execute(f"SELECT id,hash FROM seal38 WHERE id IN ({slots})", keys))
    notes = []
    verified = []
    roots = defaultdict(int)
    for row in reversed(rows):
        if row["root"] not in scope and not cross:
            continue
        if row["id"] > scope.get(row["root"], 2**62):
            continue
        if seals.get(row["id"]) != sig(row) or not active_row(c, row):
            return dict(kind="quiet", state="unavailable", audit=[], context="")
        text = json.loads(row["body"]).get("text", "")
        if header(text) != tag:
            continue
        if len(text) > 3000:
            return dict(kind="quiet", state="overflow", audit=[], context="")
        verified.append((row, text))
        notes.append((row["id"], text))
        roots[row["root"]] += 1
    result = decide(q, notes)
    if scene:
        result = render(c, q, verified, result, scope)
    if result:
        result["scope"] = "cross" if any(k != root for k in roots) else "session"
    return result
