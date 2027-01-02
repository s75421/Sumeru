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

from .receipt504 import completion_state, facts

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
    "paused": "waiting_to_resume suspended 待續作 已暫停 暫停",
    "partial": "incomplete partially_completed 部分 部分完成",
    "blocked": "stalled awaiting_input waiting_for_resources 等待核對",
    "stopped": "cancelled canceled killed dismissed 已停止 已取消",
    "stop_requested": "stopping cancelling stop_recorded 已要求停止",
    "failed": "error failure rejected 失敗 錯誤",
    "completed": "complete finished done 已完成 完成",
    "reviewing": "auditing rechecking 複驗中 同批正在複驗",
    "timeout": "timed_out 逾時",
}
_END = {
    "retired": (
        "cancelled",
        "canceled",
        "revoked",
        "retired",
        "voided",
        "discarded",
        "deleted",
        "archived",
        "已作廢",
        "已取消",
        "已撤銷",
        "已永久刪除",
        "已封存",
    ),
    "closed": ("closed", "已結案"),
    "superseded": ("superseded", "已取代"),
    "expired": ("expired", "已過期"),
}
_TERMINAL = {s: reason for reason, names in _END.items() for s in names}
_TERMINAL_LABEL = {
    "retired": "已退出工作記憶",
    "closed": "已結案",
    "superseded": "已被取代",
    "expired": "已過期",
    "uncertain": "退役回條有矛盾，待核對",
}


def _lifetime(d, state, error):
    """A cancellation of the transport or the user's request is not a job receipt."""
    if "life" in d or "expires_at" in d:
        from .life503 import lifetime

        # Malformed lifecycle hints remain unverified. Do not allow a bad
        # expiry to masquerade as a valid, indefinitely active ticket.
        reason = lifetime(d)
        if reason:
            return reason if reason in _TERMINAL_LABEL else "uncertain"
    values = {_text(d.get(k)).lower() for k in ("state", "status", "job_status")}
    codes = {_TERMINAL[x] for x in values if x in _TERMINAL}
    codes.update(code for flag, code in _TERMINAL.items() if d.get(flag) is True)
    if not codes:
        return ""
    if (
        error
        or state in ("running", "queued", "reviewing", "blocked", "paused", "stop_requested")
        or any(
            d.get(k) is True
            for k in (
                "running",
                "active",
                "submitted",
                "queued",
                "awaiting_input",
                "awaiting_approval",
            )
        )
        or any(
            _MAP.get(x) in ("running", "queued", "reviewing", "paused", "blocked") for x in values
        )
        or any(d.get(x) is False for x in values if x in _TERMINAL)
    ):
        return "uncertain"
    return next(code for code in ("superseded", "expired", "closed", "retired") if code in codes)


_MAP = {s: state for state, names in _STATES.items() for s in (state, *names.split())}
_META = {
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
    "process": ("session_id", "yielded_session_id"),
    "handoff": ("id",),
    "child": ("subagent_id", "child_subagent_id", "child_id"),
    "job": ("job_id", "ticket", "task_id", "run_id", "batch_id"),
}
_ID = re.compile(r"[\w.:-]{1,180}")


def _text(x: Any) -> str:
    return x.strip().encode("utf8", "replace").decode("utf8") if isinstance(x, str) else ""


def _id(x: Any) -> str:
    if x is None or (type(x) is int and x.bit_length() > 600):
        return ""
    s = str(x) if type(x) is int else _text(x)
    return s if _ID.fullmatch(s) else ""


def _dict(x: Any) -> dict:
    return x if isinstance(x, dict) else {}


def _items(x: Any) -> list:
    return x if isinstance(x, list) else []


def _first(data: dict, keys: tuple) -> str:
    for key in keys:
        if key in data and (value := _id(data[key])):
            return value
    return ""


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
        or d.get("isError") is True
        or d.get("is_error") is True
        or d.get("success") is False
        or d.get("ok") is False
        or status in ("error", "failed", "failure", "blocked", "cancelled", "canceled")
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
    return state, error


