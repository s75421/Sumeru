"""Optional local Hermes journal. Its namespaces and read cutoffs come from the host."""

import argparse
import json
import re
import sys
from pathlib import Path

from sumeru.config import data_home

from . import Journal, digest
from .cli import wire
from .facts import tables
from .observer import private


def root():
    return data_home() / "standalone" / "memory3"


def state(base):
    enabled = (base / "experience5.enabled").is_file()
    paused = any((base / name).exists() for name in ("passive-paused", "context-paused"))
    return {
        "enabled": enabled,
        "paused": paused,
        "status": "paused" if paused else "ok" if enabled else "disabled",
    }


def handle(request):
    base = root()
    if Path(request["data"]).resolve() != base.resolve():
        raise ValueError("unknown data directory")
    current = state(base)
    if current["status"] != "ok":
        return current
    owner, project, session, turn = (request[k] for k in ("owner", "project", "session", "turn"))
    if not (
        re.fullmatch(r"(?:desktop|tui)-[a-f0-9]{24}", owner)
        and re.fullmatch("[a-f0-9]{64}", project)
        and all(isinstance(s, str) and 0 < len(s) <= 256 for s in (session, turn))
    ):
        raise ValueError("invalid host context")
    op = request["op"]
    key = "hermes:" + digest(owner + "|" + project)
    with Journal(base / "experience5", key, reader=op != "append") as db:
        first = db.db.execute(
            "SELECT id FROM event WHERE session=? AND turn=? AND kind='user' ORDER BY id LIMIT 1",
            (session, turn),
        ).fetchone()
        if op == "append":
            (event,) = request["events"]
            kind = event["kind"]
            if (
                event["turn"] != turn
                or kind not in {"user", "assistant", "tool_result"}
                or not re.fullmatch("[a-f0-9]{64}", event["key"])
                or event.keys()
                - {
                    "key",
                    "kind",
                    "turn",
                    "text",
                    "at",
                    "source",
                    "phase",
                    "coverage",
                    "tool",
                    "call",
                    "status",
                }
            ):
                raise ValueError("invalid event")
            if kind == "user" and private(event["text"]):
                return {"status": "withheld"}
            if kind != "user" and not first:
                raise ValueError("missing turn")
            if kind == "tool_result" and (event["text"] or event["coverage"] != "metadata"):
                raise ValueError("metadata only")
            if kind == "user" and first:
                existing = db.trace(db.base + first[0])
                if existing["key"] != event["key"] or existing["text"] != event["text"]:
                    raise ValueError("conflicting turn")
                ids = [existing["sid"]]
            else:
                ids = db.append(session, [event])
            row = first[0] if first else db.local_id(ids[0])
            return dict(status="ok", snapshot=f"{db.instance}.{row - 1}", ids=ids)
        at = request.get("at")
        if not first or at != f"{db.instance}.{first[0] - 1}":
            raise ValueError("missing host snapshot")
        result = dict(status="ok", snapshot=at, use="candidates_only")
        if op == "recall":
            q = request["query"]
            if private(q):
                return dict(status="withheld")
            hits = db.lookup(q, at=at)
            result.update(hits=hits, clues=[] if hits else db.clues(q, at=at))
        else:
            sid = int(request["sid"])
            row = db.trace(sid, at=at)
            if op == "trace":
                result["event"] = row
                result["text"] = row["text"]
            elif op == "episode":
                result.update(events=db.episode(sid, at=at), basis="adjacent_same_turn")
            elif op == "tables":
                result["tables"] = tables(sid, row["text"])
            else:
                raise ValueError("unknown operation")
        return result


def main():
    parser = argparse.ArgumentParser()
    options = parser.add_mutually_exclusive_group()
    for opt in ("pipe", "enable", "disable", "status"):
        options.add_argument("--" + opt, action="store_true")
    args = parser.parse_args()
    if args.enable or args.disable or args.status:
        base = root()
        marker = base / "experience5.enabled"
        if args.enable:
            base.mkdir(parents=True, exist_ok=True)
            marker.touch()
        if args.disable:
            marker.unlink(missing_ok=True)
        print(json.dumps(state(base)))
        return
    stream = sys.stdin.buffer
    for line in stream if args.pipe else [stream.read()]:
        try:
            packet = wire(handle(json.loads(line)))
        except Exception as exc:
            packet = {"status": "unavailable", "error": type(exc).__name__}
        print(json.dumps(packet, ensure_ascii=True, separators=(",", ":")), flush=True)


if __name__ == "__main__":
    main()
