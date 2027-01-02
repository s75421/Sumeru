"""Typed public hooks for Hermes 1.1.1+. The adapter contributes context without patching host code."""

from dataclasses import fields
from importlib.util import find_spec
from typing import Literal

from hermes_sdk import Plugin, ToolCall, ToolParams, model, session, skill, subagent, turn
from hermes_sdk import tool as tools
from hermes_sdk.hooks import AddContext, ReplaceResult

from . import channels, evidence, gaps, handoff, skill_evidence
from .artifacts import observe_tool, worksheet
from .client import CLIENT, DATA, LOG
from .hooks import LOCK, TURNS, child, collision, compact, observe_stop, pre, spawn_child
from .hooks import skill as skill_event
from .hooks import turn as active
from .host import cleanup
from .receipts import Receipts, tool
from .rescue504 import RescueMemoryProvider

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
    if collision(ctx.session_id, ctx.task_id):
        return '{"status":"回合識別衝突，無法確認來源","evidence":[]}'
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


def _bound_event(payload):
    rec = active(**payload)
    task = payload.get("task_id")
    if not rec or rec.get("_interrupted") or (task and rec.get("task") and rec["task"] != task):
        return None
    return rec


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
    rec = _bound_event(kw)
    if not rec:
        return
    evidence.reply(rec, event)
    cleanup(**kw)


@plugin.on(tools.transform_result)
def result(ctx, event):
    try:
        kw = args(event)
        rec = _bound_event(kw)
        if not rec or rec.get("omit") or handoff.paused():
            return
        # The readback snapshot still runs. Machine transports retain the exact schema.
        text = worksheet(**kw)
        if text is not None and not channels.machine(rec):
            handoff.note_view(rec, text)
            return ReplaceResult(text)
    except Exception as exc:
        LOG.warning("Worksheet unavailable %s", type(exc).__name__)


@plugin.on(tools.started)
def started(ctx, event):
    gaps.started(_bound_event(args(event)), event)


@plugin.on(tools.finished)
def finished(ctx, event):
    payload = args(event)
    rec = _bound_event(payload)
    # SDK identifiers are optional. Never attribute a late result to another
    # task just because its window is the only one still open.
    if not rec or not payload.get("turn_id"):
        # A task may outlive multiple turns. No durable attribution is possible.
        if not handoff.paused():
            gaps.count("unbound_return")
        return
    gaps.returned(rec, event)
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
        rec = _bound_event(kw)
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
    # Early exits may skip reply_ready. A Gateway task id can span several turns.
    sid, tid = event.session_id, event.turn_id
    if not sid or not tid:
        return
    task = getattr(event, "task_id", None)
    with LOCK:
        record = TURNS.get((sid, tid))
        if task and record and record.get("task") and task != record["task"]:
            return
    gaps.finish_turn(record)
    try:
        if event.failed is True or event.interrupted is True:
            # The handoff needs the live record to locate any compaction aliases.
            handoff.abandon(sid, tid)
    finally:
        with LOCK:
            same = TURNS.get((sid, tid)) is record
            if same and record is not None:
                # Match by object identity, never by task or by equal content.
                for key in [k for k, value in TURNS.items() if value is record]:
                    TURNS.pop(key, None)
                evidence.abandon(record)
        # With empty text finish discards pending aliases without verifying or
        # emitting a reply. Leave completed audit and late child records intact.
        if same:
            receipts.finish(session_id=sid, turn_id=tid, response_text="")


@plugin.on(turn.interrupted)
def stop(ctx, event):
    payload = args(event)
    sid = payload.get("session_id")
    rec = _bound_event(payload)
    if not rec:
        return
    if sid:
        from . import scene_link

        rec["_interrupted"] = True
        evidence.abandon(rec)
        scene_link.drop(sid)
        handoff.clear_session(sid)
    observe_stop(**payload)


# Hermes chooses at most one external provider. The typed hooks work independently.
plugin.memory(RescueMemoryProvider)
