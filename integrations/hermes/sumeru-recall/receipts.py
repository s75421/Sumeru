"""Match returned evidence to the active turn and attach traceable citations."""

import collections
import json
import re
import threading
import time

from .artifacts import verify_turn
from .client import LOG, dump, run, sha
from .hooks import turn

DESCRIPTION = "取得專案規格、交付格式、欄位要求、既有約定、過去驗收、成敗經驗及原件。依某案慣例工作而本題未完整列出要求時，先用案名查詢再製作。題內兩值比較、翻譯、改寫、擬題直接完成。現場另用即時工具。沒有資料就保留未知。"


def string(doc):
    return dict(type="string", description=doc)


SCHEMA = dict(
    name="sumeru_recall",
    description=DESCRIPTION,
    parameters=dict(
        type="object",
        required=["needed_fact"],
        properties={
            "needed_fact": string(
                "本次答案缺少且必須從歷史原件取得的具體事實，例如交接單缺少原定負責人。"
            ),
            "concept": dict(
                type="object",
                description="查 CSV、排整數或比兩版排名。填 op、table（有標題的原表）、source（表名）、key（代號欄）、field（值欄）。查一格用 lookup 加 id。核對用 check 加 id、expected。兩表比較用 compare 加 id、other、other_source。排序用 sort，驗排序用 check_sort 加 expected 代號陣列。比兩版排名用 rank_delta，加 other（新版）、other_source、limit（名次數）。只有提供的資料能用，缺資料先查。",
            ),
            "resume_id": dict(type="integer", description="壓縮接續的摘錄編號。只可查本工作歷史。"),
            "resume_offset": dict(type="integer", description="接續原文起始字元，從零算。"),
            "continuity": dict(
                type="boolean",
                description="查本對話壓縮前原話、工單、續作，填 true 並在 needed_fact 寫線索。",
            ),
            "field": string("查狀態填單一欄位，例如引擎、負責人、預算、版本、偏好，無需猜值。"),
            "query": string("找文件、原話、主題時填原文關鍵片語。查狀態優先用 field。"),
            "project": string("題中的專案名稱，去除案卷等通稱。未指定省略。文件可選「舊文件庫」。"),
            "subject": string("紀錄的對象名，僅在已知時填。"),
            "valid": string(
                "查某天填 YYYY-MM-DD。有時分必須填完整 ISO 時間含時區，多個時點分次查。"
            ),
            "known": string("限制當時已收錄資訊的截止時間，追溯當時知道什麼才填。"),
            "sid": dict(type="integer", description="回看指定原件編號。"),
            "fact": dict(type="integer", description="同一原件內的事件編號。"),
            "piece": dict(type="integer", description="同一原件內的片段編號。"),
        },
        additionalProperties=False,
    ),
)


def tool(args, **kwargs):
    from .hooks import collision

    if collision(**kwargs):
        return dump(dict(status="回合識別衝突，無法確認來源", evidence=[]))
    try:
        args = dict(args)
        if "concept" in args:
            return dump(run(dict(concept=args["concept"])))
        need = args.pop("needed_fact", None)
        if need and not any(args.get(k) for k in ("field", "query", "sid", "fact", "piece")):
            args["query"] = need
        ctx = turn(**kwargs)
        number = args.pop("resume_id", None)
        offset = args.pop("resume_offset", 0)
        if args.pop("continuity", False) or number:
            if not ctx:
                return dump(dict(status="無對應回合", evidence=[]))
            data = run(
                dict(
                    owner=ctx["owner"],
                    manual=True,
                    skip_observations=bool(ctx.get("omit") or ctx.get("no_cross")),
                    timeline=dict(
                        kind="user",
                        session=kwargs.get("session_id", ""),
                        turn=ctx["tid"],
                        text=need or ctx["q"],
                        project=args.get("project") or (ctx.get("scope") or {}).get("project", ""),
                        number=number,
                        offset=offset,
                    ),
                )
            )
            return dump(
                dict(status="壓縮前工作紀錄" if data else "無可查證紀錄", evidence=[], history=data)
            )
        if (
            ctx.get("absent")
            and not args.get("project")
            and not args.get("sid")
            and ctx["absent"] in (args.get("query") or "")
        ):
            args["project"] = ctx["absent"]
        if (
            ctx.get("scope", {}).get("project")
            and not args.get("project")
            and not args.get("sid")
            and ctx["scope"]["project"] != "一般"
        ):
            args.update(
                {
                    k: v
                    for k, v in ctx["scope"].items()
                    if v and (k == "project" or v != "預設" and not args.get(k))
                }
            )
        key = json.dumps(args, sort_keys=True, ensure_ascii=False)
        if ctx.get("absent") and not any(
            args.get(k) for k in ("sid", "piece", "fact", "known", "subject", "bank")
        ):
            absent = ctx["absent"]
            if args.get("project") == absent:
                return dump(ctx["empty_packet"])
            if (
                args.get("project") == "舊文件庫"
                and "舊文件庫" not in ctx["q"]
                and absent not in (args.get("query") or "")
            ):
                # Keep an implicit archive lookup anchored to the original named project.
                args["query"] = absent + " " + str(args.get("query") or args.get("field") or "")
                args.pop("field", None)
                args["anchor_project"] = absent
        if key in ctx.get("cache", {}):
            return dump(
                dict(
                    ctx["cache"][key],
                    repeated=True,
                    lookup=False,
                    meaning="本回合已核對，沒有新增證據。",
                )
            )
        packet = run(dict(owner=ctx.get("owner"), question=ctx.get("q", ""), args=args))
        if not isinstance(packet.get("evidence"), list) or "status" not in packet:
            raise ValueError("receipt")
        if ctx and packet.get("final_for_scope"):
            ctx["cache"][key] = packet
            if (
                packet.get("status") == "此範圍無已收錄資料"
                and packet.get("project")
                and packet["project"] in ctx["q"]
                and not args.get("subject")
                and not args.get("known")
                and not args.get("bank")
                and not packet.get("subject")
            ):
                ctx["absent"] = packet["project"]
                ctx["empty_packet"] = packet.copy()
        return dump(packet)
    except Exception as exc:
        return dump(
            dict(status="記憶工具未完成，不能判斷有無紀錄", error=type(exc).__name__, evidence=[])
        )


