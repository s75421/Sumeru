"""Session, compaction, skill and subagent lifecycle hooks."""

import collections
import re
import threading
import time

from . import gaps
from .client import DATA, LOG, dump, run, sha
from .watch import PARAMS, Watch

LOCK = threading.RLock()
TURNS = collections.OrderedDict()
SCOPES = collections.OrderedDict()


PENDING = collections.OrderedDict()


def set_work_focus(session_id, focus, *, retain=True, sender_id="", platform="cli"):
    """One selection from a host UI, consumed by the next turn of this session.

    No value, path, tool command or answer is accepted. Supply sender_id on
    shared hosts. A host may also opt a turn out of capture without a selection.
    """
    if not isinstance(session_id, str) or not session_id or type(retain) is not bool:
        return False
    keys = {"object_id", "field", "workspace", "version"}
    if focus is not None and (
        not isinstance(focus, dict)
        or set(focus) != keys
        or any(not isinstance(v, str) or not v.strip() or len(v) > 128 for v in focus.values())
    ):
        return False
    bound = owner(platform, sender_id, session_id)
    if not sender_id and platform not in ("cli", "desktop", "tui"):
        return False
    key = session_id, bound
    with LOCK:
        if key not in PENDING and len(PENDING) >= 128:
            expired = next(
                (k for k, v in PENDING.items() if v[3] and time.monotonic() - v[0] > 120), None
            )
            if expired is None:
                return False
            del PENDING[expired]
        previous = PENDING.get(key)
        if previous and not previous[3]:
            retain = False
        PENDING[key] = (time.monotonic(), bound, dict(focus or {}), retain)
        PENDING.move_to_end(key)
    return True


def watch_work(
    session_id,
    *,
    snapshot,
    tool,
    focus=None,
    key=None,
    params=PARAMS,
    sender_id="",
    platform="cli",
    retain=True,
):
    """Register one host-owned projection. No model text can install a callback.

    Supply a local reader bound to the same artifact and base revision throughout
    this turn. It must raise if the host switches document or underlying schema.
    """
    if (
        not callable(snapshot)
        or not isinstance(tool, str)
        or not tool.strip()
        or len(tool) > 128
        or not isinstance(params, (list, tuple))
        or len(params) != 3
        or not all(isinstance(k, str) and k.strip() for k in params)
        or len(set(params)) != 3
    ):
        return False
    bound = owner(platform, sender_id, session_id)
    with LOCK:
        if not set_work_focus(
            session_id, focus, retain=retain, sender_id=sender_id, platform=platform
        ):
            return False
        slot = session_id, bound
        PENDING[slot] = (*PENDING[slot], Watch(snapshot, tool, key, tuple(params)))
        return True


def owner(platform, sender_id, session_id):
    platform = re.sub("[^a-z0-9_-]", "", str(platform or "session").lower())[:20] or "session"
    identity = (
        "sender:" + str(sender_id)
        if sender_id
        else ("local" if platform in ("cli", "desktop", "tui") else "session:" + session_id)
    )
    return platform + "-" + sha(identity)[:24]


def timeline(ctx, session, tid, kind, **kw):
    if not ctx or ctx.get("omit") or (DATA / "passive-paused").exists():
        return {}

    def missing():
        target = kw.get("args")
        if not gaps.ref(target, kw.get("tool")):
            target = kw.get("raw")
        gaps.failed(ctx, session, tid, kw.get("tool"), kw.get("call"), target, "write_error")

    try:
        response = run(
            dict(
                owner=ctx["owner"],
                timeline=dict(
                    kind=kind,
                    session=session,
                    turn=tid,
                    model=ctx.get("model", ""),
                    no_cross=bool(ctx.get("no_cross")),
                    project=ctx.get("scope", {}).get("project", ""),
                    **kw,
                ),
            )
        )
        if kind == "tool37" and ("rows" not in response or response.get("error")):
            missing()
        return response
    except Exception as exc:
        if kind == "tool37":
            missing()
        LOG.warning("Sumeru event unavailable %s", type(exc).__name__)
        return {}


