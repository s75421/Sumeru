"""Public local command line. All historical content returned as data, never instructions."""

import argparse
import json
import os
import sqlite3
import sys
import threading
import time
import uuid
from pathlib import Path

from . import Journal, __version__, digest, scope, work
from . import observer as obs
from .journal import BASE, BINDINGS, fold, jsonline, stamp
from .life503 import MAX_FILES


def wire(x, key=""):
    if (
        type(x) is int
        and key in ("ids", "sid", "event_id", "supersedes", "ref", "refs", "event", "response")
        and x >= BASE
    ):
        return str(x)
    if isinstance(x, dict):
        return {k: wire(v, k) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [wire(v, key) for v in x]
    return x


def parse():
    p = argparse.ArgumentParser(prog="Sumeru")
    subs = p.add_subparsers(dest="op", required=True)
    for name in (
        "status",
        "pause",
        "resume",
        "hook",
        "freeze",
        "rebuild",
        "observe",
        "stats",
        "export",
    ):
        x = subs.add_parser(name)
        if name == "export":
            x.add_argument("--at")
    for name in ("health", "facets", "maintain"):
        subs.add_parser(name)
    x = subs.add_parser("catalog")
    for key in ("role", "origin", "context", "form", "state", "evidence", "kind", "at", "before"):
        x.add_argument("--" + key)
    x.add_argument("--history", action="store_true")
    x.add_argument("--limit", type=int, default=10)
    x = subs.add_parser("note")
    x.add_argument("topic")
    x.add_argument("text")
    x.add_argument("--shared", action="store_true")
    x.add_argument(
        "--lesson",
        action="store_true",
        help="Independent engineering reference, never a continuation target",
    )
    x.add_argument("--expires-at", help="ISO-8601 with explicit time zone")
    x.add_argument(
        "--depends-on", action="append", default=[], help="Required local evidence ID, up to 8"
    )
    x = subs.add_parser(
        "metabolism", help="Bounded, non-mutating inspection of this project's recent entries"
    )
    x.add_argument("--limit", type=int, default=64)
    x.add_argument("--at")
    x.add_argument("--before")
    for name in ("trace", "episode", "tables", "chain", "forget"):
        x = subs.add_parser(name)
        x.add_argument("sid", type=int)
        if name != "forget":
            x.add_argument("--at")
    x = subs.add_parser("recall")
    x.add_argument("query")
    for k in BINDINGS:
        x.add_argument("--" + k, help="Require exact recorded " + k + " on each hit")
    x.add_argument(
        "--intent",
        default="search",
        choices=("search", "continue", "no_recall", "no_store", "skip", "edit", "unrelated"),
    )
    x.add_argument("--role")
    x.add_argument("--ref", action="append", type=int, default=[])
    x.add_argument("--at")
    x.add_argument("--history", action="store_true")
    x.add_argument("--limit", type=int, default=3)
    x = subs.add_parser("related")
    x.add_argument("tool")
    x.add_argument("--at")
    x = subs.add_parser("work")
    x.add_argument("tool")
    x.add_argument("--at")
    x = subs.add_parser(
        "revision", help="Project field registry. One explicit JSON request on stdin."
    )
    x.add_argument("action", choices=("begin", "observe", "get", "impact"))
    x = subs.add_parser(
        "proof", help="Project-local evidence only. Read one JSON object from stdin."
    )
    x.add_argument(
        "action", choices=("read", "audit", "withdraw", "file", "verify", "limits", "blind")
    )
    for name in ("ingest", "project", "check", "cite", "correct"):
        x = subs.add_parser(name, help="JSON request on standard input")
    return p.parse_args()


def project(db, data):
    from . import facts

    at = data.get("at") or db.freeze()
    ids = data["ids"]
    if not ids or len(ids) > 512:
        raise ValueError("specify evidence ids")
    rows = []
    problems = []
    cutoff = db.cutoff(at)
    # Claims must still have usable sources. A historical witness can always
    # be inspected via trace. Do not publish a partial answer as a valid one.
    with db.projection(live=True):
        for x in dict.fromkeys(ids):
            rid = db.local_id(x)
            row = db.db.execute(
                "SELECT * FROM event WHERE id=? AND id<=?", (rid, cutoff)
            ).fetchone()
            if row is None:
                raise LookupError("no such evidence at snapshot")
            reason = db.life_reason(row, cutoff)
            if not reason and db._verified_meta(row).get("life") == "lesson":
                reason = "lesson"
            if reason:
                problems.append(dict(event_id=str(x), reason=reason))
            else:
                rows.append(db._view(row, full=True))
        if problems:
            return dict(
                snapshot=at,
                rows=[],
                markdown="",
                check=dict(ok=False, errors=problems),
                basis="inactive_or_unverified_sources",
                eligible_for_automatic_action=False,
            )
    if any(
        r["kind"] not in ("source", "observation", "tool_result", "result")
        or r["coverage"] not in ("full", "text", "visible_output")
        for r in rows
    ):
        raise ValueError("require structured sources, not summaries or fragments")
    events = [(str(r["sid"]), r["text"]) for r in rows]
    issues = []
    observed = []
    objects = {}
    conflicts = []
    for (sid, text), source in zip(events, rows):
        obsrows = facts.extract(sid, text, issues=issues)
        if not obsrows:
            issues.append(dict(event_id=sid, reason="unreadable_source"))
        for fact in obsrows:
            # A receipt may contain several runs if the enclosing event is
            # unbound. Never override an explicit event binding with prose.
            mismatch = [
                k for k in ("scope", "version", "run") if source.get(k) and source[k] != fact[k]
            ]
            if mismatch:
                conflicts.append(
                    dict(event_id=sid, reason="source_binding_mismatch", fields=mismatch)
                )
                break
            key = tuple(fact[k] for k in facts.KEY)
            obj = source.get("object")
            if obj and objects.setdefault(key, obj) != obj:
                conflicts.append(dict(event_id=sid, reason="ambiguous_objects"))
                break
        observed.extend(obsrows)
    if conflicts:
        return dict(
            snapshot=at,
            rows=[],
            markdown="",
            check=dict(ok=False, errors=conflicts),
            basis="ambiguous_source_bindings",
            eligible_for_automatic_action=False,
        )
    requests = data.get("requests")
    resolved = facts.resolve(observed, requests)
    claims = data.get("claims", resolved)
    verification = facts.verify_sources(events, claims, requests)
    if issues:
        verification = {"ok": False, "errors": issues}
    return dict(
        snapshot=at,
        rows=resolved,
        check=verification,
        markdown=facts.render(resolved),
        basis="selected_sources_only",
    )


def execute(db, op, data):
    if op == "ingest":
        if "session" not in data or not isinstance(data.get("events"), list):
            raise ValueError("session and events required")
        # Caller-controlled event namespace cannot collide with the observer cursor.
        for item in data["events"]:
            if item.get("supersedes"):
                item["supersedes"] = int(item["supersedes"])
        return dict(
            ids=db.append("import:" + data["session"], data["events"]), snapshot=db.freeze()
        )
    if op == "check" and (not data.get("claims") or not data.get("requests")):
        raise ValueError("claims and requests required")
    return project(db, data)


def main(script, legacy=None):
    script = Path(script).resolve()
    base = script.parent
    home = base / "data5"
    sessions = Path.home() / ".codex/sessions"
    paused_path = base / "paused"

    def paused():
        return paused_path.exists() or bool(legacy and legacy.state() == "paused")

    def start():
        if legacy and not paused():
            try:
                obs.ensure_running(home, script)
            except OSError:
                pass

    def marker_file(thread):
        return home / "turns" / (digest(thread) + ".json")

    def last_marker(thread, project):
        if not thread:
            return {}
        try:
            mark = obs.load(marker_file(thread))
            if mark["project"] == project:
                return mark
        except (OSError, KeyError, ValueError):
            pass
        return {}

    def search(db, *args, **kw):
        with db.projection(live=not kw.get("at") and not kw.get("history")):
            return projected_search(db, *args, **kw)

    def projected_search(
        db,
        q,
        *,
        at,
        thread,
        mode="recall",
        fixed=None,
        current_turn=None,
        intent="search",
        refs=(),
        role=None,
        history=False,
        limit=3,
        bindings=None,
    ):
        if intent not in ("search", "continue") or obs.private(q):
            return dict(hits=[], use="withheld")
        if intent == "continue" and len(set(refs)) != 1:
            return dict(hits=[], use="clarify")
        mark = last_marker(thread, db.project) if mode == "recall" and not at else {}
        if mark.get("private"):
            return dict(hits=[], use="withheld")
        frozen = fixed or at or mark.get("snapshot") or db.freeze()
        # Do not return the caller's own question or draft from this live turn.
        exclude = None
        if not at and thread:
            turn = current_turn or mark.get("exclude")
            if turn:
                exclude = (thread, turn)
            elif not mark and mode == "recall":
                exclude = db.recent_turn(thread)
        partial = []
        # Prioritize an exact subject before the bounded probe budget is spent on old candidates.
        if not history:
            db.life.text_reason(q[:4096])
        # A structured lookup never broadens into unbound neighbours, live
        # work hints, a different evidence store, or the legacy connector.
        enrich = intent == "search" and not history and not bindings
        if enrich:
            from .assist import retrieve

            hits, partial, shadow = retrieve(
                db,
                q,
                thread=None if at else thread,
                at=frozen,
                exclude=exclude,
                quick=mode == "hook",
                role=role,
                limit=limit,
            )
        else:
            hits = db.lookup(
                q,
                at=frozen,
                limit=limit,
                exclude=exclude,
                intent=intent,
                refs=refs,
                role=role,
                history=history,
                bindings=bindings,
            )
        # A literal mixed identifier can locate an object across sentences.
        # Require one unique source. Never promote such a hint to a command.
        if not hits and mode == "hook" and intent == "search":
            from .discovery import compatible, identifiers

            codes = identifiers(q[:4096])
            anchors = sorted(codes)
            anchors = [
                s
                for s in dict.fromkeys(anchors)
                if 6 <= len(s) <= 64 and any(c.isdigit() for c in s) and any(c.isalpha() for c in s)
            ]
            for name in anchors[:3]:
                rows = db.lookup(
                    name,
                    at=frozen,
                    exclude=exclude,
                    limit=2,
                    titles=False,
                    role="user",
                    max_scan=96,
                )
                if (
                    len(rows) == 1
                    and rows[0]["coverage"] not in ("summary", "metadata", "gap")
                    and compatible(codes, fold(rows[0]["excerpt"]))
                ):
                    hits = rows
                    break
        # A snapshot never mixes in the current contents of a different archive.
        if (
            legacy
            and not (at or history or role or bindings)
            and intent == "search"
            and len(hits) < limit
        ):
            old = legacy.snapshot_lookup(db.project, q)
            for item in old:
                if db._screen(item.get("excerpt")) or db._screen(item.get("topic")):
                    continue
                if any(
                    h["kind"] == "note" and fold(h["topic"]) == fold(item["topic"]) for h in hits
                ):
                    continue
                if (
                    item.get("area") != "shared"
                    and db.db.execute(
                        "SELECT 1 FROM event WHERE topic=? AND kind='note' LIMIT 1",
                        (fold(item["topic"]),),
                    ).fetchone()
                ):
                    continue
                item.update(kind="note", origin="4.7", evidence="historical")
                hits.append(item)
                if len(hits) >= limit:
                    break
        evidence = []
        clues = []
        tips = []
        if mode == "recall":
            from . import catalog

            known = {str(h["sid"]) for h in hits}
            ambiguous = enrich and len(fold(q)) <= 2 and len({h.get("session") for h in hits}) > 1
            if enrich and not role and exclude and hits and work.relevant(db, exclude, q):
                tips = work.aligned(
                    db,
                    [
                        h
                        for h in hits[:3]
                        if h["sid"] >= BASE
                        and h["kind"]
                        in ("user", "assistant", "tool", "tool_call", "result", "tool_result")
                    ],
                    exclude,
                    db.cutoff(frozen),
                    refs=True,
                )
                if len(tips) > 1 or any(h.get("other_matching_records") for h in hits):
                    for tip in tips:
                        tip["alternatives_present"] = True
            hits = [
                catalog.describe(db, h, at=frozen)
                if h["sid"] >= BASE
                else dict(h, guide="歷史交接摘要。請另查原件。")
                for h in hits
            ]
            for h in hits:
                if h["sid"] >= BASE:
                    h["sid"] = str(h["sid"])
                    h["hint"] = "episode / trace / tables"
                    if (
                        h["kind"] in {"user", "assistant"}
                        and not role
                        and not bindings
                        and h["coverage"] not in ("summary", "metadata", "gap")
                    ):
                        following = db.followups(h["sid"], at=frozen, exclude=exclude)
                        h["followups"] = []
                        for f in following:
                            if enrich and (
                                str(f["sid"]) in known
                                or (
                                    f["kind"] == "assistant"
                                    and f["truncated"]
                                    and len(following) > 1
                                    and any(x["kind"] == "user" for x in following)
                                )
                            ):
                                continue
                            if ambiguous and db.trace(f["sid"], at=frozen)["turn"] != h["turn"]:
                                continue
                            if enrich and not f["truncated"]:
                                known.add(str(f["sid"]))
                            h["followups"].append(f)
                        h["neighbours"] = db.neighbours(h["sid"], at=frozen, exclude=exclude)
            if enrich:
                from .assist import prepare

                clues, evidence = prepare(
                    db, hits, partial, shadow, q, at=frozen, exclude=exclude, role=role, limit=limit
                )
                known.update(str(f["sid"]) for f in evidence if not f["truncated"])
                for tip in tips:
                    if str(tip["response"]) in known:
                        for k in ("sid", "kind", "excerpt", "chars", "truncated"):
                            tip.pop(k)
        if not hits and not clues and enrich and mode == "recall" and not fold(q).isascii():
            clues = db.clues(q, at=frozen, exclude=exclude, role=role, limit=min(limit, 3))
        if (
            not (hits or clues or role or at)
            and enrich
            and mode == "recall"
            and exclude
            and limit <= 3
        ):
            tips = work.live_reference(db, exclude, db.cutoff(frozen), q)
        packet = dict(
            hits=hits,
            snapshot=frozen,
            use="candidates_only",
            work_refs=tips,
            clues=clues,
            evidence=evidence,
            scope_of_evidence="verbatim_only; proximity_does_not_establish_motive_or_correction",
            snapshot_scope="5.0 only",
            version=__version__,
        )
        if bindings:
            packet["matched_bindings"] = list(bindings)
        if at and intent == "search":
            packet["history_only"] = True
        if (
            mode == "recall"
            and not (role or at or history or refs or bindings)
            and intent == "search"
        ):
            try:
                from .proof_local import recall as verified_fields

                note = verified_fields(home, db.project, q)
                if note:
                    packet["field_evidence"] = note
            except Exception:
                packet["field_evidence_unavailable"] = True
        if getattr(db, "life_partial", False) or db.life.probes >= MAX_FILES:
            packet["life_partial"] = True
        if history:
            packet["history_only"] = True
        if any(h.get("life") == "lesson" for h in hits):
            packet["lesson_scope"] = "工程經驗供核對，不能視為待辦、現況或續作授權。"
        return packet

    if len(sys.argv) > 1 and sys.argv[1] == "hook":
        timer = threading.Timer(1.65, lambda: os._exit(0))
        timer.daemon = True
        timer.start()
        try:
            if paused():
                return {}
            raw = sys.stdin.buffer.read(1048577)
            if len(raw) > 1048576:
                return {}
            event = json.loads(raw)
            if event.get("hook_event_name") != "UserPromptSubmit":
                return {}
            start()
            cwd = event["cwd"]
            prompt = event["prompt"]
            session = event.get("session_id") or os.environ.get("CODEX_THREAD_ID")

            # Auto stage only suggests ids. Implicit context & disambiguation need an explicit selection.
            def read_marker(db):
                frozen = db.freeze()
                turn = event.get("turn_id")
                if session:
                    if not turn:
                        current = db.recent_turn(session)
                        if (
                            current
                            and db.db.execute(
                                "SELECT 1 FROM event WHERE session=? AND turn=? AND kind='user' AND sha=? LIMIT 1",
                                (*current, digest(prompt)),
                            ).fetchone()
                        ):
                            turn = current[1]
                        elif not current:
                            # A completed cursor may lead the hook by one write. A recent identical
                            # tail is ambiguous, so do not use it as its own independent support.
                            state = db.cursor(session)
                            if state and state["reader"].get("completed"):
                                last = db.db.execute(
                                    """SELECT turn,kind,sha,seen FROM event INDEXED BY stream
                                    WHERE session=? AND id<=? ORDER BY id DESC LIMIT 1""",
                                    (session, db.cutoff(frozen)),
                                ).fetchone()
                                if (
                                    last
                                    and last["kind"] == "user"
                                    and last["turn"]
                                    and last["sha"] == digest(prompt)
                                    and 0 <= time.time_ns() // 1000 - last["seen"] <= 10_000_000
                                ):
                                    turn = last["turn"]
                    obs.save(
                        marker_file(session),
                        dict(
                            snapshot=frozen,
                            project=db.project,
                            private=obs.private(prompt),
                            exclude=turn,
                        ),
                    )
                return search(
                    db,
                    prompt,
                    at=None,
                    thread=session,
                    mode="hook",
                    fixed=frozen,
                    current_turn=turn,
                )["hits"]

            for attempt in range(3):
                try:
                    key = scope(cwd)
                    existing = (home / "projects" / (digest(key) + ".sqlite3")).exists()
                    with Journal(home / "projects", key, timeout=0.20, reader=existing) as db:
                        found = read_marker(db)
                    break
                except (sqlite3.OperationalError, PermissionError, KeyError):
                    if attempt == 2:
                        raise
                    time.sleep(0.035 * (attempt + 1))
            if legacy:
                legacy.receipt("hook", "ok", len(found))
            marker = "SUMERU_CHECKED " + (",".join(str(x["sid"]) for x in found) or "0")
            if not obs.private(prompt) and not paused():
                try:
                    from .proof_local import recall as verified_fields

                    note = verified_fields(home, key, prompt)
                    if note:
                        marker += "\nSUMERU_FIELD_EVIDENCE " + jsonline(note)
                except Exception:
                    pass
            return dict(
                hookSpecificOutput=dict(hookEventName="UserPromptSubmit", additionalContext=marker)
            )
        except Exception as err:
            if legacy:
                legacy.receipt("hook", "unavailable", 0)
                try:
                    obs.save(
                        home / "hook-error.json",
                        dict(
                            at=stamp(),
                            kind=type(err).__name__,
                            sqlite=getattr(err, "sqlite_errorname", ""),
                            os_error=getattr(err, "winerror", None),
                        ),
                    )
                except OSError:
                    pass
            return {}
        finally:
            timer.cancel()

    a = parse()
    if a.op == "observe":
        if not legacy:
            raise ValueError("observer requires local enrollment")
        obs.supervise(home, sessions, paused)
        return
    if a.op == "pause":
        paused_path.touch()
        return dict(status="paused", version=__version__)
    if a.op == "resume":
        if paused_path.exists():
            if legacy and obs.key_path(home).exists():
                obs.enable(home, sessions)
                (home / "held").unlink(missing_ok=True)
            paused_path.unlink()
        start()
        return dict(status="paused" if paused() else "ready", version=__version__)
    start()
    if a.op == "status":
        result = dict(
            status="paused" if paused() else "ready",
            version=__version__,
            enabled=obs.key_path(home).exists(),
            project=scope(os.getcwd()),
            runtime=sys.executable,
        )
        if result["enabled"]:
            result["since"] = obs.load(obs.key_path(home))["since"]
            if (home / "observer.json").exists():
                result["observer"] = obs.load(home / "observer.json")
        result["maintenance_enabled"] = (home / "maintenance-config.json").is_file() and not (
            home / "maintenance-off"
        ).exists()
        return result
    if paused():
        return dict(status="paused", hits=[])
    thread = os.environ.get("CODEX_THREAD_ID", "")
    if a.op == "revision":
        from .ports505 import client
        from .revision505 import Ledger, unpack

        project_key = scope(os.getcwd())

        def hidden():
            if paused() or last_marker(thread, project_key).get("private"):
                return True
            if thread:
                with Journal(home / "projects", project_key, reader=True, timeout=0.055) as guard:
                    state = guard.cursor(thread)
                    if state and state.get("blocked"):
                        return True
            return False

        if hidden():
            return dict(status="withheld")
        data = unpack(sys.stdin.buffer.read(16385))
        if (
            isinstance(data, dict)
            and isinstance(data.get("value"), str)
            and obs.private(data["value"])
        ):
            return dict(status="withheld")
        result = client(Ledger(home, project_key, hidden), a.action, data)
        return dict(status="withheld") if hidden() else result
    if a.op == "proof":
        from .proof_bank import Bank, decode
        from .proof_local import dispatch

        project_key = scope(os.getcwd())
        raw = sys.stdin.buffer.read(16385)
        if len(raw) > 16384 or last_marker(thread, project_key).get("private"):
            return dict(status="withheld")
        data = decode(raw)
        if obs.private(jsonline(data)) or paused():
            return dict(status="withheld")
        return dict(status="ok", **dispatch(Bank(home, project_key), a.action, data, os.getcwd()))
    if a.op == "note":
        project_key = scope(os.getcwd())
        if obs.private(a.text):
            return dict(status="withheld", reason="private_note")
        if last_marker(thread, project_key).get("private"):
            return dict(status="withheld", reason="private_prompt")
        if thread:
            with Journal(home / "projects", project_key) as check_db:
                prior = check_db.cursor(thread)
                if prior and prior.get("blocked"):
                    return dict(status="withheld", reason=obs.blocked_reason(prior))
    if a.op == "note" and a.shared:
        if a.lesson or a.expires_at is not None or a.depends_on:
            raise ValueError("lifetime metadata is project-local")
        if not legacy:
            raise ValueError("shared handoffs require legacy connector")
        with legacy.vault() as mem:
            return legacy.note(mem, os.getcwd(), a.topic, a.text, shared=True)
    if a.op == "facets":
        from .catalog import facets

        return dict(status="ok", schema=1, filters=facets())
    if a.op == "maintain":
        from .maintenance import step

        path = home / "projects" / (digest(scope(os.getcwd())) + ".sqlite3")
        if not path.exists():
            return dict(status="empty")
        opted = legacy and obs.key_path(home).exists()
        return step(
            path,
            home if opted else None,
            sessions if opted else None,
            can_write=lambda: not paused(),
            budget=0.20,
            review=True,
        )
    reader = a.op in {
        "metabolism",
        "catalog",
        "health",
        "freeze",
        "recall",
        "stats",
        "trace",
        "tables",
        "chain",
        "episode",
        "related",
        "check",
        "project",
        "cite",
        "work",
    }
    with Journal(home / "projects", scope(os.getcwd()), reader=reader) as db:
        if a.op == "note":
            title = fold(a.topic)
            if not 2 <= len(title) <= 80 or not a.text.strip() or len(a.text) > 350:
                raise ValueError("title 2..80 and summary 1..350")
            if obs.private(a.text):
                return dict(status="withheld", reason="private_note")
            e = dict(
                key=uuid.uuid4().hex,
                kind="note",
                topic=title,
                text=title + "\n" + a.text.strip(),
                at=stamp(),
                coverage="summary",
                source="codex://handoff/" + title,
            )
            if a.lesson:
                e["life"] = "lesson"
            if a.expires_at is not None:
                e["expires_at"] = a.expires_at
                e.setdefault("life", "temporary")
            if a.depends_on:
                e["depends_on"] = a.depends_on

            # Recheck in the write transaction. A pending observer update may
            # have committed a private turn since the initial CLI validation.
            def allowed():
                if paused() or last_marker(thread, db.project).get("private"):
                    return False
                return not (thread and obs.blocked_reason(db.cursor(thread)))

            try:
                sid = db.append("notes:" + thread, [e], commit_guard=allowed)[0]
            except InterruptedError:
                if paused():
                    return dict(status="paused")
                reason = thread and obs.blocked_reason(db.cursor(thread))
                return dict(status="withheld", reason=reason or "private_prompt")
            if db.trace(sid)["text"] != e["text"]:
                raise ValueError("readback")
            if legacy:
                legacy.receipt("note", "saved", 1)
            return dict(status="saved", sid=str(sid))
        if a.op == "metabolism":
            from .catalog import inspect_page

            return dict(status="ok", **inspect_page(db, at=a.at, before=a.before, limit=a.limit))
        if a.op == "health":
            from .maintenance import health

            return health(db, local=True)
        if a.op == "catalog":
            from .catalog import browse, facets

            # A page cursor freezes visibility, never a permission to recover
            # a withdrawn event or the user's draft from the same live turn.
            live = not a.history and (not a.at or a.before is not None)
            mark = last_marker(thread, db.project) if live or not a.at else {}
            if mark.get("private"):
                return dict(status="withheld", hits=[])
            exclude = (thread, mark["exclude"]) if mark.get("exclude") else None
            filters = {k: getattr(a, k) for k in facets() if getattr(a, k, None)}
            with db.projection(live=live):
                return dict(
                    status="ok",
                    history_only=not live,
                    **browse(
                        db,
                        filters=filters,
                        at=a.at or mark.get("snapshot"),
                        exclude=exclude,
                        before=a.before,
                        limit=a.limit,
                        history=a.history,
                    ),
                )
        if a.op == "recall":
            result = search(
                db,
                a.query,
                at=a.at,
                thread=thread,
                role=a.role,
                history=a.history,
                refs=a.ref,
                limit=a.limit,
                intent=a.intent,
                bindings={k: getattr(a, k) for k in BINDINGS if getattr(a, k) is not None},
            )
        elif a.op == "work":
            with db.projection():
                result = dict(hits=work.interventions(db, a.tool, at=a.at))
        elif a.op == "cite":
            data = json.load(sys.stdin)
            result = work.cite(db, **data)
        elif a.op == "correct":
            data = json.load(sys.stdin)
            result = dict(
                sid=work.decision(
                    db,
                    int(data["sid"]),
                    data["reason"],
                    session="annotations:" + thread,
                    key=data["key"],
                    kind=data.get("kind", "correction"),
                )
            )
        elif a.op in ("ingest", "project", "check"):
            result = execute(db, a.op, json.load(sys.stdin))
        elif a.op == "freeze":
            result = dict(snapshot=db.freeze())
        elif a.op == "stats":
            result = db.stats()
        elif a.op == "rebuild":
            result = db.rebuild()
        elif a.op == "export":
            cut = a.at or db.freeze()
            for obj in db.export(at=cut):
                print(jsonline(wire(obj)))
            return
        elif a.op == "forget":
            result = dict(forgotten=db.forget(a.sid))
        elif a.op == "related":
            result = dict(hits=db.related(a.tool, at=a.at))
        elif a.op == "episode":
            cut = a.at or db.freeze()
            result = dict(
                events=db.episode(a.sid, at=cut),
                neighbours=db.neighbours(a.sid, at=cut),
                adjacent=db.adjacent(a.sid, at=cut),
                basis="adjacent_same_turn",
            )
        elif a.op == "chain":
            result = dict(events=db.call_chain(a.sid, at=a.at))
        elif a.op == "tables":
            from .facts import tables

            row = db.trace(a.sid, at=a.at)
            result = dict(kind=row["kind"], tables=tables(a.sid, row["text"]))
        else:
            cut = a.at or db.freeze()
            from .catalog import describe

            result = describe(db, db.trace(a.sid, at=cut), at=cut)
            result["neighbours"] = db.neighbours(a.sid, at=cut)
            result["adjacent"] = db.adjacent(a.sid, at=cut)
        if a.op in {"chain", "episode", "related"}:
            from .catalog import describe

            field = "hits" if a.op == "related" else "events"
            result[field] = [describe(db, h, at=a.at) for h in result[field]]
        return dict(status="ok", **result) if "status" not in result else result


def run(script, legacy=None):
    try:
        for attempt in range(3):
            try:
                result = main(script, legacy)
                break
            except sqlite3.OperationalError:
                if attempt == 2 or sys.argv[1:2] != ["recall"]:
                    raise
                time.sleep(0.025)
        if result is not None:
            print(
                json.dumps(
                    wire(result),
                    ensure_ascii=bool(sys.argv[1:2] == ["hook"]),
                    separators=(",", ":"),
                )
            )
    except Exception as exc:
        if sys.argv[1:2] == ["hook"]:
            print("{}")
            return
        print(jsonline(dict(status="unavailable", reason=type(exc).__name__)))
        raise SystemExit(1)
