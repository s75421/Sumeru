"""Assemble relevant conversation history, handoffs and job progress."""

import json
import re
import time
from contextlib import closing

from .ledger import active_row, db, digest, enc, history, init, shortcut, units, window
from .provenance504 import advance, other_retirement, prior_job, push, turn_reason, visible_source
from .receipt504 import completion_state, conflicting, extract, projection, terms
from .retirement import Guard
from .retirement import index as index_retirement


def chunks(text, q, cap=400):
    if len(text) <= cap:
        return text
    # A unique literal object ID is a better locator than the last common word in the question.
    identifiers = [u for u in re.findall(r"[a-zA-Z0-9_-]{4,}", q) if any(x.isdigit() for x in u)]
    if identifiers:
        hits = [
            i
            for i, line in enumerate(text.splitlines())
            if any(
                re.search(r"(?<![a-zA-Z0-9_-])" + re.escape(key) + r"(?![a-zA-Z0-9_-])", line, re.I)
                for key in identifiers
            )
        ]
        if 0 < len(hits) <= 3:
            lines = text.splitlines()
            head = lines[0][:90] if 0 not in hits else ""
            if len(lines) > 5:
                result = head + "…" + " … ".join(lines[i] for i in hits) + "…"
                if len(result) <= cap:
                    return result
    at = max([text.lower().rfind(t) for t in units(q)] + [0])
    start = max(0, min(at - cap // 3, len(text) - cap))
    return (
        ("…" if start else "")
        + text[start : start + cap]
        + ("…" if start + cap < len(text) else "")
    )


def quotes(c, scope, e, epoch, manual=False, guard=None):
    q = e["text"]
    keys = set(units(q))
    rows = history(c, scope, "user", 32, q, e["turn"])
    guard = guard or Guard(c, scope)
    if not manual:
        rows = [
            x for x in rows if not guard.text(json.loads(x["body"])["text"], x["project"] or "一般")
        ]
    if e.get("project") and (manual or e["project"] != "一般"):
        rows = [row for row in rows if (row["project"] or "一般") == e["project"]]
    assistant = bool(
        re.search(
            "你.{0,7}(?:提過|說過|說的|提出|建議|給我|提的|列的|給的|寫的|分析|講的|選項|方案|列出|推薦|回答)|第.{1,2}(?:個|項)方案",
            q,
        )
    )
    if not rows and not assistant and not manual:
        return []

    def score(row):
        return len(keys.intersection(units(json.loads(row["body"])["text"])))

    related = bool(
        re.search(
            "之前|剛才|上次|先前|剛剛|繼續|接著|原本|前面|還記得|講過|一開始|一樣|剛那|說好|當時|照舊|那個|那份|後來|換成|繼續|改成|剛說|還有|別再|我們|做到哪|第.{1,3}[個項筆本]|確定|才說|最後|重來|我說|要你|交代|比照|你說|先停|剛講|先做|那就|哪個|剩下|剛提|到底|剛那|原先|照我|前一|上面|記不記|剛的|提到|你提|你剛|你還|講的|有講",
            q,
        )
    )
    scored = [score(x) for x in rows]
    if (
        not manual
        and not related
        and not assistant
        and not any(scored)
        and not (len(q) <= 14 and epoch and re.search("那|這|再|呢", q))
    ):
        return []
    if not manual and not epoch and not e.get("long") and len(scope) < 2:
        return []
    # Select windows of intact turns, never take a single line as the new rule.
    rank = sorted(range(len(rows)), key=lambda i: (scored[i], rows[i]["id"]), reverse=True)
    chosen = {}

    def take(i):
        if 0 <= i < len(rows) and len(chosen) < (12 if manual else 9):
            chosen[rows[i]["id"]] = rows[i]

    for i in rank[:3]:
        if scored[i]:
            take(i)
    if (epoch or manual) and re.search(
        "那|又|原[本先]|最早|開始|之前|剛才|前面|接著|其他|最初|後面", q
    ):
        prior = c.execute(
            "select sources from seen37 where root=? and tid<>? and sources<>'[]' order by rowid desc limit 1",
            (scope[0][0], e["turn"]),
        ).fetchone()
        if prior:
            picks = json.loads(prior[0])
            for i, x in enumerate(rows):
                if x["id"] in picks and (
                    scored[i]
                    or not any(scored)
                    or len(rows) <= 12
                    or re.search("最早|原本|那.+呢|更正以前|一開始", q)
                ):
                    if not re.search("[?？]", json.loads(x["body"])["text"]):
                        take(i)
    for i in rank[:2]:
        if scored[i]:
            for k in [1, -1, 2, -2]:
                take(i + k)
    if len(rows) > 9 and not any(scored) and not chosen and related:
        for i in range(len(rows) - 1, -1, -1):
            if re.search(
                "更正|改交|更改|定案|先不要|我說|我決定|後來|說錯|交給|我規定|我希望|只有",
                json.loads(rows[i]["body"])["text"],
            ):
                take(i)
            if len(chosen) >= 4:
                break
    for i in range(len(rows) - 1, -1, -1):
        if len(rows) <= 9 or i >= len(rows) - 4 or manual:
            take(i)
    if assistant or manual:
        arows = history(c, scope, "assistant", 12, q, e["turn"])
        if not manual:
            arows = [
                x
                for x in arows
                if not guard.text(json.loads(x["body"])["text"], x["project"] or "一般")
            ]
        if e.get("project") and (manual or e["project"] != "一般"):
            arows = [x for x in arows if (x["project"] or "一般") == e["project"]]
        for x in sorted(arows, key=lambda r: (score(r), r["id"]), reverse=True)[:2]:
            chosen[x["id"]] = x
    # Repeated batch prompts are commonly the bulk of the history. Drop repeated forms
    # only when there is stronger independent task evidence and no matching field.
    if len(rows) > 9 and not manual:
        from collections import Counter

        groups = Counter()
        grams = {}
        for x in rows:
            grams[x["id"]] = set(units(json.loads(x["body"])["text"]))
            groups.update(grams[x["id"]])

        def repetitive(x):
            g = grams.get(x["id"], set())
            return (
                len(g) >= 6
                and sum(groups[u] >= max(4, len(rows) // 3) for u in g) >= 0.58 * len(g)
                and not g & keys
            )

        slim = {i: r for i, r in chosen.items() if not repetitive(r)}
        if slim:
            chosen = slim
    out = []
    budget = 4900 if manual else 1900
    for x in sorted(chosen.values(), key=lambda r: (score(r), r["id"]), reverse=True):
        if budget < 80:
            break
        if not manual and x["kind"] == "assistant" and turn_reason(c, x, guard):
            continue
        msg = json.loads(x["body"])["text"]
        if not msg:
            continue
        excerpt = chunks(msg, q, min(budget, 900 if x["kind"] == "assistant" else 550))
        out.append([x["id"], "本人" if x["kind"] == "user" else "助手說法未驗", excerpt])
        budget -= len(excerpt)
    return sorted(out)


def entries(c, scope, query=""):
    records = []
    requested = terms(query) if query else {}
    for r in history(c, scope, "jobs", 180):
        if not visible_source(c, r):
            return []  # No promotion of an earlier state after a damaged observation.
        packet = json.loads(r["body"])
        source = digest(enc([r["root"], r["tid"], packet["call"]])) if packet.get("call") else ""
        for i, j in enumerate(packet["rows"]):
            # Recheck pre-5.1 typed observations without rewriting the source.
            eligible = j.get("error") in (None, "", "missing") and not j.get("retirement")
            values = j.get("facts504")
            check = eligible and isinstance(values, dict)
            invalid = check and conflicting(values)
            if check and not invalid and j.get("kind") == "job" and not j.get("error"):
                state, invalid = completion_state(values, j.get("state"))
                if state == "partial" and state != j.get("state"):
                    j = dict(j, state=state, label="部分完成", acceptance="unknown")
            if invalid:
                j = dict(
                    j,
                    state="unknown",
                    label="尚待核對",
                    acceptance="unknown",
                    error="state_conflict",
                    detail="欄位有矛盾，數量待核",
                )
                j.pop("facts504", None)
                j.pop("artifact", None)
            elif requested and eligible:
                index = packet.get("index504", {}).get(str(i))
                if found := projection(index, requested):
                    j = dict(j, facts504={**j.get("facts504", {}), **found})
            records.append(
                dict(
                    j,
                    workspace=r["project"] or "一般",
                    ts=r["at"],
                    event_id=str(r["id"]) + "." + str(i),
                    call_id=str(r["id"]),
                    source_call=source,
                    receipt_sha=packet.get("sha", ""),
                )
            )
    return records


def job_context(c, scope, q, project="", guard=None, manual=False):
    from .jobs import _ORD, PROGRESS, _intent, lookup, unrelated_request

    if unrelated_request(q):
        return

    if not PROGRESS.search(q) and not re.search(
        "停一下|停止|接續|進度|查一下|跑到|工單|案號|清單|哪一?本|第.{1,3}[本項個筆]|繼續|完成|接著|重送|重跑|停掉|停下|暫停|子智能體|子代理|分工|背景|還在跑|結果|續作|重做|怎樣了|做到哪|好了沒|哪個案|卡住|驗收|出錯|失敗|修好|任務|交接",
        q,
    ):
        return
    rows = entries(c, scope, q)
    if not rows:
        return
    project = project or ""
    selected = [name for name in {r["workspace"] for r in rows} if name != "一般" and name in q]
    if project and (project != "一般" or not selected):
        selected = [project]
    if selected:
        rows = [r for r in rows if r["workspace"] in selected]
        if not rows:
            return
    guard = guard or Guard(c, scope)
    intent = _intent(q)[0]
    archive = manual and intent == "check"
    # Resolve exact, structured source coordinates before qualifying the
    # job. A change of tool version alone is never proof of a fresh job.
    selectors = re.findall(
        r"(?<![a-zA-Z0-9_])(source_instance|generation_id|tool|version)\s*=\s*([a-zA-Z0-9_.:-]+)", q
    )
    if selectors:
        rows = [r for r in rows if all(r.get(k) == v for k, v in selectors)]
        if not rows:
            return dict(案號未定="來源或代次無法核對。")
    # A shortened identifier does not authorize resolving a different, sole
    # remaining ticket. Never expand a partial key into a full object.
    mentions = {k.casefold() for k in re.findall(r"[a-zA-Z0-9_-]+", q)}
    short = {s for s in mentions if 6 <= len(s) < 32 and re.fullmatch("[a-f0-9]+", s)}
    if short and any(r.get("ref") and len(r["ref"]) == 32 for r in rows):
        return dict(案號未定="只有部分案號，請核對完整編號。")
    # Spend the bounded source budget on explicitly requested objects first,
    # then on the newest receipts. Original list positions remain intact.
    for row in reversed(rows):
        if (row.get("ref") or "").casefold() in mentions:
            guard.reason(row)
            other_retirement(guard, row)
    hidden, live = [], []
    for r in reversed(rows):
        (hidden if (guard.reason(r) or other_retirement(guard, r)) else live).append(r)
    live.reverse()
    hidden.reverse()
    if hidden:
        if _ORD.search(q) or re.search("剛才|剛剛|最新清單|上一份清單|最後一次清單", q):
            # Resolve position against the unfiltered list. A hole is never
            # permission to reinterpret the same ordinal on an older list.
            original = lookup(rows, q, archive=True)
            if (
                original["ambiguous"]
                or not original["matches"]
                or any((guard.reason(r) or other_retirement(guard, r)) for r in original["matches"])
            ):
                return dict(案號未定="該次清單項目已退出或不明，請核對原始清單。")
        # Never reinterpret an explicit reference as a different surviving job.
        direct = {
            r["ref"]
            for r in hidden
            if r["ref"].casefold() in mentions
            or (
                any(s in r["ref"] for s in ".:")
                and re.search(r"(?<![a-z0-9_-])" + re.escape(r["ref"]) + r"(?![a-z0-9_-])", q, re.I)
            )
        }
        if direct:
            if not archive or len(direct) != 1:
                return dict(案號未定="指定工作已退出或尚未核實，查原工具核對，勿據此續作。")
            archived = [r for r in hidden if r["ref"] in direct]
            if len({(r["workspace"], r["tool"]) for r in archived}) != 1:
                return dict(案號未定="不同來源有同一案號，須核對原件。")
            return dict(
                退役歷史=[
                    dict(
                        {
                            k: r[k]
                            for k in (
                                "event_id",
                                "tool",
                                "ref",
                                "state",
                                "error",
                                "ts",
                                "generation_id",
                                "source_instance",
                                "version",
                            )
                            if r.get(k)
                        },
                        退出核對=(guard.reason(r) or other_retirement(guard, r)),
                        數量="現況不適用",
                    )
                    for r in archived[-8:]
                ],
                提示="已退出或有爭議。僅可追溯當時回條，不能據此續作。",
            )
        if any(r.get("title") and r["title"] in q for r in hidden):
            return dict(案號未定="同名工作已退出或有爭議，請核對案號。")
        if (
            intent in ("resume", "stop", "restart")
            and live
            and not _ORD.search(q)
            and hidden[-1]["call_id"] == rows[-1]["call_id"]
            and hidden[-1]["call_id"] != live[-1]["call_id"]
            and not any(
                (r.get("ref") or "").casefold() in mentions or r.get("title") and r["title"] in q
                for r in live
            )
        ):
            return dict(案號未定="最後一筆已退出或有疑義，請先核對目標，勿改用較早的工單。")
        rows = live
        if not rows:
            return
    if (
        not selected
        and len({r["workspace"] for r in rows if r.get("ref")}) > 1
        and not any(r.get("ref") and r["ref"] in q for r in rows)
    ):
        return dict(案號未定="多個專案，先確認目標。")
    # A sole ticket is not evidence that an arbitrary new subject denotes it.
    # Keep status ellipses, exact references and existing names, not destinations.
    m = PROGRESS.search(q)
    if m and not any(r.get(k) and str(r[k]) in q for r in rows for k in ("ref", "title", "tool")):
        lead = q[: m.start()].strip()
        if re.search(r"到哪.{0,4}(?:資料夾|目錄|地址|地方|集合|下載)", q):
            return
        if (
            lead
            and not selected
            and not re.search(
                r"我|剛|上次|那|這|目前|現在|已經|請|幫|工作|任務|工單|案號|進行|輸出|處理|背景|執行|檔案|程序|書冊|子代理|第.{1,3}[筆本個項]|怎樣|還|結果|請問",
                lead,
            )
        ):
            return
    packet = lookup(rows, q)
    found = packet.get("matches", [])
    if packet.get("ambiguous"):
        return dict(案號未定=packet["reason"], 範圍="多案或資料不完整，先核對對象，勿猜案號。")
    if not found:
        return
    if intent == "resume" and any(
        r.get("kind") == "job"
        and (
            r.get("state")
            in ("completed", "stopped", "failed", "timeout", "unknown", "stop_requested")
            or r.get("acceptance") == "rejected"
            or r.get("error")
        )
        for r in found
    ):
        return dict(案號未定="舊回條已結束、失敗或有疑義，須先核對原工具，勿直接續作。")
    jobs = [
        {
            k: v
            for k, v in x.items()
            if k
            in (
                "tool",
                "ref",
                "kind",
                "label",
                "title",
                "matched_ordinal",
                "list_event_id",
                "detail",
                "facts504",
                "trace504",
                "state",
                "observed_at",
                "parent_ref",
                "late",
                "mode",
                "acceptance",
                "attempt_id",
                "source_instance",
                "generation_id",
                "order_basis",
                "counterparts",
                "gap",
                "last_known",
                "event_id",
                "artifact",
                "version",
                "error",
                "ts",
            )
            and v
        }
        for x in found[:4]
    ]
    if not jobs:
        return
    hint = "當時進度看同案回條，驗收另計。查現況需原工具核對。完成不代表交付。"
    if any(j.get("gap") == "reduced" for j in jobs):
        hint += " 大型回條只保留結構摘要。"
    if any(j.get("facts504") for j in jobs):
        hint += " 數量只屬當次欄位，缺欄未知。清單單列不得推算總量。"
    if any(j.get("facts504", {}).get("索引不完整") for j in jobs):
        hint += " 回條欄位索引不完整，未列的數量未知，不能推算。"
    if any(j.get("gap") not in (None, "", "reduced") for j in jobs):
        hint += " 回條有缺口，請依工作編號核對原工具。"
    if any(
        j.get("error")
        in ("state_conflict", "time_conflict", "attempt_conflict", "receipt_conflict")
        for j in jobs
    ):
        hint += " 證據有矛盾，不能任選一筆當成定案。"
    return dict(過去工單=jobs, 提示=hint)


def handoff(c, root, e, raw, i):
    if not isinstance(raw, dict) or raw.get("error"):
        return
    code = raw.get("id")
    action = e["args"].get("action")
    if not code or not isinstance(code, str):
        return
    if action == "save" and raw.get("state") == "ready":
        c.execute(
            "insert or replace into offers37 values(?,?,?,?)", (code, root, i, raw.get("mode", ""))
        )
    elif action == "take" and raw.get("state") == "taken":
        if not c.execute(
            "insert or ignore into accepted37 values(?,?,?,?)", (code, root, i, raw.get("mode", ""))
        ).rowcount:
            return
        c.execute("delete from linked37 where dest=?", (root,))
        row = c.execute("select * from offers37 where code=?", (code,)).fetchone()
        if raw.get("mode") == "restart":
            c.execute("delete from linked37 where dest=?", (root,))
        if row and row["mode"] == "resume" and raw.get("mode") == "resume" and row["src"] != root:
            c.execute(
                "insert or ignore into linked37 values(?,?,?,?)",
                (root, row["src"], row["upto"], code),
            )


def before(c, root, epoch, e, manual=False, paused=False):
    scope = window(c, root)
    if not e.get("prior") and (epoch or len(scope) > 1):
        for x in reversed(history(c, scope, "scope", 1)):
            v = json.loads(x["body"])
            if time.time() - x["at"] < 1800:
                e["prior"] = {k: v[k] for k in ("project", "subject") if k in v}
            break
    if paused:
        return {}
    q = e["text"]
    quoteset = []
    guard = Guard(c, scope)
    if not e.get("project") and (e.get("prior") or {}).get("project"):
        e = dict(e, project=e["prior"]["project"])
    jobs = job_context(c, scope, q, e.get("project", ""), guard, manual)
    if not manual:
        try:
            ready = advance(c)
            if not jobs and not epoch and len(scope) == 1:
                jobs = prior_job(c, root, e, ready)
        except (KeyError, TypeError, ValueError, RuntimeError):
            pass  # A broken optional index must not displace current-session evidence.
    if (
        not jobs
        or manual
        or (jobs.get("案號未定") and not re.search("案號|工單|清單|進度|第.{1,3}本", q))
    ):
        quoteset = quotes(c, scope, e, epoch, manual, guard)
    out = {}
    if quoteset and manual:
        for entry in quoteset:
            src = c.execute("SELECT * FROM agent37 WHERE id=?", (entry[0],)).fetchone()
            if src and (why := turn_reason(c, src, guard)):
                out.setdefault("歷史失效警示", []).append(
                    {"編號": entry[0], "原因": why, "用途": "只供回查，不可續作"}
                )
    if quoteset:
        out["歷史摘錄（依先後，編號可回查）"] = quoteset
        out["判讀"] = (
            "本輪要求優先。注意後續更正、不同對象與例外。舊指令只作歷史，不代表現在要執行。未說明的部分保留未知。"
        )
    if (
        quoteset
        and re.search("原樣|逐字|只寫|只填|照抄|一字不改", q)
        and re.search("文字|內容|那段|裡面|引號|標題|檔名|批號|標頭", q)
    ):
        values = [
            {"編號": i, "引號內文字": m}
            for i, role, line in quoteset
            if role == "本人"
            for m in re.findall("「([^「」]{1,120})」", line)
        ]
        if 0 < len(values) <= 8:
            out["如本輪只需原文中的值，按對象取引號內文，勿連同整句交件"] = values
    if jobs and (not quoteset or manual or not jobs.get("案號未定")):
        out.update(jobs)
    ids = [x[0] for x in quoteset] + [j.get("event_id") for j in (jobs or {}).get("過去工單", [])]
    if epoch or manual or len(scope) > 1:
        out.update(experiences(c, scope, q, e.get("project", ""), guard))
    if not manual and (epoch or out):
        c.execute(
            "insert or replace into seen37 values(?,?,?,?)", (root, e["turn"], epoch, enc(ids))
        )
    return out


def operate(data, user, e, manual=False):
    if not e.get("session") or (data / "passive-paused").exists() and not manual:
        return {}
    path = shortcut(data, e)
    if e["kind"] == "compact":
        return {"status": "linked" if isinstance(path, tuple) else "unlinked"}
    if not user or not re.fullmatch("[a-z0-9_-]{1,20}-[0-9a-f]{24}", user):
        return {}
    root, epoch = path
    file = data / "passive" / (user + ".sqlite3")
    if not file.is_file():
        if manual:
            return {}
        from sumeru import Memory

        with Memory(file):
            pass
    with closing(db(file)) as c, c:
        init(c)
        k = e["kind"]
        if manual:
            from .capture import parse

            metadata, offset = parse(e.get("text", "").lstrip())
            space = e.get("project") or (e.get("prior") or {}).get("project")
            if offset:
                explicit = metadata.get("project")
                if space and space not in ("一般", explicit):
                    return {}
                space = explicit
            elif not space and not e.get("number"):
                space = "一般"
            if space:
                e = dict(e, project=space)
        if manual and e.get("number"):
            if space:
                addr = c.execute(
                    "SELECT project FROM agent37 WHERE id=?", (int(e["number"]),)
                ).fetchone()
                if not addr or (addr[0] or "一般") != space:
                    return {}
            return read_one(c, window(c, root), int(e["number"]), max(0, int(e.get("offset", 0))))
        if k == "user":
            ctx = before(
                c, root, epoch, e, manual, (data / "context-paused").exists() and not manual
            )
            if not manual:
                if e.get("omit"):
                    return {}
                push(c, root, e, "user", dict(text=e["text"]))
            return ctx
        if k == "tool37":
            from .jobs import _IDS, _META, _first, normalize

            raw = e.get("raw")
            rows = e.get("rows") or normalize(e["tool"], e["args"], raw, e.get("status", ""))
            gap = e.get("gap")
            for receipt in rows:
                if receipt.get("error") == "incomplete_receipt":
                    receipt["gap"] = "incomplete"
            if gap in ("reduced", "invalid", "incomplete", "truncated"):
                for receipt in rows:
                    if "gap" not in receipt or gap != "reduced":
                        receipt["gap"] = gap
                    if gap != "reduced" and receipt.get("state") not in ("failed", "timeout"):
                        receipt.pop("retirement", None)
                        receipt.pop("expires_at", None)
                        receipt.update(
                            state="unknown",
                            label="回條不完整，結果待查",
                            acceptance="unknown",
                            error="incomplete_receipt",
                        )
                        for key in ("artifact", "title", "detail", "facts504"):
                            receipt.pop(key, None)
            # Preserve the requested identity when a returned subject is unusable.
            # No title, output or status from the other subject can hitch a ride.
            kind = _META.get(e["tool"], "job")
            requested = _first(e["args"], _IDS.get(kind, ()))
            if requested and (
                gap in ("invalid", "incomplete", "truncated")
                or any(row.get("error") == "ref_mismatch" for row in rows)
            ):
                if not any(row.get("ref") == requested for row in rows):
                    rows.append(
                        dict(
                            kind=kind,
                            tool=e["tool"],
                            ref=requested,
                            state="unknown",
                            label="回條缺口，結果待查",
                            action="observe",
                            error="incomplete_receipt",
                            acceptance="unknown",
                            gap=gap if gap and gap != "reduced" else "ref_mismatch",
                        )
                    )
            for child in rows:
                sid = child.get("child_session")
                if not sid:
                    continue
                if child.get("child_ref"):
                    c.execute(
                        "insert or ignore into children37 values(?,?,?)",
                        (root, sid, child["child_ref"]),
                    )
                mapped = c.execute(
                    "select ref from children37 where root=? and sid=?", (root, sid)
                ).fetchone()
                if mapped:
                    child["ref"] = mapped[0]
            if rows or e["tool"] == "task_handoff":
                packet = dict(rows=rows, sha=e["sha"], tool=e["tool"], call=e["call"])
                if not e.get("rows") and (index := extract(raw, rows, gap)):
                    packet["index504"] = index
                i = push(
                    c,
                    root,
                    e,
                    "jobs",
                    packet,
                    e["call"],
                )
                if not i and e["call"]:
                    # Preserve a divergent retry, without rewriting the first observation,
                    # executing an action twice, or using the result as a new handoff.
                    ident = digest(enc([root, e["turn"], "jobs", e["call"]]))
                    prior = c.execute(
                        "select body,project from agent37 where ev=?", (ident,)
                    ).fetchone()
                    if not prior or (prior["project"] or "") != (e.get("project") or ""):
                        return {"rows": []}
                    old = json.loads(prior[0]) if prior else {}
                    if (old.get("tool"), old.get("rows")) != (e["tool"], rows) or (
                        old.get("sha") and e["sha"] and old["sha"] != e["sha"]
                    ):
                        retry = push(
                            c, root, e, "jobs", packet, ["retry", e["call"], digest(enc(packet))]
                        )
                        if retry:
                            index_retirement(c, retry, rows)

                        # A call cannot silently change its set of subjects.
                        def subjects(items):
                            return {
                                tuple(
                                    r.get(k)
                                    for k in (
                                        "kind",
                                        "ref",
                                        "tool",
                                        "source_instance",
                                        "generation_id",
                                        "version",
                                    )
                                )
                                for r in items
                            }

                        if subjects(old.get("rows", [])) != subjects(rows):
                            for r in old.get("rows", []) + rows:
                                r.update(
                                    state="unknown",
                                    label="尚待核對",
                                    error="receipt_conflict",
                                    acceptance="unknown",
                                )
                                for field in ("detail", "artifact", "title", "facts504"):
                                    r.pop(field, None)
                            conflict = dict(packet, rows=old.get("rows", []) + rows)
                            conflict.pop("index504", None)
                            push(
                                c,
                                root,
                                e,
                                "jobs",
                                conflict,
                                ["conflict", e["call"], digest(enc(conflict))],
                            )
                        else:
                            for item in rows:
                                if item not in old.get("rows", []) or old.get("sha") != e["sha"]:
                                    item.update(
                                        state="unknown",
                                        label="尚待核對",
                                        error="receipt_conflict",
                                        acceptance="unknown",
                                    )
                                    for field in ("detail", "artifact", "title", "facts504"):
                                        item.pop(field, None)
                if i and e["tool"] == "task_handoff":
                    handoff(c, root, e, raw, i)
                if i:
                    index_retirement(c, i, rows)
            return {"rows": rows}
        if k in ("scope", "assistant", "skill", "checkpoint", "stop"):
            push(c, root, e, k, e["body"], e.get("tag", ""))
    return {}


def overview(store, project=""):
    c = store.db
    if not c.execute("select 1 from sqlite_master where name='agent37'").fetchone():
        return "本庫沒有 3.7 工作紀錄。請選取對應個人庫。"
    lines = ["Hermes 工作與壓縮接續　｜　歷史回條只代表當時觀察，現況請另查。"]
    n, m = c.execute("select count(*),sum(sources<>'[]') from seen37 where epoch>0").fetchone()
    lines.append(f"壓縮後的回合 {n} 次，其中附上原話或工單 {m or 0} 次。此數字不代表回答正確。")
    from collections import Counter

    count = Counter()
    for record in c.execute(
        "select * from agent37 where (?='' or project=?) and kind in ('jobs','skill','checkpoint','user','stop') order by id desc limit 400",
        (project, project),
    ):
        if not active_row(c, record):
            continue
        i, at, k, b, model = [record[x] for x in ("id", "at", "kind", "body", "model")]
        obj = json.loads(b)
        if k == "jobs":
            desc = "、".join(
                str(x.get("ref", ""))[:40] + " " + x.get("label", "") for x in obj["rows"][:4]
            )
            for x in obj["rows"]:
                count[(x.get("tool"), x.get("version", ""), x.get("label", ""))] += 1
        elif k == "user":
            desc = "本人：" + obj["text"][:130]
        else:
            desc = enc(obj)[:190]
        if len(lines) < 65:
            lines.append(time.strftime("%m/%d %H:%M", time.localtime(at)) + f"　#{i}　{desc}")
    lines[2:2] = ["工具觀察（最近 400 項內，重查非獨立樣本）"] + [
        "  " + " ".join(str(t) for t in key if t) + " × " + str(v)
        for key, v in count.most_common(18)
    ]
    return "\n".join(lines)


def read_one(c, scope, num, offset):
    row = c.execute("select * from agent37 where id=?", (num,)).fetchone()
    if (
        not row
        or not any(row["root"] == r and row["id"] <= n for r, n in scope)
        or not active_row(c, row)
    ):
        return {"狀態": "本次對話無可核對原件"}
    if row["kind"] == "jobs" and not visible_source(c, row):
        return {"狀態": "回條原件與收件時不符，無法核對"}
    obj = json.loads(row["body"])
    if row["kind"] == "jobs":
        obj.pop("index504", None)
    text = obj.get("text") or enc(obj)
    return {
        **(
            {"效力警示": "同輪有已失效或待核對的來源，僅供歷史查閱。", "原因": why}
            if (why := turn_reason(c, row, Guard(c, scope)))
            else {}
        ),
        "接續編號": num,
        "來源": row["kind"],
        "工作歷史，不代表當前授權": text[offset : offset + 3000],
        "偏移": offset,
        "原件字數": len(text),
        "收錄時已截短": bool(obj.get("truncated")),
    }


def experiences(c, scope, q, project, guard=None):
    if not re.search(
        "工具|技能|怎麼做的|用什麼做|上次怎麼|失敗|哪一步|怎麼處理|上次用|卡在哪|驗收|重跑|卡住|報錯|之前怎麼|怎麼修|怎麼解|上次為何",
        q,
    ):
        return {}
    guard = guard or Guard(c, scope)
    records = history(c, scope, "skill", 12) + history(c, scope, "checkpoint", 10)
    records = [x for x in records if not guard.text(x["body"], x["project"] or "一般")]
    events = entries(c, scope)
    areas = {x["project"] or "一般" for x in records} | {x["workspace"] for x in events}
    if project and project != "一般":
        records = [x for x in records if x["project"] == project]
        events = [x for x in events if x["workspace"] == project]
    elif len(areas) > 1:
        return {}
    results = []
    for row in sorted(records, key=lambda x: x["id"], reverse=True):
        item = json.loads(row["body"])
        if row["kind"] == "skill" and not re.search(
            "技能|上次用|工具|怎麼做|工作流程|怎麼處理|怎麼解", q
        ):
            continue
        if row["kind"] == "checkpoint" and not re.search("驗收|交件|失敗|通過|重跑", q):
            continue
        val = {
            k: v
            for k, v in item.items()
            if v and k in ("action", "name", "version", "state", "reason", "sid", "after_patch")
        }
        if val and val not in results:
            results.append(val)
        if len(results) >= 3:
            break
    if re.search("失敗|卡住|卡在哪|報錯|哪一步|怎麼修|怎麼解", q):
        last = next(
            (
                j
                for j in reversed(events)
                if j.get("error") or j.get("state") in ("failed", "timeout", "blocked")
            ),
            None,
        )
        if last:
            retired = bool(guard.reason(last) or other_retirement(guard, last))
            results.append(
                {
                    k: last[k]
                    for k in ("event_id", "ref", "state", "error", "tool", "version")
                    if last.get(k) and not (retired and k == "ref")
                }
            )
            if retired:
                results[-1]["範圍"] = "已退出工作記憶。僅為過去故障觀察，不能推定修復或續作。"
    return {"這條工作歷史內的近期觀察，因果及新版適用性未驗": results} if results else {}