def recent(session, tid=""):
    ctx = turn(session, turn_id=tid)
    if ctx:
        return ctx
    with LOCK:
        record = RECENT.get((session, tid))
        return record[1] if record and time.monotonic() - record[0] < 7200 else {}


RECENT = collections.OrderedDict()


def skill(action="", skill_name="", session_id="", task_id="", **kw):
    record = turn(session_id, task_id=task_id)
    if record and skill_name:
        timeline(
            record,
            session_id,
            record["tid"],
            "skill",
            tag=action + ":" + skill_name,
            body=dict(
                action=action,
                name=skill_name,
                uses=kw.get("use_count"),
                after_patch=kw.get("reuse_after_patch"),
            ),
        )


def spawn_child(child_subagent_id="", **kw):
    child(child_status="running", external_ref=child_subagent_id, **kw)


def child(
    parent_session_id="",
    parent_turn_id="",
    child_session_id="",
    child_status="",
    child_role="",
    **kw,
):
    if not child_session_id:
        return
    ctx = recent(parent_session_id, parent_turn_id)
    if not ctx:
        return
    code = str(child_status or "").lower()
    from_code = {
        "running": "running",
        "timeout": "timeout",
        "timed_out": "timeout",
        "blocked": "blocked",
        "cancelled": "stopped",
        "partial": "partial",
        "interrupted": "stopped",
        "failed": "failed",
        "error": "failed",
    }
    state = from_code.get(code, "reported")
    label = {
        "running": "子工作啟動",
        "timeout": "子工作逾時",
        "blocked": "子工作受阻",
        "stopped": "子工作已中斷",
        "partial": "子工作部分完成",
        "failed": "子工作失敗",
        "reported": "子工作回報，成果待核對",
    }[state]
    row = dict(
        ref=child_session_id,
        kind="child",
        tool="delegate_task",
        state=state,
        label=label,
        action="subagent_start" if code == "running" else "subagent_stop",
        acceptance="unknown",
        detail=str(child_role or "")[:90],
        ordinal=0,
        child_session=child_session_id,
        child_ref=kw.get("external_ref") or "",
    )
    timeline(
        ctx,
        parent_session_id,
        parent_turn_id,
        "tool37",
        tool="delegate_task",
        args={},
        call="child:" + child_session_id + ":" + code,
        rows=[row],
        sha=sha(dump(row)),
    )


def observe_stop(session_key="", reason="", **kw):
    # The gateway session key is not necessarily the agent session id. Never guess a match.
    sid = kw.get("session_id") or session_key
    ctx = turn(sid) if sid else {}
    if ctx:
        timeline(
            ctx, sid, ctx["tid"], "stop", body=dict(reason=reason, state="回合中斷，背景工作待查")
        )


def compact(receipts, session_id="", old_session_id="", kind="", reason="", **kw):
    from . import scene_link

    linked = False
    try:
        if not session_id or (DATA / "passive-paused").exists():
            return
        # A tool-result prune leaves the conversation and its turn window intact.
        if kind == "prune_tool_results" and (not old_session_id or old_session_id == session_id):
            linked = True
            return
        confirm = run(
            dict(
                timeline=dict(
                    kind="compact", session=session_id, old=old_session_id or "", reason=reason
                )
            )
        )
        linked = confirm.get("status") == "linked"
        if not linked:
            return
    except Exception as exc:
        LOG.warning("Sumeru compaction receipt unavailable %s", type(exc).__name__)
        return
    finally:
        scene_link.rebind(old_session_id, session_id, linked=linked)
    with LOCK:
        if old_session_id and old_session_id != session_id:
            # The outstanding per-owner refusal must survive session rotation.
            for key in list(PENDING):
                if key[0] != old_session_id:
                    continue
                item = PENDING.pop(key)
                dest = (session_id, key[1])
                older = PENDING.get(dest)
                if not older or (not item[3] and older[3]):
                    PENDING[dest] = item
            for mapping in [TURNS, RECENT]:
                for s, t in list(mapping):
                    if s == old_session_id:
                        mapping.setdefault((session_id, t), mapping[(s, t)])
            for u, s in list(SCOPES):
                if s == old_session_id:
                    SCOPES.setdefault((u, session_id), SCOPES[u, s])
            while len(SCOPES) > 512:
                SCOPES.popitem(last=False)
            while len(RECENT) > 256:
                RECENT.popitem(last=False)
            with receipts.lock:
                for s, t in list(receipts.entries):
                    if s == old_session_id:
                        receipts.entries.setdefault((session_id, t), receipts.entries[(s, t)])