def _attempt(data: dict) -> str:
    # A standalone run_id already identifies the job. Never rank opaque IDs.
    value = _first(data, ("attempt_id", "attempt"))
    if not value and "run_id" in data and _first(data, ("job_id", "ticket", "task_id")):
        value = _id(data.get("run_id"))
    return value


def _job_state(d: dict, state: str, error: str) -> tuple[str, str]:
    """Only generic jobs use these peer fields. Transport success is not a job state."""
    if error not in ("", "tool_error", "timeout"):
        return state, error
    if "job_status" in d or ("status" in d and "state" in d):
        states = {
            _MAP[s]
            for k in ("state", "status", "job_status")
            if (s := _text(d.get(k)).lower()) in _MAP
        }
        if len(states) > 1:
            return "unknown", "state_conflict"
        if states:
            state = next(iter(states))
    if (
        state == "completed"
        and (
            error
            or d.get("queued") is True
            or any(_number(d.get(k)) and d[k] != 0 for k in ("exit_code", "returncode"))
        )
        or state == "running"
        and (d.get("running") is False or d.get("active") is False)
    ):
        return "unknown", "state_conflict"
    if d.get("blocked") is True:
        if state not in ("unknown", "blocked"):
            return "unknown", "state_conflict"
        state = "blocked"
    state, error = _structured_state(d, "job", state, error)
    # A count can disprove full completion, never demonstrate acceptance.
    if (
        not error
        and state in ("completed", "unknown")
        and d.get("active") is not True
        and d.get("running") is not True
    ):
        # Check the original pair before a typed alias can downgrade the state.
        # Negative or fractional values are absent from the integer projection.
        done, total = d.get("completed"), d.get("scheduled")
        numeric_pair = _number(done) and _number(total)
        if numeric_pair and not 0 <= done <= total:
            return "unknown", "state_conflict"
        values = d.get("sumeru_counts")
        state, error = completion_state(values if isinstance(values, dict) else d, state)
        if not error and numeric_pair and done < total:
            state = "partial"
    return state, error


