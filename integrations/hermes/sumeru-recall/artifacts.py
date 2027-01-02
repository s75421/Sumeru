"""Capture tool evidence, reload local deliverables and request verification."""

import json
import re
from pathlib import Path

from . import manifest, payload, watch
from .client import DATA, LOG, dump, run, sha
from .hooks import timeline, turn

FILE_READ = "read_file"
FILE_WRITE = "write_file"


def inspect_io(record, name, args, obj, status, call):
    """Only correlate this turn's own verified local file calls."""
    if not isinstance(obj, dict):
        obj = {}
    manifest.observe(record, name, args, obj, status)
    if name == FILE_READ:
        if not record.get("context"):
            return
        if record.get("delivery"):
            record["delivery"]["ambiguous"] = True
        # A failed or untraceable second read cannot inherit an earlier source.
        prior_ambiguity = bool(record.get("ambiguous"))
        record["ambiguous"] = True
        raw = obj.get("content")
        if (
            status != "ok"
            or not isinstance(raw, str)
            or len(raw) > 524288
            or obj.get("truncated")
            or obj.get("is_binary")
        ):
            return
        lines = raw.splitlines()
        if (
            not lines
            or len(lines) != obj.get("total_lines")
            or any(not x.startswith(str(i) + "|") for i, x in enumerate(lines, 1))
        ):
            return
        data = "\n".join(x.split("|", 1)[1] for x in lines)
        if data.splitlines()[0] not in ("題號,毫秒,工具次數", "file,old,new"):
            return
        source = str(args.get("path") or "")
        if not source:
            return
        token = sha(data)
        record["ambiguous"] = prior_ambiguity or (
            "input" in record and record["input"] != (token, data, source)
        )
        record["input"] = (token, data, source)
    elif name == FILE_WRITE:
        context = record.get("context", {}).get("context", {})
        project = context.get("專案") or record.get("scope", {}).get("project") or "一般"
        fail = status != "ok" or bool(obj.get("error"))
        old = record.get("delivery")
        output = obj.get("resolved_path")
        r = dict(
            call=call,
            project=project,
            subject=context.get("對象") or record.get("scope", {}).get("subject") or "預設",
            context=context,
            failure=fail,
            q=record["q"],
            ambiguous=bool(record.get("ambiguous") or old and record.get("destination") != output),
        )
        if old and old.get("ambiguous"):
            r["ambiguous"] = True
        record.update(delivery=r, destination=output)
        if (
            fail
            or not obj.get("verified")
            or type(obj.get("bytes_written")) is not int
            or not isinstance(output, str)
        ):
            return
        body = args.get("content")
        if not isinstance(body, str) or len(body.encode("utf8")) > 524288:
            return
        r.update(sha=sha(body), fmt=Path(output).suffix.lower().lstrip("."))
        if context and record.get("input"):
            token, data, path = record["input"]
            r.update(src=token, data=data)
    elif not name.startswith("sumeru_"):
        if record.get("delivery"):
            record["delivery"]["ambiguous"] = True
        elif record.get("input"):
            record["ambiguous"] = True


def current_file(path):
    if not isinstance(path, str) or not Path(path).is_absolute():
        raise ValueError("no local path")
    p = Path(path)
    if not p.is_file() or p.stat().st_size > 524288:
        raise ValueError("not a small file")
    with p.open("rb") as f:
        raw = f.read(524289)
    if len(raw) > 524288:
        raise ValueError("file changed")
    return raw.decode("utf8")