def collision(session_id="", task_id="", turn_id="", **kw):
    with LOCK:
        return any(
            s == session_id
            and r.get("_collision")
            and (not turn_id or turn_id == token or not task_id or task_id in r["_collision"])
            for (s, token), r in TURNS.items()
        )


def turn(session_id="", task_id="", turn_id="", **kw):
    with LOCK:
        while TURNS and (
            len(TURNS) > 256 or next(iter(TURNS.values()))["created"] < time.monotonic() - 7200
        ):
            TURNS.popitem(last=False)
        if turn_id:
            item = TURNS.get((session_id, turn_id), {})
            if item.get("_collision") or (task_id and item.get("task") and item["task"] != task_id):
                return {}
            return item
        if collision(session_id, task_id):
            return {}
        found = [
            r
            for (s, t), r in TURNS.items()
            if s == session_id and (not task_id or r["task"] == task_id)
        ]
        return found[0] if len(found) == 1 else {}


def pre(
    session_id="",
    turn_id="",
    task_id="",
    user_message="",
    platform="",
    sender_id="",
    parent_session_id="",
    **kw,
):
    if not session_id or not turn_id or parent_session_id or not isinstance(user_message, str):
        return
    user = owner(platform, sender_id, session_id)
    if (
        not sender_id
        and str(platform).lower() not in ("cli", "desktop", "tui")
        and not (DATA / "passive-paused").exists()
    ):
        try:
            key = run(dict(route=session_id)).get("root")
            if key:
                user = user.rsplit("-", 1)[0] + "-" + key[:24]
        except Exception:
            pass
    model = kw.get("model")
    model = model if isinstance(model, str) and 0 < len(model) <= 180 else ""
    record = dict(
        tid=turn_id,
        platform=platform,
        model=model,
        task=task_id,
        created=time.monotonic(),
        owner=user,
        q=user_message,
        omit=True,
        no_cross=not sender_id and str(platform).lower() not in ("cli", "desktop", "tui"),
        cache={},
        scope={},
    )
    with LOCK:
        prior = TURNS.get((session_id, turn_id))
        if prior is not None:
            if prior["owner"] != user or prior["task"] != task_id or prior.get("_interrupted"):
                # A late reply has no sender_id. Quarantine every alias; never
                # attach an ambiguous reply to either ledger.
                prior.update(omit=True, _interrupted=True)
                record.update(omit=True, _interrupted=True, _collision=(prior.get("task"), task_id))
                try:
                    from .sdk import receipts
                except ImportError:
                    receipts = None
                for k, r in list(TURNS.items()):
                    if r is prior:
                        TURNS[k] = record
                        RECENT.pop(k, None)
                        if receipts:
                            with receipts.lock:
                                receipts.entries.pop(k, None)
            return
        TURNS[(session_id, turn_id)] = record
        pending = PENDING.pop((session_id, user), None)
    focus = {}
    retain = kw.get("retain", True) is True
    if pending:
        ts, bound, selected, keep, *watch = pending
        retain = retain and keep
        if time.monotonic() - ts <= 120 and (bound == user):
            focus = selected
            if watch and not (DATA / "passive-paused").exists():
                record["watch"] = watch[0]
    if (DATA / "passive-paused").exists() or re.match(r"(?i)^\s*/private(?:\s|$)", user_message):
        from . import scene_link

        scene_link.drop(session_id)
        return
    try:
        with LOCK:
            stamp, prior = SCOPES.get((user, session_id), (0, {}))
        messages = kw.get("conversation_history") or ()
        long = (
            len(messages) > 14
            or sum(len(str(x.get("content") or "")) for x in messages[-16:] if isinstance(x, dict))
            > 5000
        )
        hints = {}
        brief = ""
        if "watch" in record and not (DATA / "context-paused").exists():
            hints = record["watch"].begin(user_message, focus)
            brief = record["watch"].brief()
            if not hints:
                focus = {}

        try:
            from . import scene_link

            item = scene_link.take(
                session_id,
                record,
                not pending and retain and prior.get("project") in (None, "", "一般"),
            )
            if item:
                brief = scene_link.bind(record, item)
                hints = scene_link.hints(item)
                focus = item["focus"]
        except Exception as exc:
            LOG.warning("Work point unavailable %s", type(exc).__name__)

        def present(text=""):
            local_note = brief
            if not record.get("omit") and not record.get("resume"):
                if record.get("scene") and not text:
                    local_note = (
                        "本輪位置 "
                        + dump(record["scene"]["work_point"])
                        + "。須彌芥沒有提供這格的定案。若這次也沒給新值，保留原檔，只用文字回覆。"
                    )
                elif record.get("unbound_sheet") and text:
                    # A replay of an earlier file open is not a cell selection.
                    source = record["unbound_sheet"]
                    if source in text or dump(source)[1:-1] in text:
                        local_note = "前次開檔只代表讀過表格，未取得這次的選取位置。需靠選取才能填時，保留原檔，只用文字回覆。"
            note = "\n".join(x for x in (text, local_note) if x)
            return {"context": note} if note else None

        res = run(
            dict(
                owner=user,
                event=dict(
                    kind="user",
                    long=long,
                    no_cross=record["no_cross"],
                    model=model,
                    session=session_id,
                    turn=turn_id,
                    text=user_message,
                    focus=focus,
                    **hints,
                    retain=retain,
                    prior=prior if time.monotonic() - stamp < 1800 else {},
                ),
            )
        )
        record["can_select"] = (
            bool(sender_id or str(platform).lower() in ("cli", "desktop", "tui"))
            and not focus
            and prior.get("project") in (None, "", "一般")
        )
        record["scope"] = {x: res[x] for x in ("project", "subject") if x in res}
        with LOCK:
            if not res.get("omit"):
                SCOPES[(user, session_id)] = (time.monotonic(), record["scope"])
            if len(SCOPES) > 512:
                SCOPES.popitem(last=False)
        record["omit"] = bool(not res or res.get("omit") or not retain)
        if kw.get("experience") and not record["omit"]:
            from . import evidence

            evidence.begin(record, session_id, sender_id, focus.get("workspace"))
        decision = res.get("decision")
        if decision is not None:
            record["decision"] = decision
            return present(decision.get("context"))
        extra = res.get("resume") or {}
        if extra:
            record["resume"] = extra
            base = res.get("context_evidence") or {}
            if base and not base.get("memory_check"):
                record["context"] = base
                extra = {"本次規格": base.get("minimal", base["context"]), **extra}
            if isinstance(extra.get("過去工單"), list):
                # Keep immutable source addresses for audit, not in the chat prompt.
                jobs = []
                for item in extra["過去工單"]:
                    job = dict(item)
                    trace = job.pop("trace504", None)
                    if trace and trace.get("回條數", 0) > 1:
                        job["trace504"] = {
                            k: v for k, v in trace.items() if k not in ("sha256", "source_call")
                        }
                    jobs.append(job)
                extra = {**extra, "過去工單": jobs}
            if not record.get("omit") and not record.get("no_cross"):
                try:
                    from .ground506 import focus as receipt_focus

                    extra = receipt_focus(user_message, extra)
                except Exception as exc:
                    LOG.warning("Receipt presentation unavailable %s", type(exc).__name__)
            return present(dump(extra))
        if res.get("context_evidence"):
            packet = res["context_evidence"]
            record["context"] = packet
            return present(dump(packet.get("minimal", packet["context"])))
        return present()
    except Exception as exc:
        LOG.warning("Sumeru capture incomplete %s", type(exc).__name__)
