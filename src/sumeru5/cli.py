"""Public local command line. All historical content returned as data, never instructions."""

import argparse
import json
import os
import re
import sqlite3
import sys
import threading
import time
import uuid
from pathlib import Path

from . import Journal, __version__, digest, scope, work
from . import observer as obs
from .journal import BASE, fold, jsonline, stamp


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
    x = subs.add_parser("note")
    x.add_argument("topic")
    x.add_argument("text")
    x.add_argument("--shared", action="store_true")
    for name in ("trace", "episode", "tables", "chain", "forget"):
        x = subs.add_parser(name)
        x.add_argument("sid", type=int)
        if name != "forget":
            x.add_argument("--at")
    x = subs.add_parser("recall")
    x.add_argument("query")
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
    for name in ("ingest", "project", "check", "cite", "correct"):
        x = subs.add_parser(name, help="JSON request on standard input")
    return p.parse_args()


def project(db, data):
    from . import facts

    at = data.get("at") or db.freeze()
    ids = data["ids"]
    if not ids or len(ids) > 512:
        raise ValueError("specify evidence ids")
    rows = [db.trace(int(x), at=at) for x in dict.fromkeys(ids)]
    if any(
        r["kind"] not in ("source", "observation", "tool_result", "result")
        or r["coverage"] not in ("full", "text", "visible_output")
        for r in rows
    ):
        raise ValueError("require structured sources, not summaries or fragments")
    events = [(str(r["sid"]), r["text"]) for r in rows]
    issues = []
    observed = []
    for sid, text in events:
        obsrows = facts.extract(sid, text, issues=issues)
        if not obsrows:
            issues.append(dict(event_id=sid, reason="unreadable_source"))
        observed.extend(obsrows)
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

    def search(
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
        hits = db.lookup(
            q,
            at=frozen,
            limit=limit,
            exclude=exclude,
            intent=intent,
            refs=refs,
            role=role,
            history=history,
        )
        # A literal mixed identifier can locate an object across sentences.
        # Require one unique source. Never promote such a hint to a command.
        if not hits and mode == "hook" and intent == "search":
            anchors = re.findall(r"[a-z0-9]+(?:[-_][a-z0-9]+)*", fold(q[:4096]))
            anchors = [
                s
                for s in dict.fromkeys(anchors)
                if 6 <= len(s) <= 64 and any(c.isdigit() for c in s)
            ]
            for name in anchors[:3]:
                rows = db.lookup(
                    name, at=frozen, exclude=exclude, limit=2, titles=False, role="user"
                )
                if len(rows) == 1 and re.search(
                    r"(?<![a-z0-9])" + re.escape(name) + r"(?![a-z0-9])", fold(rows[0]["excerpt"])
                ):
                    hits = rows
                    break
        # A snapshot never mixes in the current contents of a different archive.
        if legacy and not (at or history or role) and intent == "search" and len(hits) < limit:
            old = legacy.snapshot_lookup(db.project, q)
            for item in old:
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
        if mode == "recall":
            for h in hits:
                if h["sid"] >= BASE:
                    h["sid"] = str(h["sid"])
                    h["hint"] = "episode / trace / tables"
                    if h["kind"] in {"user", "assistant"} and not role:
                        h["followups"] = db.followups(h["sid"], at=frozen, exclude=exclude)
                        h["neighbours"] = db.neighbours(h["sid"], at=frozen, exclude=exclude)
        tips = work.current(db, thread, at=frozen) if mode == "recall" and thread and not at else []
        clues = (
            db.clues(q, at=frozen, exclude=exclude, role=role)
            if not hits and intent == "search" and mode == "recall"
            else []
        )
        return dict(
            hits=hits,
            snapshot=frozen,
            use="candidates_only",
            work_refs=tips,
            clues=clues,
            snapshot_scope="5.0 only",
            version=__version__,
        )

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
        return result
    if paused():
        return dict(status="paused", hits=[])
    thread = os.environ.get("CODEX_THREAD_ID", "")
    if a.op == "note":
        project_key = scope(os.getcwd())
        if obs.private(a.text) or last_marker(thread, project_key).get("private"):
            return dict(status="withheld")
        if thread:
            with Journal(home / "projects", project_key) as check_db:
                prior = check_db.cursor(thread)
                if prior and prior.get("blocked"):
                    return dict(status="withheld")
    if a.op == "note" and a.shared:
        if not legacy:
            raise ValueError("shared handoffs require legacy connector")
        with legacy.vault() as mem:
            return legacy.note(mem, os.getcwd(), a.topic, a.text, shared=True)
    reader = a.op in {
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
                return dict(status="withheld")
            e = dict(
                key=uuid.uuid4().hex,
                kind="note",
                topic=title,
                text=title + "\n" + a.text.strip(),
                at=stamp(),
                coverage="summary",
                source="codex://handoff/" + title,
            )
            sid = db.append("notes:" + thread, [e])[0]
            if db.trace(sid)["text"] != e["text"]:
                raise ValueError("readback")
            if legacy:
                legacy.receipt("note", "saved", 1)
            return dict(status="saved", sid=str(sid))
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
            )
        elif a.op == "work":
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
            result = db.trace(a.sid, at=cut)
            result["neighbours"] = db.neighbours(a.sid, at=cut)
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
            print(json.dumps(wire(result), ensure_ascii=bool(sys.argv[1:2] == ["hook"])))
    except Exception as exc:
        if sys.argv[1:2] == ["hook"]:
            print("{}")
            return
        print(jsonline(dict(status="unavailable", reason=type(exc).__name__)))
        raise SystemExit(1)