def verify_turn(record, session, tid):
    if not record or (DATA / "passive-paused").exists():
        return
    if "verified" in record:
        return record["verified"]
    if record.get("watch"):
        record["verified"] = watch.conclude(record)
        return record["verified"]
    if manifest.binding(record):
        try:
            record["verified"] = manifest.conclude(record, session, tid)
        except Exception as exc:
            LOG.warning("Sumeru cannot read delivery %s", type(exc).__name__)
            record["verified"] = "須彌芥獨立驗收　無法確認，讀回成品時發生錯誤。"
        return record["verified"]
    if record.get("original_sheet"):
        from .selection import readback

        state, reason = readback(record, current_file)
        record["work_status"] = state
        record["objective"] = dict(state=state, reason=reason)
        record["verified"] = watch.LABEL + "[" + state + "] " + reason
        return record["verified"]
    info = record.get("context") or {}
    if info.get("memory_check") and not record.get("delivery"):
        brief = info["context"]
        message = (
            "須彌芥原件核對　" + brief["判定"] + "｜" + brief.get("原因", "只核對記載，未核實現況")
        )
        if brief.get("核對結論"):
            message = "須彌芥原件核對　" + brief["核對結論"]
        if brief.get("執行狀態"):
            message += "。" + brief["執行狀態"]
        if brief.get("尚缺"):
            message += "。" + brief["尚缺"]
        if brief.get("原句所記") and brief.get("判定") == "原件相符":
            message += "。記載值「" + str(brief["原句所記"][0]["值"]).replace("\n", " ")[:96] + "」"
        # Same-session request quotes are displayed separately from model prose.
        if brief.get("判定") == "同次對話原文候選":
            for item in brief.get("候選", [])[:3]:
                wording = item.get("使用者原話", "")
                if wording and len(wording) <= 180:
                    message += (
                        "\n　使用者原話 #"
                        + str(item["原件"])
                        + "　"
                        + json.dumps(wording, ensure_ascii=False)
                    )
        record["verified"] = message
        return message
    v = record.get("delivery")
    if not v:
        note = watch.conclude(record)
        if note:
            record["verified"] = note
            return note
        if not record.get("context") and not re.search(
            r"」(?:逐字|原樣|一字不改地)(?:寫入|存成|存到)", record["q"]
        ):
            return
        ctx = record.get("context", {}).get("context", {})
        v = dict(
            call="no_delivery",
            q=record["q"],
            project=ctx.get("專案") or record["scope"].get("project") or "一般",
            subject=ctx.get("對象") or "預設",
            context=ctx,
        )
    v = dict(
        v,
        session=session,
        turn=tid,
        model=record.get("model", ""),
        brief=info.get("mode", ""),
        assisted=bool(record.get("calculated")),
        answer=record.get("narrative", ""),
    )
    try:
        if v.get("sha") and not v.get("ambiguous"):
            content = current_file(record["destination"])
            v["path"] = record["destination"]
            if v.get("data") is not None or "」" in v["q"]:
                v["output"] = content
            if sha(content) != v["sha"]:
                if sha(content.replace("\r\n", "\n")) == v["sha"]:
                    v["sha"] = sha(content)
                else:
                    v["ambiguous"] = True
            src = record.get("input", (None, None, None))[2]
            if src:
                original = current_file(src)
                if original.replace("\r\n", "\n").removesuffix("\n") != v["data"]:
                    v["ambiguous"] = True
                else:
                    v.update(src=sha(original), data=original)
        res = run(dict(owner=record["owner"], verification=v))
        if not res.get("state"):
            raise ValueError("no external result")
        msg = "須彌芥獨立驗收　" + res["state"] + "｜" + res["reason"]
        if res.get("sid"):
            msg += "（個人原件 #" + str(res["sid"]) + "）"
        if res.get("calculation"):
            msg += "\n須彌芥重算　" + res["calculation"]
        if res.get("claims"):
            msg += "\n須彌芥文字待核　" + "、".join(res["claims"]) + "。檔案判定不涵蓋模型說明。"
        record["objective"] = res
    except Exception as exc:
        LOG.warning("Sumeru independent check incomplete %s", type(exc).__name__)
        msg = "須彌芥獨立驗收　無法確認｜本次檔案、輸入或驗收程序無法核對。"
    record["verified"] = msg
    return msg


def _observation_id(ctx, call, tool, digest, status, rows, obs):
    """Preserve divergent deliveries even on calls without a business identifier."""
    key = (tool, digest, status)
    first = ctx.setdefault("_receipt_versions", {})
    if len(first) < 256:
        first.setdefault(call, key)
    if first.get(call, key) != key or any(r.get("error") == "receipt_conflict" for r in rows):
        obs.update(
            source_call=call,
            receipt_conflict=True,
            acceptance="unknown",
            outcome="同一呼叫回報不一致，結果待核",
        )
        return "conflict:" + sha(dump([call, tool, digest, status]))
    return call