def refs(packet):
    # Locators only, never interpolate arbitrary quotes, names or paths into the reply.
    rows = []
    for e in packet["evidence"]:
        sid = e["sid"]
        if type(sid) is not int or sid <= 0:
            continue
        loc = packet.get("bank", "") + "原件 #" + str(sid)
        if type(e.get("event")) is int:
            loc += " 事件 " + str(e["event"])
        if type(e.get("piece")) is int:
            loc += " 片段 " + str(e["piece"])
        state = e.get("state")
        if state in (
            "有效",
            "衝突",
            "歷史",
            "旁證",
            "被取代或撤回",
            "未生效",
            "已過期",
            "操作",
            "期限待確認",
            "舊文件",
        ):
            day = str(e.get("as_of") or packet.get("valid_at", ""))[:19].replace("T", " ")
            loc += (
                "（"
                + (day + " " if re.fullmatch(r"\d{4}-\d{2}-\d{2}(?: \d\d:\d\d:\d\d)?", day) else "")
                + state
                + "）"
            )
        if e.get("op") in ("建議", "假設", "待確認", "撤回", "暫時"):
            loc += "〔" + e["op"] + "〕"
        if e.get("outcome") in (
            "成功",
            "失敗",
            "執行完成",
            "執行錯誤",
            "歸屬不符，待確認",
            "時間待確認",
        ):
            loc += "〔" + e["outcome"] + "〕"
        if packet["status"] == "原文候選":
            loc += "（候選）"
        rows.append(loc)
    if packet.get("status") == "題面逐字比對完成" and type(packet.get("equal")) is bool:
        rows.append("本題兩段字面值" + ("一致" if packet["equal"] else "不同") + "，未查庫")
    if packet.get("error"):
        rows.append("查詢未完成，無法確認")
    if not rows and packet.get("status") in (
        "未知",
        "此範圍無已收錄資料",
        "此範圍未找到原件",
        "未找到匹配片段",
    ):
        rows.append("本次範圍沒有匹配證據")
    if packet.get("omitted_values"):
        rows.append("尚有其他歧異值")
    return rows


ANSWER_LIMIT = 32000


def answer_body(record, delivered):
    """Use only this turn's own transformation. Never infer boundaries from headings."""
    source = record.get("_answer")
    if not isinstance(delivered, str) or not delivered.strip():
        if source:
            return dict(text=source[0], truncated=source[1] > ANSWER_LIMIT)
        delivered = record.get("narrative", "")
    if not isinstance(delivered, str) or not delivered.strip():
        return
    wrapper = record.get("_wrapper")
    if source and wrapper:
        start, stop = wrapper["span"]
        if (
            0 <= start < stop <= len(delivered)
            and stop - start == source[1]
            and delivered.startswith(source[0], start, stop)
            and sha(delivered) == wrapper["sha256"]
        ):
            return dict(text=source[0], truncated=source[1] > ANSWER_LIMIT, wrapper=wrapper)
    return dict(text=delivered[:ANSWER_LIMIT], truncated=len(delivered) > ANSWER_LIMIT)


