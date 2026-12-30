"""原生工具回條和工作索引。只解讀資料，不執行動作，也不開啟回條中的路徑。

呼叫端先限定使用者、工作區及可見的父對話系譜。ts 為收件時間，observed_at
為可核實的事件發生時間。每次清單共用 call_id，ordinal 從 1 開始。
"""

from __future__ import annotations

import json
import re
import unicodedata
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable

LABELS = dict(
    queued="已排隊",
    running="執行中",
    partial="部分完成",
    paused="已暫停或待續作",
    blocked="等待處理",
    stop_requested="已要求停止",
    stopped="已停止",
    completed="工具回報作業結束",
    failed="作業失敗",
    timeout="逾時，結果待查",
    reviewing="複驗中",
    unknown="尚待核對",
    reported="已收到回條",
)
_STATES = {
    "queued": "pending dispatched scheduled enqueued 排隊中 已排隊 等待中",
    "running": "processing starting active in_progress working yielded_to_background 執行中 進行中 正在匯出",
    "paused": "waiting_to_resume suspended 待續作 已暫停 暫停 聯合測試已暫停，未啟動，等待同批程式接續",
    "partial": "incomplete partially_completed 部分 部分完成 試拍待修，未交付 照片尚未匯出，請續作",
    "blocked": "stalled awaiting_input waiting_for_resources 等待核對 請指定原圖資料夾",
    "stopped": "cancelled canceled killed dismissed 已停止 已取消",
    "stop_requested": "stopping cancelling stop_recorded 已要求停止",
    "failed": "error failure rejected 失敗 錯誤",
    "completed": "complete finished done 已完成 完成 候選書冊通過",
    "reviewing": "auditing rechecking 複驗中 同批正在複驗",
    "timeout": "timed_out 逾時",
}
_MAP = {s: state for state, names in _STATES.items() for s in (state, *names.split())}
_META = {
    "comic_sequence": "comic",
    "terminal": "process",
    "process_manage": "process",
    "delegate_task": "child",
    "async_delegation": "child",
    "task_handoff": "handoff",
    "read_file": "file",
    "write_file": "file",
    "patch": "file",
}
_IDS = {
    "comic": ("ticket",),
    "process": ("session_id", "yielded_session_id"),
    "handoff": ("id",),
    "child": ("subagent_id", "child_subagent_id", "child_id"),
    "job": ("job_id", "ticket", "task_id", "run_id", "batch_id"),
}


def _text(x: Any) -> str:
    return x.strip().encode("utf8", "replace").decode("utf8") if isinstance(x, str) else ""


def _id(x: Any) -> str:
    s = str(x) if type(x) is int else _text(x)
    return s if re.fullmatch(r"[\w.:-]{1,180}", s) else ""


def _dict(x: Any) -> dict:
    return x if isinstance(x, dict) else {}


def _items(x: Any) -> list:
    return x if isinstance(x, list) else []


def _first(data: dict, keys: tuple) -> str:
    return next((s for key in keys if (s := _id(data.get(key)))), "")


def _path(x: Any) -> str:
    s = _text(_dict(x).get("path") if isinstance(x, dict) else x)
    return s if s.isprintable() and len(s) <= 1024 else ""


def _number(x: Any) -> bool:
    return type(x) in (int, float) and -1e15 < x < 1e15


def _failure(d: dict, status: str, raw: str) -> str:
    msg = _text(d.get("error")).lower()
    if raw in ("not_found", "查無案號", "缺少有效案號") or re.search(
        "找不到正式工單|查無案號|no process with id", msg
    ):
        return "not_found"
    if "stale receipt" in msg:
        return "stale_receipt"
    if "模型設定已變更" in msg:
        return "version_changed"
    if "timed out" in msg or "timeout" in msg or status in ("timeout", "timed_out"):
        return "timeout"
    if (
        d.get("error")
        or d.get("success") is False
        or d.get("ok") is False
        or status in ("error", "failed", "failure")
    ):
        return "tool_error"
    return ""


