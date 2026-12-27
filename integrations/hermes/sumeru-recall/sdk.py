"""Typed public hooks for Hermes 1.1.1+. The adapter contributes context without patching host code."""

from dataclasses import fields

from hermes_sdk import Plugin, ToolCall, ToolParams, model, session, skill, subagent, turn
from hermes_sdk import tool as tools
from hermes_sdk.hooks import AddContext, ReplaceResult

from .artifacts import observe_tool, worksheet
from .client import CLIENT
from .hooks import child, compact, observe_stop, pre, spawn_child
from .hooks import skill as skill_event
from .hooks import turn as active
from .host import cleanup
from .receipts import Receipts, tool

plugin = Plugin()
receipts = Receipts()


class Recall(ToolParams):
    needed_fact: str
    project: str | None = None
    subject: str | None = None
    field: str | None = None
    query: str | None = None
    valid: str | None = None
    known: str | None = None
    sid: int | None = None
    fact: int | None = None
    piece: int | None = None
    continuity: bool = False
    resume_id: int | None = None
    resume_offset: int | None = None
    concept: dict | None = None


@plugin.tool(
    toolset="sumeru_recall",
    default_platforms=["cli", "telegram", "api_server", "desktop", "web", "tui", "webchat"],
)
def sumeru_recall(ctx: ToolCall, params: Recall) -> str:
    """Find an earlier quote or decision. Use needed_fact for the missing fact, project for its scope, query for original words or field for a named value. For a compacted chat use continuity=true. 回查原文、更正與撤回，資料不足請保留未知。"""
    return tool(
        params.model_dump(exclude_none=True, exclude_defaults=True),
        session_id=ctx.session_id,
        task_id=ctx.task_id,
    )


def args(event):
    return {
        item.name: getattr(event, item.name)
        for item in fields(event)
        if not item.name.startswith("_") and getattr(event, item.name) is not None
    }


@plugin.setup
def setup(ctx):
    return CLIENT.close


@plugin.on(turn.before_start)
def before(ctx, event):
    kw = args(event)
    result = pre(**kw)
    if result and result.get("context"):
        packet = active(**kw).get("context")
        if packet:
            receipts.observe(
                tool_name="sumeru_recall",
                session_id=event.session_id,
                turn_id=event.turn_id,
                result=packet,
            )
        return AddContext(result["context"])


@plugin.on(turn.reply_ready)
def reply(ctx, event):
    cleanup(**args(event))


@plugin.on(tools.transform_result)
def result(ctx, event):
    text = worksheet(**args(event))
    if text is not None:
        return ReplaceResult(text)


@plugin.on(tools.finished)
def finished(ctx, event):
    payload = args(event)
    observe_tool(**payload)
    receipts.observe(**payload)


@plugin.on(model.output)
def output(ctx, event):
    return receipts.finish(**args(event))


@plugin.on(session.compacted)
def compacted(ctx, event):
    compact(receipts, **args(event))


@plugin.on(subagent.started)
def spawn(ctx, event):
    spawn_child(**args(event))


@plugin.on(subagent.stopped)
def finish_child(ctx, event):
    child(**args(event))


@plugin.on(skill.lifecycle)
def lifecycle(ctx, event):
    skill_event(**args(event))


@plugin.on(turn.interrupted)
def stop(ctx, event):
    observe_stop(**args(event))