class Receipts:
    def __init__(self):
        self.entries = collections.OrderedDict()
        self.lock = threading.Lock()

    def prune(self):
        while self.entries and (
            len(self.entries) > 512
            or next(iter(self.entries.values()))[0] < time.monotonic() - 3600
        ):
            self.entries.popitem(last=False)

    def observe(self, tool_name="", session_id="", turn_id="", result=None, **kw):
        if tool_name != "sumeru_recall" or not session_id or not turn_id:
            return
        try:
            packet = json.loads(result) if isinstance(result, str) else result
            rows = refs(packet)
        except Exception:
            return
        if not rows:
            return
        key = session_id, turn_id
        with self.lock:
            self.prune()
            self.entries.setdefault(key, (time.monotonic(), {}))[1].update(dict.fromkeys(rows))

    def finish(self, response_text="", session_id="", turn_id="", **kw):
        if not session_id or not turn_id:
            return
        with self.lock:
            self.prune()
            _, rows = self.entries.pop((session_id, turn_id), (None, {}))
            for k in [k for k, v in self.entries.items() if v[1] is rows]:
                self.entries.pop(k, None)
        if not isinstance(response_text, str) or not response_text.strip():
            return
        rec = turn(session_id=session_id, turn_id=turn_id)
        start, stop = 0, len(response_text)
        if rec and not rec.get("omit"):
            previous = rec.pop("_wrapper", None)
            # The host may pass our rendered value back through the same hook.
            if previous and "_answer" in rec and sha(response_text) == previous["sha256"]:
                start, stop = previous["span"]
                rec["_wrapper"] = previous
            else:
                rec["_answer"] = (response_text[:ANSWER_LIMIT], stop)

        def wrapped(prefix="", suffix=""):
            result = prefix + response_text + suffix
            if rec and not rec.get("omit"):
                rec["_wrapper"] = dict(
                    sha256=sha(result), span=[len(prefix) + start, len(prefix) + stop]
                )
            return result

        if rec:
            if rec.get("model") != kw.get("model"):
                rec["model"] = ""
            rec["narrative"] = response_text[:16000]
        reading = (rec.get("decision") or {}).get("reading") if rec else None
        if reading and not rec.get("omit"):
            try:
                checked = run(
                    dict(
                        owner=rec["owner"],
                        observe_use=dict(
                            session=session_id,
                            turn=turn_id,
                            reading=reading,
                            answer=response_text[:2000],
                        ),
                    )
                )
                if (
                    checked.get("note")
                    and not re.search(r"(?:原件|sid)\s*[#：:]?\s*\d+", response_text, re.I)
                    and not rows
                    and not rec.get("delivery")
                    and not rec.get("watch")
                ):
                    return wrapped(suffix="\n\n" + checked["note"])
            except Exception as exc:
                LOG.warning("Sumeru response check unavailable %s", type(exc).__name__)
        objective = verify_turn(rec, session_id, turn_id)
        footer = "須彌芥查閱紀錄　" + ("、".join(rows) if rows else "本輪沒有查閱憑據")
        claimed = set(re.findall(r"(?:原件(?:編號)?|sid)\s*[#：:]?\s*(\d+)", response_text, re.I))
        missing = claimed - set(re.findall(r"原件 #(\d+)", footer))
        for bank, n in re.findall(r"(個人|主庫)(?:庫)?原件\s*#?\s*(\d+)", response_text):
            if not re.search(re.escape(bank + "原件 #" + n) + r"(?!\d)", footer):
                missing.add(bank + " #" + n)
        if missing:
            footer += "。本回合未核對的原件編號 " + ", ".join(sorted(missing))
        if (
            rec
            and (rec.get("decision", {}).get("contract") or rec.get("work_status"))
            and objective
        ):
            if rows or missing:
                objective += "\n" + footer
            return wrapped(prefix=objective + "\n\n模型原答（以實檔驗收為準）\n")
        base = response_text
        if not rows and objective:
            if re.search(r"(?:原件(?:編號)?|sid)\s*[#：:]?\s*\d+", base, re.I):
                objective += "\n須彌芥查閱紀錄　本輪沒有對應的查閱憑據，正文引用未核對。"
            return wrapped(suffix="\n\n" + objective)
        if not rows:
            if re.search(
                r"(?:原件(?:編號)?\s*#\d+|須彌芥\s*3\.[123].{0,18}原件\s*#\d+)", response_text
            ):
                return wrapped(suffix="\n\n須彌芥查閱紀錄　本回合沒有對應查詢回條，編號尚未核對。")
            return
        if objective:
            return wrapped(suffix="\n\n" + footer + "\n" + objective)
        if footer not in response_text:
            return wrapped(suffix="\n\n" + footer)
