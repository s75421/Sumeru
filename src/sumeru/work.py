"""Small local JSON interface to independent workflow stores. No program execution."""

from .experience import Experience
from .lineage import Lineage


def execute_request(path, payload):
    if not isinstance(payload, dict):
        raise ValueError("object expected")
    args = dict(payload)
    op = args.pop("op")
    actor = args.pop("actor")
    workspace = args.pop("workspace")
    if op in ("record", "audit", "impact"):
        if op == "record" and "uses" in args:
            uses = args.pop("uses")
            if not isinstance(uses, dict) or any(
                not (s.isascii() and s.isdigit() and len(s) <= 19 and s == str(int(s)))
                for s in uses
            ):
                raise ValueError("expected decimal parent IDs")
            args["uses"] = {int(i): v for i, v in uses.items()}
        with Lineage(path, actor=actor, workspace=workspace) as book:
            if op == "record":
                return {"id": book.record(**args)}
            if op == "audit":
                return book.audit(**args)
            return book.impact(**args)
    if op not in ("pair", "report", "check", "reliability", "events", "get"):
        raise ValueError("unknown work operation")
    with Experience(
        path,
        actor=actor,
        workspace=workspace,
        model=args.pop("model"),
        reviewer=args.pop("reviewer"),
    ) as book:
        return getattr(book, op)(**args)