def observe_tool(
    tool_name="",
    session_id="",
    turn_id="",
    tool_call_id="",
    result=None,
    status="",
    error_type="",
    **kw,
):
    if (
        not tool_call_id
        or not tool_name
        or tool_name.startswith("sumeru_")
        or (DATA / "passive-paused").exists()
    ):
        return
    ctx = turn(session_id, turn_id=turn_id)
    if not ctx:
        return
    ctx["tool_seen"] = True
    captured = False
    obj = {}
    try:
        args = kw.get("args") if isinstance(kw.get("args"), dict) else {}
        if ctx.get("watch"):
            ctx["watch"].observe(tool_call_id, tool_name, args, status, result)
        if ctx.get("omit"):
            return
        obj, issue = payload.decode(result)
        io_status = "unknown" if issue else status
        inspect_io(ctx, tool_name, args, obj, io_status, tool_call_id)
        rows = []
        digest = None
        if tool_name != FILE_READ or issue == "invalid":
            digest, size = payload.fingerprint(result)
            filtered, raw, gap = payload.project(tool_name, args, obj, size, issue)
            name = args.get("name") or obj.get("name")
            if (
                tool_name == "skill_view"
                and not issue
                and isinstance(name, str)
                and 0 < len(name) <= 256
            ):
                timeline(
                    ctx,
                    session_id,
                    turn_id,
                    "skill",
                    tag=tool_call_id,
                    body=dict(
                        name=name,
                        version=payload.fingerprint(obj)[0] if isinstance(result, str) else digest,
                        action="view",
                    ),
                )
            receipt = timeline(
                ctx,
                session_id,
                turn_id,
                "tool37",
                tool=tool_name,
                args=filtered,
                raw=raw,
                status="unknown" if issue and status in ("ok", "success", "completed") else status,
                call=tool_call_id,
                sha=digest,
                gap=gap,
            )
            # The timeline transport owns write failures. A subsequent observation
            # error must not manufacture a second job or invalidate a saved one.
            captured = True
            rows = receipt.get("rows") or []
            if issue == "invalid":
                return
        typed = obj.get("observation", obj)
        if not isinstance(typed, dict):
            return

        def value(k):
            v = typed.get(k)
            if isinstance(v, (int, float, str)):
                return str(v)[:200]

        method = value("method")
        cond = value("condition")
        outcome = value("outcome")
        code = obj.get("exit_code", obj.get("returncode"))
        measured = bool(
            tool_name not in (FILE_READ, FILE_WRITE)
            and method
            and cond
            and outcome
            and (isinstance(obj.get("observation"), dict) or obj.get("verified") is True)
        )
        if not measured and tool_name == "write_file" and type(obj.get("bytes_written")) is int:
            obs = dict(
                method="write_file",
                condition=None,
                outcome="檔案已寫入" if obj.get("verified") and status == "ok" else "寫入待確認",
                bytes_written=obj["bytes_written"],
                filename=Path(str(obj.get("resolved_path") or "")).name,
                execution_status=status,
            )
            observation_id = _observation_id(
                ctx, tool_call_id, tool_name, digest, status, rows, obs
            )
            run(
                dict(
                    owner=ctx["owner"],
                    event=dict(
                        session=session_id,
                        turn=turn_id,
                        call=observation_id,
                        tool=tool_name,
                        kind="tool",
                        text=dump(obs),
                        observation=obs,
                        actor=tool_name,
                        context=ctx["q"],
                        result_sha=digest,
                        **ctx["scope"],
                    ),
                )
            )
            return
        if (
            not measured
            and type(code) is not int
            and status != "error"
            and type(obj.get("success")) is not bool
            and not rows
        ):
            return
        if not measured:
            outcome = (
                "執行錯誤"
                if status == "error" or code or obj.get("success") is False
                else "執行完成"
            )
            if rows and not (
                tool_name == "terminal"
                and type(code) is int
                and not rows[0].get("ref")
                and not obj.get("session_id")
            ):
                outcome = rows[0]["label"] if len(rows) == 1 else "多筆回條，逐案核對"
            elif obj.get("success") is True and code is None and status != "error":
                outcome = "呼叫成功，工作狀態待核"
            method = tool_name
            cond = None
        obs = dict(
            method=method, condition=cond, outcome=outcome, time=value("time") if measured else None
        )
        if measured and (
            rows
            or tool_name not in ("review_artifact", "audit", "review", "judge")
            or gap not in ("", "reduced")
        ):
            # A tool's own observation is a report. Only the host's separate
            # readback/verification path may establish acceptance.
            obs.update(
                reported_outcome=outcome,
                outcome=rows[0]["label"] if rows else "工具自報，結果待核",
                acceptance="unknown",
            )
        if len(rows) > 1:
            # Each item already has a distinct row in the timeline. The single
            # observation for this call cannot inherit any one item's result.
            obs.update(
                job_ref="",
                job_state="unknown",
                job_count=len(rows),
                acceptance="unknown",
                outcome="多筆回條，逐案核對",
            )
            if measured:
                obs["reported_outcome"] = outcome
        elif rows:
            obs.update(
                job_ref=rows[0].get("ref", ""),
                job_state=rows[0].get("state", ""),
                acceptance=rows[0].get("acceptance", "unknown"),
            )
            if measured and obs["job_state"] in (
                "unknown",
                "partial",
                "queued",
                "running",
                "failed",
                "timeout",
                "blocked",
                "stopped",
                "paused",
                "reviewing",
                "stop_requested",
            ):
                obs.update(reported_outcome=outcome, outcome=rows[0]["label"])
        if measured and (
            status in ("error", "blocked", "cancelled")
            or type(code) is int
            and code != 0
            or obj.get("success") is False
        ):
            obs.update(reported_outcome=outcome, outcome="執行錯誤")
        if measured:
            for k in (
                "sample",
                "duration",
                "version",
                "error_code",
                "metric",
                "result_text",
                "requirement",
                "criterion",
                "artifact_sha256",
            ):
                if value(k):
                    obs[k] = value(k)
        else:
            obs.update(
                exit_code=code if type(code) is int else None, error_type=str(error_type or "")[:80]
            )
        obs.update(
            truncated_fields=[
                k for k in obs if isinstance(typed.get(k), str) and len(typed[k]) > 200
            ],
            execution_status=status,
            exit_code=code if type(code) is int else None,
        )
        scope = ctx["scope"].copy()
        # Scope belongs to the bound turn. A claimed project cannot redirect a
        # receipt or turn an unrelated review into a verified sample here.
        if measured and any(value(k) and value(k) != scope.get(k) for k in ("project", "subject")):
            obs.update(reported_outcome=outcome, outcome="歸屬不符，待確認")
        observation_id = _observation_id(ctx, tool_call_id, tool_name, digest, status, rows, obs)
        event = dict(
            session=session_id,
            turn=turn_id,
            call=observation_id,
            tool=tool_name,
            kind="tool",
            text=dump(obs),
            observation=obs,
            actor=tool_name,
            context=ctx["q"],
            result_sha=digest or payload.fingerprint(result)[0],
            **scope,
        )
        run(dict(owner=ctx["owner"], event=event))
    except Exception as exc:
        if not captured and tool_name != FILE_READ and not ctx.get("omit"):
            from . import gaps

            ids = kw.get("args") if gaps.ref(kw.get("args"), tool_name) else obj
            gaps.failed(ctx, session_id, turn_id, tool_name, tool_call_id, ids, "capture_error")
        if tool_name in (FILE_READ, FILE_WRITE):
            ctx["ambiguous"] = True
            if ctx.get("delivery"):
                ctx["delivery"]["ambiguous"] = True
        LOG.warning("Sumeru observation incomplete %s", type(exc).__name__)


