"""Recheck memory excerpts produced AFTER the job lookup (focus, table, handoff).

Only memory packets are projected. No interaction with live tools, their
arguments, user input, original transcripts or the outcome of tool execution.
"""

import re
from contextlib import ExitStack, closing
from pathlib import Path

from sumeru.context.tables import KEY, clear
from sumeru.conversation.ledger import digest, window
from sumeru.conversation.life503 import View
from sumeru.conversation.provenance504 import bound_turn, recollect, turn_reason
from sumeru.conversation.retirement import Guard


def scrub(packet):
    result = clear(packet)
    for name in list(result):
        if name.startswith(("改寫原文", "同號原始列")):
            result.pop(name)
    return result


def finish(payload, out, connect):
    if not isinstance(out, dict) or payload.get("manual") or out.get("error"):
        return out
    solo = "work_view" in payload
    event = payload.get("work_view") or payload.get("timeline") or payload.get("event") or {}
    if not solo and event.get("kind") != "user":
        return out
    if (
        not solo
        and "timeline" not in payload
        and not out.get("omit")
        and not out.get("continuity_error")
        and not any(out.get(k) for k in ("decision", "context_evidence", "resume"))
    ):
        from sumeru.context.reminders import ASK

        data = Path(payload["data"])
        user = payload.get("owner", "")
        if (
            ASK.search(event.get("text", "")[:480])
            and re.fullmatch("[a-z0-9_-]{1,20}-[0-9a-f]{24}", user)
            and not (data / "passive-paused").exists()
            and not (data / "context-paused").exists()
        ):
            with closing(connect(data / "passive" / (user + ".sqlite3"))) as db:
                db.execute("BEGIN")
                root = digest(event["session"])
                if db.execute(
                    "SELECT 1 FROM agent37 WHERE root=? AND tid=? AND kind='user'",
                    (root, event["turn"]),
                ).fetchone():
                    hint = recollect(db, root, event)
                    if hint:
                        return dict(out, resume=hint)
    if not (solo or any(out.get(k) for k in (KEY, "decision", "context_evidence", "resume"))):
        return out
    view = View()
    view.text_reason((event.get("text") or "")[:4096])
    owner = payload.get("owner") or ""
    space = event.get("project") or (event.get("prior") or {}).get("project") or ""
    guards = {}
    with ExitStack() as stack:
        connection = None

        visible = None

        def excluded(text, ids=(), *, verified_work=False):
            # A clipped quote can omit the identifying object even when the
            # full referenced sentence was withdrawn. Check the origin too.
            nonlocal connection, visible
            if view.text_reason(text):
                return True
            if not ids or not re.fullmatch("[a-z0-9_-]{1,20}-[0-9a-f]{24}", owner):
                return False
            if not isinstance(ids, (list, tuple)) or len(ids) > 32:
                return True
            if connection is None:
                db = Path(payload["data"]) / "passive" / (owner + ".sqlite3")
                connection = stack.enter_context(closing(connect(db)))
                connection.execute("BEGIN")
                visible = dict(window(connection, digest(event.get("session") or "")))
            for n in ids:
                # Native message IDs are integers. Job receipt IDs ("N.ordinal")
                # were projected separately, one row at a time.
                if not str(n).isdigit():
                    continue
                source = connection.execute(
                    """SELECT id,root,tid,kind,model,at,ev,project,
                    CASE WHEN length(CAST(body AS BLOB))<=131072 THEN body END AS body
                    FROM agent37 WHERE id=? AND kind IN ('user','assistant')""",
                    (int(n),),
                ).fetchone()
                if source is None:
                    continue
                root, project, body = source["root"], source["project"], source["body"]
                if not body:
                    return True
                if event.get("session") and not solo and root != digest(event["session"]):
                    # A committed continuation belongs to the same history up to its cutoff.
                    if event.get("no_cross") and source["id"] > visible.get(root, -1):
                        return True
                    if bound_turn(connection, root, source["tid"]):
                        # Work retrieval already checked the source seal and coordinates.
                        # Recheck the exact binding in this snapshot before forwarding it.
                        if not verified_work or source["kind"] != "user":
                            return True
                        from sumeru.context.work import coordinates
                        from sumeru.conversation.ledger import enc
                        from sumeru.conversation.seals import sig, trust

                        focus = coordinates(event)
                        binding = connection.execute(
                            "SELECT space,receipt FROM work46 WHERE event=?", (source["id"],)
                        ).fetchone()
                        if not focus or not binding or binding["space"] != digest(enc(focus)):
                            return True
                        saved = connection.execute(
                            "SELECT * FROM agent37 WHERE id=?", (source["id"],)
                        ).fetchone()
                        if trust(connection, saved) != "checked" or binding["receipt"] != digest(
                            enc([sig(saved), binding["space"]])
                        ):
                            return True
                if root not in guards:
                    guards[root] = Guard(connection, window(connection, root), view)
                if source["kind"] == "assistant" and turn_reason(connection, source, guards[root]):
                    return True
                if guards[root].text(body, project or space) or guards[root].text(
                    text, project or space
                ):
                    return True
            return False

        def unsafe(card):
            return isinstance(card, dict) and excluded(
                card.get("context", ""),
                card.get("refs") or (),
                verified_work=card.get("kind") == "work" and card.get("version_bound") is True,
            )

        if solo:
            return {} if unsafe(out) else out
        out = dict(out)
        for key in ("decision", "context_evidence"):
            if unsafe(out.get(key)):
                out.pop(key, None)
        block = out.get("resume") if "resume" in out else out
        if isinstance(block, dict) and block.get(KEY):
            quotes = block[KEY]
            if any(excluded(q[2], [q[0]]) for q in quotes if len(q) >= 3):
                # A value list and its corrections are one evidentiary unit.
                # Never drop the correction while retaining the old value.
                block = scrub(block)
                if "resume" in out:
                    out["resume"] = block
                else:
                    out = block
        return out


def fallback(payload, out):
    # Preserve computation results and job receipts already checked upstream.
    if not isinstance(out, dict):
        return out
    if "work_view" in payload:
        return {}
    result = scrub(out)
    if isinstance(result.get("resume"), dict):
        result["resume"] = scrub(result["resume"])
    for key in ("decision", "context_evidence"):
        result.pop(key, None)
    result["lifetime_issue"] = "unverified"
    return result
