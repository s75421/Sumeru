"""Hermes sends local JSON requests to the standalone worker. No model calls."""

import json
import os
import re
import sys
from contextlib import closing
from pathlib import Path

from sumeru.context.selection import refine
from sumeru.context.tables import KEY, clear
from sumeru.conversation import events
from sumeru.conversation.ledger import active_row, db, digest, enc, window
from sumeru.conversation.seals import stamp, trust
from sumeru.operations import compute


def main(r):
    out = _dispatch(r)
    if not isinstance(out, dict):
        return out
    from sumeru.conversation import counterevidence, delivery503, notices

    profile = os.environ.get("SUMERU_HERMES_PROFILE")
    event = r.get("timeline") or r.get("event") or {}
    if profile and r.get("data") and event.get("kind") == "user":
        try:
            home = Path(profile)
            if home.is_absolute():
                link = json.loads((home / "sumeru-link.json").read_bytes())
                if (
                    link.get("schema") == 1
                    and Path(link["home"]).is_absolute()
                    and (Path(link["home"]) / "standalone/memory3").resolve()
                    == Path(r["data"]).resolve()
                ):
                    out = counterevidence.attach(r, out, home, notices.read)
        except Exception as exc:
            # Never repeat the original write when a secondary lookup fails.
            out["evidence_issue"] = type(exc).__name__
    try:
        return delivery503.finish(r, out, counterevidence.connect)
    except Exception:
        return delivery503.fallback(r, out)