def _process(d: dict, raw: str, state: str, ref: str, tool: str) -> tuple[str, str]:
    reason, code = d.get("completion_reason"), d.get("exit_code")
    if reason == "lost":
        return "unknown", "lost"
    if reason == "killed" or raw == "killed":
        return "stopped", ""
    if d.get("process_running") is True or raw == "yielded_to_background":
        return "running", "wait_timeout" if raw == "timeout" else ""
    if tool == "terminal" and ref and not raw and (d.get("pid") or code == 0):
        return "running", ""
    if raw in ("exited", "already_exited", "completed") or (tool == "terminal" and not ref):
        if not _number(code):
            return "unknown", "exit_unknown"
        if code == 124:
            return "timeout", "timeout"
        return ("completed", "") if code == 0 else ("failed", "exit_nonzero")
    return state, ""


def _structured_state(d, kind, state, error):
    """Use explicit booleans, never infer success from a counter or a human label."""
    live = d.get("active") is True or d.get("running") is True
    stopped = d.get("cancelled") is True or d.get("canceled") is True
    waiting = d.get("awaiting_input") is True or d.get("awaiting_approval") is True
    if kind == "comic":
        waiting |= any(
            d.get(k) is True for k in ("awaiting_text", "awaiting_parts", "awaiting_shoot")
        )
    if error and error != "tool_error":
        return state, error
    if (
        (live and state in ("completed", "failed", "stopped", "paused", "blocked"))
        or (stopped and (live or waiting or state not in ("unknown", "stopped")))
        or (waiting and (live or state in ("completed", "stopped", "failed", "running")))
    ):
        return "unknown", "state_conflict"
    if stopped and not error:
        return "stopped", ""
    if waiting and not error and state in ("unknown", "blocked"):
        return "blocked", ""
    if (
        kind == "comic"
        and d.get("active") is False
        and state == "unknown"
        and d.get("script_ready") is True
        and d.get("awaiting_shoot") is False
    ):
        if error == "tool_error" and d.get("error"):
            return "blocked", error
        if not error and d.get("role_decision") and d.get("role_blocked") is False:
            return "paused", ""
    return state, error


