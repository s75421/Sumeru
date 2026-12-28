"""Hermes adapter entry point. The memory engine runs in its own interpreter."""

import logging
import re
import time

from .artifacts import observe_tool, verify_turn, worksheet
from .client import CLIENT
from .hooks import (
    LOCK,
    RECENT,
    TURNS,
    child,
    compact,
    observe_stop,
    pre,
    skill,
    spawn_child,
    timeline,
    turn,
)
from .receipts import SCHEMA, Receipts, tool


def cleanup(session_id="", turn_id="", **kwargs):
    verify_turn(turn(session_id=session_id, turn_id=turn_id), session_id, turn_id)
    with LOCK:
        ctx = TURNS.get((session_id, turn_id))
        if ctx:
            for k in [k for k, v in TURNS.items() if v is ctx]:
                TURNS.pop(k, None)
                RECENT[k] = (
                    time.monotonic(),
                    {key: ctx.get(key) for key in ["owner", "tid", "scope", "model", "omit"]},
                )
            while len(RECENT) > 256:
                RECENT.popitem(last=False)
    if ctx and not ctx.get("omit"):
        text = kwargs.get("assistant_response") or ctx.get("narrative", "")
        if isinstance(text, str) and text.strip():
            if text.startswith("須彌芥獨立驗收") and "模型原答（以實檔驗收為準）" in text:
                text = text.split("模型原答（以實檔驗收為準）", 1)[-1].strip()
            text = re.split(r"(?m)^須彌芥(?:查閱紀錄|原件核對|獨立驗收)", text)[0].strip()
            if text:
                timeline(
                    ctx,
                    session_id,
                    turn_id,
                    "assistant",
                    body=dict(text=text[:32000], truncated=len(text) > 32000),
                )
        if ctx.get("objective"):
            timeline(
                ctx,
                session_id,
                turn_id,
                "checkpoint",
                body={k: v for k, v in ctx["objective"].items() if k in ("state", "reason", "sid")},
            )


def register_legacy(ctx):
    ctx.register_tool(
        name="sumeru_recall",
        toolset="sumeru_recall",
        schema=SCHEMA,
        handler=tool,
        default_platforms=["cli", "telegram", "api_server", "desktop", "web", "tui", "webchat"],
    )
    receipts = Receipts()

    def observe_turn(**kw):
        supplied = pre(**kw)
        if supplied:
            info = turn(**kw).get("context")
            if info:
                receipts.observe(
                    tool_name="sumeru_recall",
                    session_id=kw["session_id"],
                    turn_id=kw["turn_id"],
                    result=info,
                )
        return supplied

    ctx.register_hook("pre_llm_call", observe_turn)
    ctx.register_hook("post_llm_call", cleanup)
    ctx.register_hook("transform_tool_result", worksheet)
    ctx.register_hook("post_tool_call", observe_tool)
    ctx.register_hook("post_tool_call", receipts.observe)
    # Compatibility entry point for hosts without typed hook events.
    from types import SimpleNamespace

    from . import channels, handoff, scene_link, skill_evidence

    def observe_finished(**kw):
        record = turn(**kw)
        if not record:
            return
        try:
            scene_link.finished(record, **kw)
            if kw.get("tool_name") in ("skills_list", "skill_view") and not handoff.paused():
                skill_evidence.finished(record, **kw)
        except Exception as exc:
            logging.getLogger(__name__).warning("Receipt unavailable %s", type(exc).__name__)

    def finish_legacy(**kw):
        result = receipts.finish(**kw)
        record = turn(**kw)
        if (
            record
            and kw.get("turn_id")
            and "response_text" in kw
            and not record.get("omit")
            and not handoff.paused()
        ):
            channels.deliver(SimpleNamespace(**kw), result, record)
        return result

    def end_legacy(**kw):
        if kw.get("failed") is True or kw.get("interrupted") is True:
            handoff.abandon(kw.get("session_id"), kw.get("turn_id"))

    ctx.register_hook("on_session_end", end_legacy)
    ctx.register_hook("post_tool_call", observe_finished)
    ctx.register_hook(
        "pre_api_request", lambda **kw: skill_evidence._event(SimpleNamespace(**kw), False)
    )
    ctx.register_hook(
        "post_api_request", lambda **kw: skill_evidence._event(SimpleNamespace(**kw), True)
    )
    ctx.register_hook("transform_llm_output", finish_legacy)
    logging.getLogger(__name__).info("Sumeru 5.0.0 registered sumeru_recall")
    ctx.register_hook("post_compaction", lambda **kw: compact(receipts, **kw))
    ctx.register_hook("subagent_start", spawn_child)
    ctx.register_hook("subagent_stop", child)
    ctx.register_hook("on_skill_lifecycle", skill)
    ctx.register_hook("agent_loop_stopped", observe_stop)
    if hasattr(ctx, "on_unload"):
        ctx.on_unload(CLIENT.close)