def _dispatch(r):
    if "observe_use" in r:
        from sumeru.context.feedback import review

        return review(Path(r["data"]), r.get("owner") or "", r["observe_use"])
    if "inspect_delivery" in r:
        from sumeru.context.delivery import inspect_delivery

        return inspect_delivery(**r["inspect_delivery"])
    if "concept" in r:
        return compute(r["concept"])
    data = Path(r["data"])
    e = r.get("timeline") or r.get("event") or {}
    user = r.get("owner") or ""
    if "work_view" in r:
        from sumeru.context.work import lookup_only

        if not re.fullmatch("[a-z0-9_-]{1,20}-[0-9a-f]{24}", user) or not r["work_view"].get(
            "focus"
        ):
            return {}
        return lookup_only(data / "passive" / (user + ".sqlite3"), data, r["work_view"]) or {}
    if (
        e.get("kind") not in ("user", "assistant")
        or not e.get("session")
        or not re.fullmatch("[a-z0-9_-]{1,20}-[0-9a-f]{24}", user)
    ):
        return events.dispatch(r)
    prior = 0
    path = data / "passive" / (user + ".sqlite3")
    if path.is_file():
        with closing(db(path)) as first:
            if first.execute("select 1 from sqlite_master where name='agent37'").fetchone():
                prior = first.execute("select coalesce(max(id),0) from agent37").fetchone()[0]
    out = events.dispatch(r)
    manual = r.get("manual", False)
    if out.get("omit"):
        # A file instruction can decline capture without declining evidence.
        # No session mapping, raw, receipt, usage, index or cache write here.
        if e["kind"] == "user" and not manual and not r.get("timeline"):
            from sumeru.context.work import lookup_only

            packet = lookup_only(path, data, e)
            if packet:
                out["decision"] = packet
        return out
    if (data / "passive-paused").exists() and not manual:
        return out
    raw = data / "passive" / (user + ".sqlite3")
    paths = data / "compression37.sqlite3"
    if not raw.is_file() or not paths.is_file():
        if e["kind"] == "user" and (KEY in out or "resume" in out or out.get("接續編號")):
            return {"狀態": "找不到可核對的原件。"}
        return out
    try:
        with closing(db(paths)) as aux:
            pair = aux.execute(
                "select root,epoch from path where sid=?", (digest(e["session"]),)
            ).fetchone()
        if not pair:
            raise ValueError("session unmapped")
        root, epoch = pair
        with closing(db(raw)) as c, c:
            c.execute("BEGIN" if manual else "BEGIN IMMEDIATE")
            if manual and e.get("number"):
                if not out.get("接續編號"):
                    return out
                row = c.execute("select * from agent37 where id=?", (out["接續編號"],)).fetchone()
                if (
                    not row
                    or not active_row(c, row)
                    or not any(row["root"] == key and row["id"] <= n for key, n in window(c, root))
                ):
                    return {"狀態": "找不到可見原件"}
                if trust(c, row) == "damaged":
                    return {"狀態": "原件校驗不符，無法確認"}
                out["收錄校驗"] = trust(c, row)
                return out
            if not manual:
                text = e["text"] if e["kind"] == "user" else e["body"].get("text")
                stamp(c, root, e["turn"], e["kind"], text, prior)
                if e["kind"] == "user" and not r.get("timeline") and not e.get("no_cross"):
                    from sumeru.context.reminders import index

                    index(c, root, e["turn"], text, prior)
                    from sumeru.context.work import link

                    link(c, root, e, prior)
            if e["kind"] != "user" or ((data / "context-paused").exists() and not manual):
                return out
            if manual:
                for i, *_ in out.get(KEY, []):
                    row = c.execute("select * from agent37 where id=?", (i,)).fetchone()
                    if not row or trust(c, row) == "damaged":
                        return clear(out, "原件校驗不符，無法確認。")
                return out
            if not r.get("timeline") and not e.get("omit") and not out.get("continuity_error"):
                from sumeru.context.decision import plan

                # Do not replace a native tool receipt (or an unresolved choice)
                # with an earlier request. Never infer completion from old status.
                from sumeru.context.focus import receipt
                from sumeru.conversation.jobs import PROGRESS

                packet = receipt(out.get("resume"))
                if packet and PROGRESS.search(e["text"]):
                    out.pop("context_evidence", None)
                    out["resume"] = packet
                    return out
                decision = plan(c, root, dict(e, after_compaction=bool(epoch)))
                if decision is not None:
                    c.execute(
                        "CREATE TABLE IF NOT EXISTS choice42(root TEXT, tid TEXT, report TEXT, PRIMARY KEY(root,tid))"
                    )
                    audit = {
                        k: v
                        for k, v in decision.items()
                        if k not in ("context", "contract", "reading")
                    }
                    c.execute(
                        "INSERT OR REPLACE INTO choice42 VALUES(?,?,?)",
                        (root, e["turn"], enc(audit)),
                    )
                    c.execute(
                        "INSERT OR REPLACE INTO seen37 VALUES(?,?,?,?)",
                        (root, e["turn"], epoch, enc([n for n in decision.get("refs", []) if n])),
                    )
                    out.pop("resume", None)
                    out.pop("context_evidence", None)
                    out["decision"] = decision
                    return out
            direct = bool(r.get("timeline"))
            ctx = out if direct else out.get("resume", {})
            if not epoch and not e.get("long") and not ctx and len(window(c, root)) == 1:
                return out
            newer = refine(c, root, epoch, e, ctx)
            if newer != ctx:
                refs = [i for i, *_ in newer.get(KEY, [])] + [
                    j.get("event_id") for j in newer.get("過去工單", [])
                ]
                c.execute(
                    "INSERT OR REPLACE INTO seen37 VALUES(?,?,?,?)",
                    (root, e["turn"], epoch, enc(list(dict.fromkeys(refs)))),
                )
                if direct:
                    return newer
                if newer:
                    out["resume"] = newer
                else:
                    out.pop("resume", None)
    except Exception as err:
        if manual:
            return dict(狀態="無法核對接續原件", error=type(err).__name__)
        out.pop("resume", None)
        out = clear(out)
        out["continuity_error"] = type(err).__name__
    return out


def respond(line):
    try:
        out = main(json.loads(line))
    except Exception as exc:
        out = dict(status="操作未完成，不能判定有無資料", error=type(exc).__name__, evidence=[])
    print(json.dumps(out, ensure_ascii=False, separators=(",", ":")), flush=True)


if __name__ == "__main__":
    if "--pipe" in sys.argv:
        for line in sys.stdin:
            respond(line)
    else:
        respond(sys.stdin.read())
