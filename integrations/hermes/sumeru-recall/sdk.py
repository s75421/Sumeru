"""Typed public hooks for Hermes 1.1.1+. The adapter contributes context without patching host code."""

from dataclasses import fields
from importlib.util import find_spec
from typing import Literal

from hermes_sdk import Plugin, ToolCall, ToolParams, model, session, skill, subagent, turn
from hermes_sdk import tool as tools
from hermes_sdk.hooks import AddContext, ReplaceResult

from . import channels, evidence, handoff, skill_evidence
from .artifacts import observe_tool, worksheet
from .client import CLIENT, DATA, LOG
from .hooks import child, compact, observe_stop, pre, spawn_child
from .hooks import skill as skill_event
from .hooks import turn as active
from .host import cleanup
from .receipts import Receipts, tool

plugin = Plugin()
# A local installation may also ship a profile-specific attachment catalog.
if find_spec(__package__ + ".catalog") is not None:
    from . import catalog

    catalog.attach(plugin)
else:
    catalog = None
skill_evidence.attach(plugin)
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
    last_audit: bool = False
    evidence: Literal["recall", "trace", "episode", "tables"] | None = None
    evidence_id: str | int | None = None


@plugin.tool(
    toolset="sumeru_recall",
    default_platforms=["cli", "telegram", "api_server", "desktop", "web", "tui", "webchat"],
)
def sumeru_recall(ctx: ToolCall, params: Recall) -> str:
    """Find an earlier quote or decision. Use needed_fact for the missing fact, project for its scope, query for original words or field for a named value. For a compacted chat use continuity=true. 回查原文、更正與撤回，資料不足請保留未知。last_audit=true 回看此對話前次的獨立核對紀錄。已啟用 5.0 工作經歷時，evidence=recall 用 query 查本輪開始前的原話。把查得的編號填入 evidence_id，用 evidence=trace、episode 或 tables 查原文、同輪經過或表格。工具回報不代表驗收成功。"""
    if params.evidence is not None or params.evidence_id is not None:
        rec = active(session_id=ctx.session_id, task_id=ctx.task_id)
        return evidence.lookup(
            rec, params.evidence, params.query or params.needed_fact, params.evidence_id
        )
    if params.last_audit:
        return channels.previous(ctx.session_id, ctx.task_id)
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
    def close():
        evidence.WORKER.close()
        CLIENT.close()

    return close


@plugin.on(turn.before_start)
def before(ctx, event):
    kw = args(event)
    if (
        event.parent_session_id
        and event.platform in ("desktop", "local", "gui")
        and not handoff.paused()
    ):
        # Resume validates native local branch provenance against the host session store.
        note = catalog and (catalog.prepare(**kw) or {}).get("context")
        return AddContext(note) if note else None
    if event.parent_session_id or event.platform == "subagent":
        quote = handoff.take(**kw)
        return AddContext(quote) if quote else None
    result = pre(**kw, experience=True)
    rec = active(**kw)
    extra = None
    if catalog and rec and not rec.get("omit") and not handoff.paused():
        extra = (catalog.prepare(**kw) or {}).get("context")
    if result and result.get("context"):
        packet = rec.get("context")
        if packet:
            receipts.observe(
                tool_name="sumeru_recall",
                session_id=event.session_id,
                turn_id=event.turn_id,
                result=packet,
            )
        text = result["context"]
        if (
            rec
            and not rec.get("omit")
            and not rec.get("resume")
            and (packet or rec.get("decision"))
        ):
            rec["shared_quote"] = text
            try:
                from . import chronicle_link

                chronicle_link.publish(event.session_id, event.user_message, text)
            except ImportError:
                pass
            except Exception as exc:
                LOG.warning("Context marker unavailable %s", type(exc).__name__)
        return AddContext(text + "\n" + extra if extra and extra not in text else text)
    if extra:
        return AddContext(extra)