def worksheet(tool_name="", result=None, status="", session_id="", turn_id="", **kw):
    review = manifest.feedback(
        tool_name=tool_name,
        result=result,
        status=status,
        session_id=session_id,
        turn_id=turn_id,
        **kw,
    )
    if review is not None:
        return review
    # For new scopes and after independently verified errors. Keep all original tool fields.
    if tool_name != FILE_READ or status != "ok" or not isinstance(result, str):
        return
    record = turn(session_id=session_id, turn_id=turn_id)
    if not (DATA / "passive-paused").exists() and not (DATA / "context-paused").exists():
        from .selection import sheet

        view = sheet(
            record,
            session_id,
            turn_id,
            result,
            (kw.get("args") or {}).get("path"),
            current_file,
            kw.get("args"),
        )
        if view:
            return view
    packet = record.get("context") or {}
    if (
        not record.get("model")
        or packet.get("mode") not in ("核對提示", "新規格試算")
        or record.get("ambiguous")
        or record.get("delivery")
    ):
        return
    if (DATA / "passive-paused").exists() or (DATA / "context-paused").exists():
        return
    try:
        # In a Hermes sequential run the terminal observer can fire AFTER this hook.
        # Validate this call independently; only the terminal observer may bind the real receipt.
        scratch = {"context": packet}
        inspect_io(
            scratch,
            tool_name,
            kw.get("args") or {},
            json.loads(result),
            status,
            kw.get("tool_call_id", ""),
        )
        if "input" not in scratch or record.get("input", scratch["input"]) != scratch["input"]:
            return
        _, normalized, path = scratch["input"]
        raw = current_file(path)
        if (
            not normalized
            or len(raw) > 32000
            or raw.replace("\r\n", "\n").removesuffix("\n") != normalized
        ):
            return
        obj = json.loads(result)
        if (
            obj.get("truncated")
            or obj.get("is_binary")
            or obj.get("error")
            or "須彌芥本批重算" in obj
        ):
            return
        if "\n".join(x.split("|", 1)[1] for x in obj["content"].splitlines()) != normalized:
            return
        res = run(
            dict(
                owner=record["owner"],
                worksheet=dict(context=packet["context"], data=raw, text=record["q"]),
            )
        )
        if res.get("plan"):
            record["calculated"] = True
            obj["須彌芥本批重算"] = res["plan"]
            return dump(obj)
    except Exception:
        LOG.warning("Sumeru 4.0 preflight unavailable")