def _row(
    tool: str, kind: str, act: str, args: dict, d: dict, status: str, pos: int, outer: dict
) -> dict:
    keys = _IDS.get(kind, ())
    actual = _first(d, keys)
    requested = (
        ""
        if pos or act in ("start", "spawn", "list", "save") or tool == "terminal"
        else _first(args, keys)
    )
    ref = actual or requested
    raw = (_text(d.get("state")) or _text(d.get("status")) or _text(d.get("job_status"))).lower()
    error = _failure(d, status, raw)
    state = _MAP.get(raw, "unknown")
    acceptance = "unknown"
    submitted = d.get("submitted") if type(d.get("submitted")) is bool else None
    version = _first(d, ("tool_version", "version", "engine")) or _first(
        outer, ("tool_version", "version", "engine")
    )
    title = _text(d.get("title")) or (
        _text(args.get("book")) if kind == "comic" and not pos else ""
    )
    extra, notes = {}, []
    if kind == "comic":
        if not re.fullmatch("[0-9a-f]{32}", ref):
            if ref or d.get("ticket"):
                error = "invalid_ticket"
            ref = ""
        if raw == "試拍待修，未交付":
            acceptance = "rejected"
        elif raw == "候選書冊通過":
            acceptance = "reported"
        if d.get("active") is True and state == "unknown":
            state = "running"
        if (
            d.get("audit_active") is True
            or d.get("audit") == "同批正在複驗"
            or (act == "audit" and submitted)
        ):
            state, acceptance = "reviewing", "reviewing"
        if raw in ("已要求停止", "已停止"):
            state = _MAP[raw]
        if _id(d.get("job")):
            extra["job"] = _id(d["job"])
        if _id(d.get("phase")):
            extra["phase"] = _id(d["phase"])
        for key, label in (
            ("pages", "頁數"),
            ("shots", "鏡頭"),
            ("exported", "已匯出"),
            ("score", "分數"),
        ):
            if _number(d.get(key)):
                notes.append(label + str(d[key]))
        if isinstance(d.get("open"), list):
            notes.append("待處理" + str(len(d["open"])))
        if _path(d.get("progress")):
            extra["progress"] = _path(d["progress"])
    elif kind == "process":
        state, err = _process(d, raw, state, ref, tool)
        error = err or error
        if _number(d.get("exit_code")):
            extra["exit_code"] = d["exit_code"]
        if not ref and tool == "terminal":
            kind = "call"
    elif kind == "child":
        parent = (
            _id(d.get("delegation_id"))
            or _id(outer.get("delegation_id"))
            or _id(d.get("parent_id"))
        )
        if parent:
            extra["parent_ref"] = parent
        if not ref and d is outer and parent:
            ref, extra["delegation_only"] = parent, True
        if type(d.get("task_index")) is int:
            extra["task_index"] = d["task_index"]
        checks = _dict(d.get("checks"))
        changed = _items(checks.get("files_changed"))
        runs = [r for r in _items(checks.get("runs")) if _dict(r).get("current") is True]
        if changed:
            notes.append("異動檔案" + str(len(changed)))
            extra["files_changed"] = [p for v in changed[:5] if (p := _path(v))]
            if _path(checks.get("root")):
                extra["files_root"] = _path(checks["root"])
        if runs:
            notes.append("本輪檢查" + str(len(runs)))
        if state == "completed":
            state = "reported"
        if d.get("exit_reason") in ("timeout", "timed_out"):
            state, error = "timeout", "timeout"
        elif state not in ("failed", "timeout", "stopped") and any(
            r.get("passed") is False for r in runs
        ):
            state, error = "partial", "check_failed"
        elif state not in ("failed", "timeout", "stopped") and (
            d.get("truncated") is True or d.get("exit_reason") == "max_iterations"
        ):
            state, error = "partial", "truncated"
    elif kind == "handoff":
        mode = _id(d.get("mode"))
        if mode in ("restart", "continue", "resume"):
            extra["mode"] = mode
        if raw in ("ready", "taken", "cancelled"):
            state = "reported"
            notes.append({"ready": "待接手", "taken": "已接手", "cancelled": "已撤回"}[raw])
    elif kind == "file":
        ref = _path(d.get("path")) or _path(args.get("path"))
        if not error and (
            d.get("success") is True
            or status in ("ok", "success", "completed")
            or _number(d.get("bytes_written"))
        ):
            state = "reported"
    if kind in ("job", "comic"):
        state, error = _structured_state(d, kind, state, error)
        if error == "state_conflict":
            acceptance = "unknown"
        if state == "unknown" and not raw:
            if d.get("active") is True or d.get("running") is True:
                state = "running"
            elif submitted is True or d.get("queued") is True:
                state = "queued"
        if _number(d.get("completed")) and _number(d.get("scheduled")):
            notes.append(f"本階段{d['completed']}/{d['scheduled']}")
    missing = d.get("missing", d.get("missing_files"))
    if missing or d.get("partial") is True:
        if state not in (
            "failed",
            "timeout",
            "paused",
            "stopped",
            "stop_requested",
            "blocked",
            "reviewing",
        ):
            state = "partial"
        if missing:
            notes.append("缺件" + (str(len(missing)) if isinstance(missing, list) else ""))
            error = error or "missing"
        if acceptance == "reported":
            acceptance = "unknown"
    if (
        actual
        and requested
        and actual != requested
        and not (
            kind == "process"
            and actual.removeprefix("proc_").startswith(requested.removeprefix("proc_"))
        )
    ):
        ref, error = "", "ref_mismatch"
    if not ref and kind == "job":
        kind = "call"
    if error in (
        "not_found",
        "stale_receipt",
        "version_changed",
        "ref_mismatch",
        "invalid_ticket",
        "state_conflict",
    ):
        state, acceptance = "unknown", "unknown"
    elif state in ("failed", "timeout"):
        error = error or ("timeout" if state == "timeout" else "job_error")
    elif error in ("tool_error", "timeout") and state not in (
        "partial",
        "blocked",
        "paused",
        "stopped",
    ):
        state = (
            "timeout"
            if error == "timeout"
            else ("failed" if kind in ("call", "file") else "unknown")
        )
        acceptance = "unknown"
    if kind == "call" and state == "completed":
        state = "reported"
    if kind == "comic" and not ref and state != "blocked":
        state, acceptance = "unknown", "unknown"
    if kind == "file":
        artifact = ref
    else:
        artifact = next(
            (
                p
                for k in ("album", "gallery", "report", "artifact", "output_path", "file")
                if (p := _path(d.get(k)))
            ),
            "",
        )
    if artifact:
        extra["artifact"] = artifact
    stamp = d.get(
        "observed_at", d.get("completed_at", outer.get("observed_at", outer.get("completed_at")))
    )
    if _stamp(stamp) is not None:
        extra["observed_at"] = stamp
    label = LABELS[state]
    if kind == "child" and state == "reported":
        label = "子工作已回報，成果待核對"
    if kind == "process" and state == "completed":
        label = "程序正常結束"
    return dict(
        tool=tool,
        ref=ref,
        kind=kind,
        state=state,
        label=label,
        action=act,
        detail="，".join(notes),
        ordinal=pos,
        title=" ".join(title.split())[:120],
        version=version,
        error=error,
        acceptance=acceptance,
        submitted=submitted,
        **extra,
    )