@plugin.on(turn.reply_ready)
def reply(ctx, event):
    kw = args(event)
    evidence.reply(active(**kw), event)
    cleanup(**kw)


@plugin.on(tools.transform_result)
def result(ctx, event):
    try:
        kw = args(event)
        rec = active(**kw)
        if not rec or rec.get("omit") or handoff.paused():
            return
        # The readback snapshot still runs. Machine transports retain the exact schema.
        text = worksheet(**kw)
        if text is not None and not channels.machine(rec):
            handoff.note_view(rec, text)
            return ReplaceResult(text)
    except Exception as exc:
        LOG.warning("Worksheet unavailable %s", type(exc).__name__)


@plugin.on(tools.finished)
def finished(ctx, event):
    payload = args(event)
    rec = active(**payload)
    evidence.finished(rec, event)
    observe_tool(**payload)
    if rec:
        try:
            from . import scene_link

            scene_link.finished(rec, **payload)
        except Exception as exc:
            LOG.warning("Work point unavailable %s", type(exc).__name__)
    if catalog and rec and not rec.get("omit") and not (DATA / "passive-paused").exists():
        try:
            catalog.observe(**payload)
        except Exception as exc:
            LOG.warning("Catalog observation unavailable %s", type(exc).__name__)
    if rec and not rec.get("omit") and event.tool_name in ("skill_view", "skills_list"):
        try:
            if not handoff.paused():
                skill_evidence.finished(rec, **payload)
        except Exception as exc:
            LOG.warning("Skill receipt unavailable %s", type(exc).__name__)
    if event.tool_name == "sumeru_catalog" and (event.args or {}).get("action") == "knowledge":
        payload["tool_name"] = "sumeru_recall"
    receipts.observe(**payload)


@plugin.on(model.output)
def output(ctx, event):
    try:
        kw = args(event)
        rec = active(**kw)
        if not rec or (DATA / "passive-paused").exists():
            return
        rendered = channels.deliver(event, receipts.finish(**kw), rec)
    except Exception as exc:
        LOG.warning("Readback unavailable %s", type(exc).__name__)
        return
    if rendered and not rec.get("omit"):
        try:
            from . import chronicle_link

            chronicle_link.record_output(event.session_id, event.response_text, rendered)
        except ImportError:
            pass
        except Exception as exc:
            LOG.warning("Reply marker unavailable %s", type(exc).__name__)
    return rendered


@plugin.on(session.compacted)
def compacted(ctx, event):
    old = event.old_session_id or event.session_id
    handoff.clear_session(old)
    if (DATA / "passive-paused").exists():
        from . import scene_link

        scene_link.drop(old)
        scene_link.drop(event.session_id)
    else:
        compact(receipts, **args(event))
        try:
            if catalog:
                catalog.compact(**args(event))
            from . import chronicle_link

            chronicle_link.rebind(event.old_session_id, event.session_id)
        except ImportError:
            pass
        except Exception as exc:
            LOG.warning("Continuity marker unavailable %s", type(exc).__name__)


@plugin.on(subagent.started)
def spawn(ctx, event):
    handoff.offer(**args(event))
    spawn_child(**args(event))


@plugin.on(subagent.stopped)
def finish_child(ctx, event):
    handoff.discard(**args(event))
    child(**args(event))


@plugin.on(skill.lifecycle)
def lifecycle(ctx, event):
    skill_event(**args(event))


@plugin.on(turn.end)
def turn_ended(ctx, event):
    if event.turn_id:
        evidence.abandon(active(session_id=event.session_id, turn_id=event.turn_id))
    if event.failed is True or event.interrupted is True:
        handoff.abandon(event.session_id, event.turn_id)


@plugin.on(turn.interrupted)
def stop(ctx, event):
    payload = args(event)
    sid = payload.get("session_id")
    if sid:
        from . import scene_link

        evidence.abandon(active(**payload))
        scene_link.drop(sid)
        handoff.clear_session(sid)
    observe_stop(**payload)