def _envelope_error(kind, act, args, d, outer, actual, status):
    """Validate the subject and the whole envelope, including negative peer fields."""
    keys = _IDS[kind]
    independent = act in ("start", "spawn", "save")
    requested = "" if independent else _first(args, keys)
    for src in (d, outer) if d is not outer else (d,):
        if any(k in src and not _id(src[k]) for k in keys + ("source_instance", "generation_id")):
            return "incomplete_receipt"
        if (
            kind == "job"
            and len({_id(src[k]) for k in ("job_id", "ticket", "task_id") if k in src}) > 1
        ):
            return "ref_mismatch"
        if (
            "attempt" in src
            and "attempt_id" in src
            and _id(src["attempt"]) != _id(src["attempt_id"])
        ):
            return "attempt_conflict"
        if src.get("truncated") or src.get("sumeru_parse") == "incomplete":
            return "incomplete_receipt"
        statuses = {_text(src.get(k)).lower() for k in ("state", "status", "job_status")}
        if statuses & {"not_found", "查無案號", "缺少有效案號"}:
            return "not_found"
        if len({_MAP[x] for x in statuses if x in _MAP}) > 1:
            return "state_conflict"
        if src is outer and d is not outer:
            if (
                _failure(outer, status, "")
                or statuses
                & {
                    "error",
                    "failed",
                    "failure",
                    "timeout",
                    "timed_out",
                    "cancelled",
                    "canceled",
                    "blocked",
                    "失敗",
                    "錯誤",
                    "逾時",
                }
                or outer.get("incomplete")
                or outer.get("partial")
                or outer.get("blocked")
            ):
                return "incomplete_receipt"
            if _first(outer, keys) and _first(outer, keys) != actual:
                return "ref_mismatch"
            if any(
                outer.get(k) and d.get(k) and _id(outer[k]) != _id(d[k])
                for k in ("source_instance", "generation_id", "version", "tool_version")
            ):
                return "state_conflict"
    if not independent:
        if (
            any(k in args and not _id(args[k]) for k in keys)
            or requested
            and actual
            and requested != actual
            or any(k in args and k in d and _id(args[k]) != _id(d[k]) for k in keys)
        ):
            return "ref_mismatch"
    if status in ("failed", "failure", "error", "timeout", "timed_out", "canceled", "cancelled"):
        return "incomplete_receipt"
    return ""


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
    title = _text(d.get("title"))
    extra, notes = {}, []
    if kind == "process":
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
    if kind == "job":
        if d is not outer:
            error = error or _failure(outer, _text(outer.get("status")).lower(), "")
        state, error = _job_state(d, state, error)
    if kind == "job":
        attempt = _attempt(d)
        asked = _attempt(args) if requested else ""
        if attempt and asked and attempt != asked:
            state, error = "unknown", "attempt_conflict"
        elif attempt or asked:
            extra["attempt_id"] = attempt or asked
        if error == "state_conflict":
            acceptance = "unknown"
        if state == "unknown" and not raw:
            if d.get("active") is True or d.get("running") is True:
                state = "running"
            elif submitted is True or d.get("queued") is True:
                state = "queued"
        if _number(d.get("completed")) and _number(d.get("scheduled")):
            notes.append(f"本階段{d['completed']}/{d['scheduled']}")
    missing = d.get("missing") or d.get("missing_files")
    if missing or d.get("partial") is True or (kind == "job" and d.get("incomplete") is True):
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
    if (
        d.get("sumeru_parse") == "incomplete" or outer.get("sumeru_parse") == "incomplete"
    ) and state != "failed":
        if error in ("", "missing", "tool_error"):
            error = "incomplete_receipt"
    if error in (
        "not_found",
        "stale_receipt",
        "version_changed",
        "ref_mismatch",
        "invalid_ticket",
        "state_conflict",
        "attempt_conflict",
        "incomplete_receipt",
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
    if error in ("ref_mismatch", "invalid_ticket"):
        # Keep the typed reason and the outer fingerprint. A different subject's
        # output and child links must not be attributed to this request.
        extra.clear()
        title, notes, version, submitted = "", [], "", None
    if artifact and error not in (
        "state_conflict",
        "attempt_conflict",
        "incomplete_receipt",
        "ref_mismatch",
        "invalid_ticket",
    ):
        extra["artifact"] = artifact
    if kind == "job":
        # A list's completion time dates the list call, not the individual jobs.
        stamp = d.get("observed_at", d.get("completed_at") if state == "completed" else None)
        if stamp is None:
            stamp = outer.get("observed_at")
    else:
        stamp = d.get(
            "observed_at",
            d.get("completed_at", outer.get("observed_at", outer.get("completed_at"))),
        )
    if _stamp(stamp) is not None:
        extra["observed_at"] = stamp
    # Bind only structured, returned IDs. A failed cancel invocation or a missing
    # return never certifies retirement of the requested subject.
    envelope_error = (
        _envelope_error(kind, act, args, d, outer, actual, status) if kind == "job" else ""
    )
    if envelope_error:
        error, state, acceptance = envelope_error, "unknown", "unknown"
        if error == "ref_mismatch":
            ref = ""
        extra.clear()
        notes, title, submitted, version = [], "", None, ""
    if kind == "job" and error not in ("", "missing"):
        notes = []
        extra.pop("artifact", None)
    if actual and ref and kind == "job" and not envelope_error:
        for k in ("source_instance", "generation_id"):
            if value := _id(d.get(k, outer.get(k))):
                extra[k] = value
        if (
            error in ("", "missing")
            and _stamp(d.get("expires_at")) is not None
            and not _failure(outer, status, "")
        ):
            extra["expires_at"] = d["expires_at"]
        reason = _lifetime(d, state, "" if error == "missing" else error)
        if outer is not d and error in ("", "missing"):
            reason = reason or _lifetime(outer, "unknown", "")
            until = _stamp(outer.get("expires_at"))
            if until is not None and (
                "expires_at" not in extra or until < _stamp(extra["expires_at"])
            ):
                extra["expires_at"] = outer["expires_at"]
        if (
            reason
            and error in ("", "state_conflict", "missing")
            and not _failure(outer, status, "")
        ):
            extra["retirement"] = reason
            state, acceptance = ("unknown" if reason == "uncertain" else "stopped"), "unknown"
    if (
        actual
        and ref
        and kind == "job"
        and not extra.get("retirement")
        and error in ("", "missing")
        and not _failure(outer, status, "")
        and not d.get("truncated")
        and not outer.get("truncated")
        and not d.get("sumeru_parse")
        and not outer.get("sumeru_parse")
    ):
        values = facts(d, pos)
        omitted = outer.get("sumeru_index_omitted")
        if type(omitted) is int and 0 < omitted < (1 << 257) and (omitted >> pos) & 1:
            values["索引不完整"] = True
        if values:
            extra["facts504"] = values
            if values.get("欄位待核"):
                notes.append("欄位矛盾或不完整，數量待核")
                if kind == "job":
                    state, error, acceptance = "unknown", "state_conflict", "unknown"
                    extra.pop("facts504", None)
                    extra.pop("artifact", None)
                    notes = ["欄位有矛盾，數量待核"]
            if pos:
                notes.append("清單單列，非總盤點")
    label = LABELS[state]
    if "retirement" in extra:
        label = _TERMINAL_LABEL[extra["retirement"]]
        if extra["retirement"] != "uncertain" and raw in ("已永久刪除", "已作廢", "已結案"):
            label = raw
        notes = []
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


def _json_object(pairs: list) -> dict:
    # json.loads normally retains the last duplicate, even for conflicting IDs.
    obj = dict(pairs)
    if len(obj) != len(pairs):
        seen = set()
        for k, _ in pairs:
            if k in seen:
                obj.pop(k, None)
            seen.add(k)
        obj["sumeru_parse"] = "incomplete"
    return obj


def normalize(tool: str, args: dict, result: Any, status: str = "") -> list[dict]:
    """只採用工具的結構欄位。清單保留原位置，不以書名、PID 或子任務順序造案號。"""
    if isinstance(result, (str, bytes)):
        try:
            result = json.loads(result, object_pairs_hook=_json_object)
        except (ValueError, RecursionError):
            result = {"sumeru_parse": "incomplete"}
    tool, status = _text(tool), _text(status).lower()
    args, data = _dict(args), _dict(result)
    kind = _META.get(tool, "job")
    act = (
        _id(args.get("action")) or _id(data.get("action")) or ("spawn" if kind == "child" else tool)
    )
    groups = {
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
    if value is None:
        return None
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


def _received(r: dict) -> float | None:
    for field in ("ts", "timestamp", "created_at"):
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
        _id(r.get("source_instance")),
        _id(r.get("generation_id")),
    )


def _conflict_refs(left: dict, right: dict) -> list[dict]:
    """Return only bounded source locators and canonical states, never raw tool text."""
    refs = {}
    for item in (left, right):
        for part in (item.get("counterparts") or [item])[:2]:
            if not isinstance(part, dict):
                continue
            key = _id(part.get("event_id"))
            state = part.get("state")
            if key and isinstance(state, str) and state in LABELS:
                refs[key] = dict(event_id=key, state=state)
    return [refs[k] for k in sorted(refs)[:2]]


def _history(records: Iterable[dict]) -> list[dict]:
    events, seen = [], {}
    for r in records:
        if not isinstance(r, dict) or not _text(r.get("ref")) or not _text(r.get("kind")):
            continue
        token = _id(r.get("source_call")) or _id(r.get("call_id")) or _id(r.get("event_id"))
        if token:
            generic = r["kind"] == "job" or bool(r.get("attempt_id"))
            key = (_key(r), token, None if generic else _stamp(r.get("observed_at")))
            if key in seen:
                n = seen[key]
                old = events[n]
                moved = old.get("ordinal") != r.get("ordinal")
                changed = generic and (
                    _attempt(old) != _attempt(r)
                    or _stamp(old.get("observed_at")) != _stamp(r.get("observed_at"))
                    or (
                        old.get("receipt_sha")
                        and r.get("receipt_sha")
                        and old["receipt_sha"] != r["receipt_sha"]
                    )
                )
                if (
                    moved
                    or changed
                    or any(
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
                            "retirement",
                            "expires_at",
                            "facts504",
                        )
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
                    for field in ("facts504", "detail", "receipt_sha", "artifact"):
                        merged.pop(field, None)
                    if witnesses := _conflict_refs(old, r):
                        merged["counterparts"] = witnesses
                    if moved or old.get("order_conflict"):
                        merged["order_conflict"] = True
                    if generic:
                        for field in ("artifact", "detail", "title", "last_known"):
                            merged.pop(field, None)
                    times = [v for v in (_received(old), _received(r)) if v is not None]
                    if times:
                        merged["ts"] = min(times)
                    events[n] = merged
                elif generic and (stamp := _received(r)) is not None:
                    previous = _received(old)
                    if previous is None or stamp < previous:
                        events[n] = r
                continue
            seen[key] = len(events)
        events.append(r)
    # List positions and recent calls follow delivery order, independent of job clocks.
    if all(_received(r) is not None for r in events):
        events.sort(key=_received)
    return events


def _timelines(events: list[dict]):
    """Sort within a subject's own slots. Other jobs cannot affect its clock."""
    keys, groups = [], {}
    for i, r in enumerate(events):
        key = _key(r)
        keys.append(key)
        groups.setdefault(key, []).append(i)
    ordered = events.copy()
    for indices in groups.values():
        if len(indices) == 1:
            continue
        rows = [events[i] for i in indices]
        clock = _when
        if (rows[0]["kind"] == "job" or any(r.get("attempt_id") for r in rows)) and any(
            _stamp(r.get("observed_at")) is None for r in rows
        ):
            clock = _received
        stamps = [clock(r) for r in rows]
        if None not in stamps:
            # Tied observations must also be stable if an unrelated record lacks ts.
            if (
                clock is _when
                and len(set(stamps)) < len(rows)
                and all(_received(r) is not None for r in rows)
            ):
                rows.sort(key=_received)
            rows.sort(key=clock)
            for i, r in zip(indices, rows):
                ordered[i] = r
    return zip(keys, ordered)


_OLD_PROGRESS = re.compile(r"本階段(\d{1,18}(?:\.\d{1,12})?)/(\d{1,18}(?:\.\d{1,12})?)")


def _job_row(r: dict) -> dict:
    """Read legacy normalized records in memory, without rewriting their source."""
    row = dict(r)
    if attempt := _attempt(r):
        row["attempt_id"] = attempt
    else:
        row.pop("attempt_id", None)
    if r.get("kind") == "job":
        for key in ("verified", "accepted", "approved"):
            row.pop(key, None)
        row["acceptance"] = "unknown"
    if r.get("kind") == "job" and r.get("state") == "completed" and r.get("detail"):
        # Earlier rows stored the two numbers only in this exact generated format.
        counts = _OLD_PROGRESS.fullmatch(_text(r.get("detail")))
        if counts and float(counts[1]) < float(counts[2]):
            row.update(state="partial", label=LABELS["partial"])
    if r.get("gap") and r.get("state") == "unknown" and not r.get("error"):
        row["error"] = "incomplete_receipt"
    row["order_basis"] = (
        "uncertain"
        if row.get("error") in ("receipt_conflict", "attempt_conflict")
        else "observed"
        if _stamp(r.get("observed_at")) is not None
        else "receipt"
    )
    return row


def _ordered_job(prior: dict, row: dict, seen: set | None) -> dict | None:
    """Only compare like clocks. A retired attempt cannot return on delivery order alone."""
    old, new = prior.get("attempt_id"), row.get("attempt_id")
    if seen and old != new and new in seen and (old or prior.get("order_basis") == "uncertain"):
        # Even a real, later finish of a superseded run describes that run alone.
        return None
    a, b = _stamp(prior.get("observed_at")), _stamp(row.get("observed_at"))
    if a is not None and b is not None:
        if a != b:
            return row if b > a else None
        reason = "time_conflict"
    else:
        left, right = _received(prior), _received(row)
        if left is not None and right is not None and right < left:
            return None
        if row.get("state") == "unknown" and row.get("error"):
            return row
        if left is not None and right is not None and left < right:
            if (
                not old
                and prior.get("error") == "incomplete_receipt"
                and new
                and row.get("state") != "unknown"
            ):
                return row
            if (
                seen
                and None in seen
                and old
                and old != new
                and row.get("state") == "completed"
                and prior.get("state") in ("queued", "running", "reviewing")
            ):
                # A missing receipt can hide the identity of an older attempt.
                # An unanchored finish does not end the known live attempt.
                return None
        if bool(old) != bool(new):
            reason = "attempt_conflict"
        elif (
            a is None
            and b is None
            and (
                (left is not None and right is not None and left < right)
                or (old != new and left is None and right is None)
            )
        ):
            return row
        else:
            reason = "time_conflict"
    if old == new and all(
        prior.get(k) == row.get(k)
        for k in ("state", "error", "artifact", "detail", "version", "acceptance", "facts504")
    ):
        return row if b is not None else None
    # Keep both source events in _history. Do not attach an arbitrary path or
    # infer a last known state from two observations with no proven order.
    common = {
        k: v
        for k, v in row.items()
        if k in prior
        and v == prior[k]
        and k not in ("artifact", "detail", "title", "last_known", "facts504", "receipt_sha")
    }
    common.update(
        state="unknown",
        label=LABELS["unknown"],
        error=reason,
        acceptance="unknown",
        order_basis="uncertain",
    )
    if witnesses := _conflict_refs(prior, row):
        common["counterparts"] = witnesses
    return common


def _reduce(events: list[dict]) -> dict:
    latest, attempts = {}, {}
    for key, r in _timelines(events):
        prior = latest.get(key)
        if r.get("retirement"):
            latest[key] = dict(r)
            continue
        if prior and prior.get("retirement"):
            continue
        if (
            prior
            and r.get("action") in ("write", "submit", "close", "steer", "handoff")
            and r.get("state") == "unknown"
            and not r.get("error")
            and not r.get("gap")
        ):
            continue
        if r["kind"] == "job" or r.get("attempt_id") or (prior and prior.get("attempt_id")):
            row = _job_row(r)
            attempt = row.get("attempt_id")
            gap = row.get("error") == "incomplete_receipt" and not attempt
            seen = attempts.setdefault(key, set()) if attempt or gap else None
            if prior:
                row = _ordered_job(prior, row, seen)
            if attempt or gap:
                seen.add(attempt)
            if row is None:
                continue
        else:
            if prior:
                a, b = _when(prior), _when(r)
                if a is not None and b is not None and a > b:
                    continue
            row = dict(r)
        if _text(row.get("state")) not in LABELS:
            row.update(state="unknown", label=LABELS["unknown"], acceptance="unknown")
        if (
            prior
            and row.get("attempt_id") == prior.get("attempt_id")
            and row.get("order_basis") != "uncertain"
        ):
            if (
                not row.get("title")
                and prior.get("title")
                and row.get("version") == prior.get("version")
            ):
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
        if prior:
            del latest[key]
        latest[key] = row
    return latest


def reduce_jobs(records: Iterable[dict]) -> list[dict]:
    """最後有效回條依時間由舊到新。查證失敗另附上次紀錄，絕不補造案號。"""
    return list(_reduce(_history(records)).values())


def _trace(row, history):
    """Bounded, visible delivery history, never an estimate of physical executions."""
    if (
        row.get("kind") != "job"
        or row.get("retirement")
        or row.get("error")
        in (
            "receipt_conflict",
            "time_conflict",
            "attempt_conflict",
            "state_conflict",
            "incomplete_receipt",
            "stale_receipt",
            "not_found",
            "version_changed",
            "ref_mismatch",
        )
        or row.get("gap") not in (None, "", "reduced")
    ):
        return
    key = _key(row)
    rows = [r for r in history if _key(r) == key and r.get("version") == row.get("version")]
    if not rows or any(r.get("retirement") or r.get("_inactive") for r in rows):
        return
    sha, call = row.get("receipt_sha"), row.get("source_call")
    if not all(isinstance(v, str) and re.fullmatch("[0-9a-f]{64}", v) for v in (sha, call)):
        return
    if any(
        r.get("error") in ("receipt_conflict", "ref_mismatch")
        or not r.get("source_call")
        or not r.get("event_id")
        for r in rows
    ):
        return
    attempts = {k for r in rows if (k := _attempt(r))}
    trace = dict(
        sha256=sha,
        source_call=call,
        回條數=len(rows),
        範圍="可見同版回條，依收件先後，非執行總次數",
    )
    if attempts:
        trace["已識別嘗試數"] = len(attempts)
    if len(rows) > 1:
        # Never let an isolated late result masquerade as the latest execution.
        sample = rows if len(rows) <= 5 else rows[:1] + rows[-4:]
        if len(sample) < len(rows):
            trace["省略中段回條"] = len(rows) - len(sample)
        trace["先後"] = [
            {
                k: r[k]
                for k in ("event_id", "state", "attempt_id", "ts", "error", "ordinal")
                if r.get(k)
            }
            for r in sample
        ]
    return trace


_ORD = re.compile(
    r"第\s*(\d{1,4}|[一二兩三四五六七八九十])(?!\d|\s*次)\s*([本案個項筆份支組張件台]?)"
)
_INTENTS = (
    ("restart", r"重做|重跑|重來|重開|重啟|再跑|重新(?:做|開始|跑|執行)|從頭"),
    ("resume", r"接著做|接下去|繼續|接續|續作|續跑|恢復執行|接手"),
    ("stop", r"停一下|先停|暫停|停止|停掉|取消|中止|停下|^停$"),
)
# One shared intent for short progress questions, independent of the tool type.
# Never resolve a pronoun by selecting the most recent of several jobs.
PROGRESS = re.compile(
    r"(?:「[^」]{1,96}」|『[^』]{1,96}』|\"[^\"]{1,96}\"|\x60[^\x60]{1,96}\x60|[A-Za-z_][A-Za-z0-9_.-]{0,95})"
    r"\s*(?:(?:這個|的)?欄位)?(?:有|共有|是|還有|剩)?(?:幾筆|幾個|多少|筆數|長度|數量)|"
    r"待驗|待補|回條|幾次(?:嘗試|重試|重跑)|(?:重試|嘗試|重跑)(?:了)?幾次|"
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


def lookup(records: Iterable[dict], query: str, now: Any = None, *, archive=False) -> dict:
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
    if not archive:
        retired = {_key(r) for r in events if r.get("retirement") or r.get("_inactive")}
        when = _stamp(datetime.now(_TZ) if now is None else now)
        if when is not None:
            retired.update(
                _key(r)
                for r in events
                if (v := _stamp(r.get("expires_at"))) is not None and v <= when
            )
        if retired:
            if any(
                re.search(
                    r"(?<![a-z0-9_-])" + re.escape(r["ref"].casefold()) + r"(?![a-z0-9_-])", q
                )
                for r in events
                if _key(r) in retired
            ):
                return answer("指定工作已退出，請回查原始紀錄")
            events = [r for r in events if _key(r) not in retired]
    # Selectors identify source coordinates, never additional job codes.
    body = re.sub(
        r"(?<![a-z0-9_])(?:tool|source_instance|generation_id|version)\s*=\s*[a-z0-9_.:-]+", " ", q
    )
    versions = {v.casefold() for v in re.findall(r"(?<![a-z0-9_])version\s*=\s*([a-z0-9_.:-]+)", q)}
    known = {_text(r.get("ref")).casefold() for r in events}
    for match in re.finditer(r"(?<![a-z0-9_.:-])v[0-9]+(?:\.[0-9]+)*(?![a-z0-9_.:-])", body):
        if match[0] not in known:
            versions.add(match[0])
    if len(versions) > 1:
        return answer("版本不唯一，請核對版本", ambiguous=True)
    if versions:
        events = [r for r in events if _text(r.get("version")).casefold() in versions]
        if not events:
            return answer("查無指定版本", ambiguous=True)
    latest = _reduce(events)
    family = next(
        (
            k
            for k, pat in (
                ("handoff", "交接"),
                ("child", "子工作|子任務|子智能體|子代理"),
                ("process", "背景程序|程序|終端|proc_"),
                ("file", "檔案|文件"),
            )
            if re.search(pat, target)
        ),
        "",
    )
    explicit = set(
        re.findall(
            r"(?<![a-z0-9_.:-])(?:[a-f0-9]{32}|proc_[a-z0-9_-]+|sa-\d+-[a-z0-9]+|h-[a-f0-9]{10})(?![a-z0-9_.:-])",
            body,
        )
    )
    explicit.update(
        re.findall(
            r"(?:案號|工單號|ticket|job_id|session_id|subagent_id|task_id|run_id|batch_id)\s*[:=#]?\s*([a-z0-9_.:-]+)",
            body,
        )
    )
    # Work with whole tokens (including dots and colons). Unknown or second
    # identifiers never silently disappear just because only one job is known.
    body = re.sub(r"第\s*\d{1,4}\s*(?:次|[本案個項筆份支組張件台])", " ", body)
    body = re.sub(
        r"(?<![a-z0-9_.:-])(?:ticket|job_id|session_id|subagent_id|task_id|run_id|batch_id)\s*:",
        " ",
        body,
    )
    names = {_text(r.get("title")).casefold() for r in events if r.get("title")}
    fields = {
        key.casefold()
        for r in events
        for bucket in ("本回條清單長度", "本回條明示counts")
        for key in _dict(_dict(r.get("facts504")).get(bucket))
    }
    for token in re.findall(r"[a-z0-9_][a-z0-9_.:-]*", body):
        if token in known:
            explicit.add(token)
        elif token in versions or token in names or token in fields:
            continue
        elif any(ch.isdigit() for ch in token) and (len(token) >= 3 or token.isdecimal()):
            explicit.add(token)
    if len(explicit) > 1 or explicit - known:
        return answer("有多個或未收錄的代號，請核對完整案號", ambiguous=True)
    if ordinal and re.search("剛才|剛剛|最新清單|上一份清單|最後一次清單", q):
        last = next(
            (
                r
                for r in reversed(events)
                if r.get("ordinal") and (not family or r.get("kind") == family)
            ),
            None,
        )
        if last and last.get("call_id"):
            events = [r for r in events if r.get("call_id") == last["call_id"]]
    if explicit:
        events = [r for r in events if r["ref"].casefold() in explicit]
    elif family:
        events = [r for r in events if r["kind"] == family]
    else:
        events = [r for r in events if r["kind"] in ("job", "process", "child")]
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
        if any(_text(latest[k].get("title")).casefold() not in named for k in keys):
            return answer("舊名稱與本版回條不一致，請核對版本及案號", ambiguous=True)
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
    if intent == "check" and (trace := _trace(matches[0], events)):
        matches = [dict(matches[0], trace504=trace)]
    return answer(
        "依原始清單找到歷史紀錄，現況待查" if ordinal else "找到歷史紀錄，現況待查", matches
    )