def normalize(tool: str, args: dict, result: Any, status: str = "") -> list[dict]:
    """只採用工具的結構欄位。清單保留原位置，不以書名、PID 或子任務順序造案號。"""
    if isinstance(result, (str, bytes)):
        try:
            result = json.loads(result)
        except (ValueError, RecursionError):
            result = {}
    tool, status = _text(tool), _text(status).lower()
    args, data = _dict(args), _dict(result)
    kind = _META.get(tool, "job")
    act = (
        _id(args.get("action")) or _id(data.get("action")) or ("spawn" if kind == "child" else tool)
    )
    groups = {
        "comic": ("recent",),
        "process": ("processes",),
        "handoff": ("options", "choose"),
        "child": ("subagents", "results", "inline_results", "refused"),
        "job": ("jobs",),
    }
    rows = []
    if kind == "child" and isinstance(data.get("subagent_ids"), list):
        units = {
            idx: _id(unit.get("delegation_id"))
            for unit in _items(data.get("units"))
            for idx in _items(_dict(unit).get("task_indexes"))
            if type(idx) is int
        }
        for i, sid in enumerate(data["subagent_ids"], 1):
            row = {"subagent_id": sid, "status": data.get("status")}
            match = re.fullmatch(r"sa-(\d{1,9})-[a-f0-9]{8}", _text(sid))
            if match:
                idx = int(match.group(1))
                row.update(task_index=idx, delegation_id=units.get(idx))
            rows.append((i, row))
    for key in groups.get(kind, ()):
        for i, d in enumerate(_items(data.get(key)), 1):
            if isinstance(d, dict):
                rows.append((i, d))
    if not rows:
        if kind == "job" and not (
            _first(data, _IDS[kind]) or _first(args, _IDS[kind]) or _failure(data, status, "")
        ):
            return []
        if (
            act == "list"
            and not _failure(data, status, "")
            and any(isinstance(data.get(k), list) for k in groups.get(kind, ()))
        ):
            return []
        rows = [(0, data)]
    return [_row(tool, kind, act, args, row, status, i, data) for i, row in rows]


_TZ = timezone(timedelta(hours=8))


def _stamp(value: Any) -> float | None:
    try:
        if _number(value):
            return float(value) if -62135568000 < value < 253402214400 else None
        if isinstance(value, str):
            value = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if isinstance(value, datetime):
            return (value if value.tzinfo else value.replace(tzinfo=_TZ)).timestamp()
    except (OSError, OverflowError, ValueError):
        pass
    return None


def _when(r: dict) -> float | None:
    for field in ("observed_at", "ts", "timestamp", "created_at"):
        stamp = _stamp(r.get(field))
        if stamp is not None:
            return stamp
    return None


