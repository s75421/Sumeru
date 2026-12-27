"""Give the host explicit, limited file evidence. Never write the user's file."""

import json
from pathlib import Path

from .client import DATA, LOG, dump, run
from .hooks import turn


def binding(rec):
    return (rec.get("decision") or {}).get("contract") if rec else None


def obj(result):
    if isinstance(result, str):
        try:
            result = json.loads(result)
        except ValueError:
            return {}
    return dict(result) if isinstance(result, dict) else {}


def check(rec):
    request = dict(binding=binding(rec))
    if rec.get("receipt42"):
        request.update(rec["receipt42"])
    result = run(dict(inspect_delivery=request))
    if rec.get("stale42") and result.get("state") == "verified":
        return dict(state="unverified", fields=["failed_retry"], read=False)
    return result


def observe(rec, name, args, result, status):
    if not binding(rec):
        return
    failed = status not in ("ok", "success", None, "") or result.get("error")
    if name == "write_file":
        path = result.get("resolved_path")
        old = rec.get("receipt42", {}).get("path")
        if failed and old and path == old and result.get("stale_write_blocked") is True:
            # A refused retry cannot erase a previously observed disk discrepancy.
            rec["stale42"] = True
            return
        rec.pop("stale42", None)
        if old and old != path:
            rec["multiple42"] = True
        rec["receipt42"] = {}
        if (
            not failed
            and not rec.get("multiple42")
            and result.get("verified")
            and isinstance(result.get("bytes_written"), int)
            and isinstance(path, str)
            and Path(path).suffix.lower() == ".csv"
            and isinstance(args.get("content"), str)
            and len(args["content"]) <= 524288
        ):
            rec["receipt42"] = dict(path=path, sent=args["content"])
    elif all(k in args for k in ("path", "bytes", "digest")):
        rec["receipt42"] = (
            {} if failed else dict(arguments={k: args[k] for k in ("path", "bytes", "digest")})
        )


def feedback(tool_name="", result=None, session_id="", turn_id="", status="", **kw):
    """Report mismatched source fields in the tool observation without altering success."""
    rec = turn(session_id, turn_id=turn_id)
    if not binding(rec) or (DATA / "context-paused").exists() or (DATA / "passive-paused").exists():
        return
    args = kw.get("args") or {}
    data = obj(result)
    if not data or data.get("error") or "sumeru_check" in data:
        return
    if tool_name != "write_file" and not all(k in args for k in ("path", "bytes", "digest")):
        return
    try:
        stage = {"decision": rec["decision"]}
        observe(stage, tool_name, args, data, status)
        result42 = check(stage)
        if result42.get("state") != "mismatch":
            return
        # The host, not this plugin, decides whether another call is warranted.
        data["sumeru_check"] = dict(
            核對="本次欄位不符，尚未驗收通過",
            差異=result42["fields"],
            來源欄位=dict(zip(binding(rec)["fields"], binding(rec)["values"])),
            已讀取成品=result42["read"],
        )
        return dump(data)
    except Exception as exc:
        LOG.warning("Sumeru tool check unavailable %s", type(exc).__name__)


def conclude(rec, session, tid):
    result = check(rec)
    state = result.get("state", "unverified")
    descriptions = {
        "changed_since_write": "寫入後內容變動",
        "column_count": "欄數",
        "row_count": "列數",
        "encoding_or_csv": "編碼或 CSV 結構",
    }
    fields = ", ".join(descriptions.get(f, f) for f in result.get("fields", []))
    message = {
        "verified": "已讀回單列 CSV，三個欄位與使用者指定資料相符。未核實來源檔本身。",
        "mismatch": "驗收未通過，差異欄位或結構為 " + fields + "。",
        "unverified": "沒有可獨立讀回的成品，不能確認交付成功。",
    }[state]
    if state == "mismatch" and not result.get("read"):
        message += "只核對了工具參數，未讀到成品。"
    refs = rec["decision"].get("refs", [])
    if refs:
        message += " 依據 " + "、".join("本輪" if not n else f"對話原件 #{n}" for n in refs)
    try:
        persisted = run(
            dict(
                owner=rec["owner"],
                manifest_receipt=dict(
                    result=result,
                    message=message,
                    session=session,
                    turn=tid,
                    project=rec["scope"].get("project") or "一般",
                    refs=refs,
                ),
            )
        )
        if not persisted.get("recorded"):
            message += " 回執未保存。"
    except Exception:
        message += " 回執未保存。"
    return "須彌芥獨立驗收　" + message