def _key(r: dict) -> tuple:
    kind = _text(r.get("kind"))
    family = _text(r.get("tool")) if kind == "job" else kind
    return tuple(str(r.get(f, "")) for f in ("owner", "workspace", "scope")) + (
        kind,
        family,
        r["ref"],
    )


def _history(records: Iterable[dict]) -> list[dict]:
    events, seen = [], {}
    for r in records:
        if not isinstance(r, dict) or not _text(r.get("ref")) or not _text(r.get("kind")):
            continue
        token = _id(r.get("source_call")) or _id(r.get("call_id")) or _id(r.get("event_id"))
        if token:
            key = (_key(r), token, _stamp(r.get("observed_at")))
            if key in seen:
                n = seen[key]
                old = events[n]
                moved = old.get("ordinal") != r.get("ordinal")
                if moved or any(
                    old.get(k) != r.get(k)
                    for k in (
                        "state",
                        "acceptance",
                        "error",
                        "artifact",
                        "version",
                        "submitted",
                        "detail",
                        "title",
                    )
                ):
                    # No arbitrary winner or artifact path when replay order changes.
                    merged = {k: v for k, v in old.items() if k in r and v == r[k]}
                    merged.update(
                        state="unknown",
                        label=LABELS["unknown"],
                        error="receipt_conflict",
                        acceptance="unknown",
                    )
                    if moved or old.get("order_conflict"):
                        merged["order_conflict"] = True
                    times = [v for v in (_when(old), _when(r)) if v is not None]
                    if times:
                        merged["ts"] = min(times)
                    events[n] = merged
                continue
            seen[key] = len(events)
        events.append(r)
    if all(_when(r) is not None for r in events):
        events.sort(key=_when)
    return events


def _reduce(events: list[dict]) -> dict:
    latest = {}
    for r in events:
        key = _key(r)
        prior = latest.get(key)
        if prior:
            a, b = _when(prior), _when(r)
            if a is not None and b is not None and a > b:
                continue
            if (
                r.get("action") in ("write", "submit", "close", "steer", "handoff")
                and r.get("state") == "unknown"
                and not r.get("error")
            ):
                continue
        row = dict(r)
        if _text(row.get("state")) not in LABELS:
            row.update(state="unknown", label=LABELS["unknown"], acceptance="unknown")
        if prior:
            if not row.get("title") and prior.get("title"):
                row["title"] = prior["title"]
            if row.get("version") and prior.get("version") and row["version"] != prior["version"]:
                row["version_changed"] = True
            if (
                row.get("kind") == "child"
                and prior.get("state") == "timeout"
                and row.get("state") in ("reported", "partial")
            ):
                row["late"] = True
            if row.get("state") in ("unknown", "timeout"):
                if prior.get("state") not in ("unknown", "timeout"):
                    row["last_known"] = {
                        k: prior[k]
                        for k in ("state", "label", "ts", "observed_at", "event_id", "version")
                        if k in prior
                    }
                elif prior.get("last_known"):
                    row["last_known"] = prior["last_known"]
            del latest[key]
        latest[key] = row
    return latest


def reduce_jobs(records: Iterable[dict]) -> list[dict]:
    """最後有效回條依時間由舊到新。查證失敗另附上次紀錄，絕不補造案號。"""
    return list(_reduce(_history(records)).values())


_ORD = re.compile(r"第\s*(\d{1,4}|[一二兩三四五六七八九十])\s*([本案個項筆份支組張件台]?)")
_INTENTS = (
    ("restart", r"重做|重跑|重來|重開|重啟|再跑|重新(?:做|開始|跑|執行)|從頭"),
    ("resume", r"接著做|接下去|繼續|接續|續作|續跑|恢復執行|接手"),
    ("stop", r"停一下|先停|暫停|停止|停掉|取消|中止|停下|^停$"),
)
# One shared intent for short progress questions, independent of the tool type.
# Never resolve a pronoun by selecting the most recent of several jobs.
PROGRESS = re.compile(
    r"進度|(?:做|跑|執行|申請|處理|排|進行|匯出)到哪|做完|跑完|做好了|好了沒|搞定|完成了|卡住|還要多久|還在跑|在跑嗎|有沒有在跑|"
    r"查.{0,3}狀態|怎樣了|出來了嗎|接回上次|(?:目前|現在|已經|進行|處理|做完|輸出|轉完|產出|跑了).{0,6}幾(?:個|筆|份|張|項|頁|批)(?=了|嗎|啊|呢|呀|啦|[\s，。？！?,!]|$)|"
    r"(?<![a-z])(?:job status|still running|how far along|job progress|is it done)\b",
    re.I,
)
_QUERY = re.compile(
    r"進度|做到哪|做完|做得怎|到哪|怎麼樣|怎樣了|如何了|跑完|跑到|好了|還在|有沒有|狀態|查詢|查一下|驗收|缺什麼|哪一|哪個|上次那|交接|案號|工單|背景程序|子工作|子代理|子智能體|卡住|出錯|失敗|完成了|做完了|結果呢|修好"
)
_NEG = re.compile(r"別|不要|不必|不用|先不|暫不|不准|無須|禁止|莫|勿")


def unrelated_request(q: str) -> bool:
    """The words of a quoted question or a column label are not job requests."""
    return bool(
        re.search(
            r"(?:翻譯|翻译|怎麼說|怎麼寫|語法|改寫|造句|拼字|意思是|translate\b)|"
            r"(?:進度|狀態|工單)(?:欄|條|列|顏色|字體|樣式|範本|模板|的格式)|"
            r"(?:不要|不必|不用|別|無須|毋須|先不|勿)(?:再)?(?:查|找|提|回顧)(?:詢|看)?(?:之前|之前的|過去|歷史)?(?:進度|工單|工作|任務|案號)|"
            r"(?:另外一|另一|別的|其他|新)(?:個|份|本|批|件|一個)?(?:工作|案|專案|任務|書|項目|訂單|工單|計畫)",
            q,
            re.I,
        )
    )


def _intent(q: str) -> tuple[str, str]:
    clauses = [s.strip() for s in re.split(r"[,。!？?、;\n]", q) if s.strip()]
    actions = []
    for s in clauses:
        if _NEG.search(s) or re.search(
            "是否|能不能|有沒有|可以嗎|要不要|已經|停了|會不會|何時|為什麼|如果|可否|嗎$|了沒|後來|之前|當時",
            s,
        ):
            continue
        for intent, pat in _INTENTS:
            if re.search(pat, s):
                actions.append((intent, s))
    if re.search(r"只(?:想|是|要)?(?:問|看|查|確認|了解|知道)|只要進度", q):
        return "check", q
    if len(actions) == 1:
        return actions[0]
    if actions:
        return "unknown", q
    if (
        PROGRESS.search(q)
        or _QUERY.search(q)
        or _ORD.search(q)
        or re.search(r"(?<![a-f0-9])[0-9a-f]{32}(?![a-f0-9])", q)
        or (
            any(re.search(pat, q) for _, pat in _INTENTS)
            and re.search(r"嗎|了沒|是否|能不能|要不要|會不會", q)
        )
    ):
        return "check", q
    return "unknown", q


def lookup(records: Iterable[dict], query: str, now: Any = None) -> dict:
    """回傳歷史候選，不執行意圖。不同清單同一位置指向不同案號時保留歧義。"""
    q = unicodedata.normalize("NFKC", _text(query)).casefold()
    intent, target = _intent(q)
    found = _ORD.findall(target)
    num = found[0][0].replace("兩", "二") if found else "0"
    ordinal = int(num) if num.isdecimal() else "〇一二三四五六七八九十".index(num)

    def answer(reason: str, matches: list | None = None, ambiguous: bool = False) -> dict:
        return dict(
            intent=intent,
            matches=matches or [],
            ambiguous=ambiguous,
            reason=reason,
            ordinal=ordinal,
        )

    if intent == "unknown":
        return answer("未辨認單一工作意圖")
    if len(found) > 1 or (found and not ordinal):
        return answer("請核對要查的清單序號", ambiguous=True)
    events = _history(records)
    latest = _reduce(events)
    family = next(
        (
            k
            for k, pat in (
                ("handoff", "交接"),
                ("child", "子工作|子任務|子智能體|子代理"),
                ("process", "背景程序|程序|終端|proc_"),
                ("comic", "漫畫|[這那兩一二三四五六七八九十0-9]本|書冊"),
                ("file", "檔案|文件"),
            )
            if re.search(pat, target)
        ),
        "",
    )
    explicit = set(
        re.findall(
            r"(?<![a-z0-9_-])(?:[a-f0-9]{32}|proc_[a-z0-9_-]+|sa-\d+-[a-z0-9]+|h-[a-f0-9]{10})(?![a-z0-9_-])",
            target,
        )
    )
    explicit.update(
        re.findall(
            r"(?:案號|工單號|ticket|job_id|session_id|subagent_id|task_id|run_id|batch_id)\s*[:=#]?\s*([a-z0-9_.-]+)",
            target,
        )
    )
    known = {_text(r.get("ref")).casefold() for r in events}
    # An unseen structured identifier must not collapse to the only known job.
    codes = set(
        re.findall(
            r"(?<![a-z0-9_-])([a-z][a-z0-9]*(?:[-_][a-z0-9]+)*[-_]\d[a-z0-9_-]*)(?![a-z0-9_-])",
            target,
        )
    )
    explicit.update(
        s for s in re.findall(r"[a-z0-9_.:-]+", target) if s in known and not s.isdigit()
    )
    if not explicit and not any(
        _text(r.get("title")) and _text(r.get("title")).casefold() in target for r in events
    ):
        explicit.update(codes)
    elif explicit:
        prefixes = {re.split("[-_]", s)[0] for s in explicit}
        explicit.update(s for s in codes if re.split("[-_]", s)[0] in prefixes)
    if explicit:
        events = [r for r in events if r["ref"].casefold() in explicit]
    elif family:
        events = [r for r in events if r["kind"] == family]
    else:
        events = [r for r in events if r["kind"] in ("job", "comic", "process", "child")]
    day = next((n for n, s in enumerate(("今天", "昨天", "前天")) if s in q), None)
    if day is not None:
        ts = _stamp(datetime.now(_TZ) if now is None else now)
        if ts is None:
            return answer("查詢日期不明")
        start = ((ts + 28800) // 86400 - day) * 86400 - 28800
        events = [
            r for r in events if (when := _when(r)) is not None and start <= when < start + 86400
        ]
    if ordinal:
        if any(r.get("order_conflict") for r in events):
            return answer("同一清單回條的順序互有矛盾，請核對案號", ambiguous=True)
        lists = [r for r in events if r.get("ordinal")]
        if (
            lists
            and re.search("剛才|剛剛|最新清單|上一份清單|最後一次清單", q)
            and lists[-1].get("call_id")
        ):
            lists = [r for r in lists if r.get("call_id") == lists[-1]["call_id"]]
        events = [r for r in lists if r.get("ordinal") == ordinal]
        if not events:
            return answer("缺少該次清單的原始序號")
    titles = {_text(r.get("title")).casefold() for r in events} - {""}
    named = {s for s in titles if s in target}
    if named and not explicit:
        keys = {_key(r) for r in events if _text(r.get("title")).casefold() in named}
        events = [r for r in events if _key(r) in keys]
    elif not explicit and re.search("《[^》]+》|「[^」]+」", target):
        return answer("找不到指定名稱")
    if events and not ordinal and not explicit and not named and re.search("剛才|剛剛", q):
        call = events[-1].get("call_id")
        if call:
            events = [r for r in events if r.get("call_id") == call]
    keys = {_key(r): r for r in events}
    if not keys:
        return answer("沒有可核對的工作代號")
    matches = [
        dict(latest[k], matched_ordinal=ordinal, list_event_id=r.get("event_id", ""))
        if ordinal
        else latest[k]
        for k, r in keys.items()
    ]
    if len(matches) > 1 or len(explicit) > 1:
        return answer("有多個可能的原案，請核對案號", matches, True)
    return answer(
        "依原始清單找到歷史紀錄，現況待查" if ordinal else "找到歷史紀錄，現況待查", matches
    )
