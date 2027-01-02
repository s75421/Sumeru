"""Host integrations for reviewed field data. JSON callers cannot create approvals.
Host supplies scope, pause guard, identity, and any trusted review receipts.
"""

import re
import sqlite3
from contextlib import closing
from pathlib import Path

from .revision505 import Ledger, canonical, check, sha, token, unpack, word


def pinned(path, expected_sha):
    """The host must get expected_sha independently from the trusted review channel."""
    check(token(expected_sha))

    def verify(payload):
        with Path(path).open("rb") as f:
            raw = f.read(16385)
        check(sha(raw) == expected_sha, "changed review")
        receipt = unpack(raw)
        check(
            set(receipt) == {"actor", "payload_sha"} and receipt["payload_sha"] == sha(payload),
            "review mismatch",
        )
        return receipt["actor"]

    return verify


def measured(file, address, metric):
    """Host-bound measurement of an actual artifact. No caller-controlled filenames."""
    check(
        metric in ("bytes", "sha256")
        and address["field"] == metric
        and address["region"] == "whole"
    )
    key = canonical(address)

    def verify(payload):
        d = unpack(payload)
        check(d["action"] == "confirm" and d["origin"] == "measurement" and not d["uses"])
        check(canonical(d["address"]) == key)
        with Path(file).open("rb") as f:
            raw = f.read(8 * 1024 * 1024 + 1)
        check(len(raw) <= 8 * 1024 * 1024, "measurement size")
        actual = sha(raw)
        check(d["evidence"] == actual == d["address"]["source"])
        check(
            d["value"] == (str(len(raw)) if metric == "bytes" else actual), "measurement mismatch"
        )
        return "local-artifact/" + metric

    return verify


def query(bank, d):
    check(
        type(d) is dict
        and "address" in d
        and set(d) <= {"address", "purpose", "revision", "limit", "before"}
    )
    return bank.read(**d)


def client(bank, action, d):
    if action == "get":
        return query(bank, d)
    if action == "impact":
        check(type(d) is dict and set(d) == {"revision"})
        return bank.impact(d["revision"])
    if action == "begin":
        return bank.begin(d)
    if action == "observe":
        check(type(d) is dict and d.get("action") == "observe")
        return bank.commit(d)
    raise ValueError("unknown operation")


def hermes(data, *, owner, session, task, current, stopped):
    """Explicit host SDK. current() returns a fresh trusted turn binding, not model params."""
    data = Path(data)
    check(type(owner) is str and re.fullmatch(r"[a-z0-9_-]{1,20}-[0-9a-f]{24}", owner))
    check(word(session, 256) and word(task, 256) and callable(current) and callable(stopped))

    def blocked():
        if stopped() or any((data / n).exists() for n in ("passive-paused", "context-paused")):
            return True
        r = current()
        return (
            type(r) is not dict
            or r.get("owner") != owner
            or r.get("session") != session
            or r.get("task") != task
            or r.get("retain") is not True
            or r.get("omit") is not False
            or r.get("private") is not False
            or r.get("no_cross") is not False
        )

    def route():
        path = data / "compression37.sqlite3"
        with closing(
            sqlite3.connect(path.absolute().as_uri() + "?mode=ro", uri=True, timeout=0.035)
        ) as c:
            c.execute("PRAGMA trusted_schema=OFF")
            rows = c.execute(
                "SELECT root FROM path WHERE sid=? LIMIT 2", (sha(session.encode()),)
            ).fetchall()
            check(len(rows) == 1 and word(rows[0][0], 256), "no unique session")
            return rows[0][0]

    check(not blocked(), "withheld")
    root = route()
    return Ledger(data, ["hermes", owner, root], lambda: blocked() or route() != root)


def for_hermes_tool(hooks, ctx):
    """Bind from an active Hermes ToolCall and the installed Sumeru hook module.
    No owner, session or task fields are accepted from JSON arguments.
    """
    sid, task = ctx.session_id, ctx.task_id

    def record():
        return hooks.turn(session_id=sid, task_id=task)

    first = record()
    check(first and word(first.get("tid"), 256), "no unique active task")
    tid = first["tid"]

    def current():
        r = record()
        if (
            not r
            or r.get("tid") != tid
            or r.get("task") != task
            or r.get("_interrupted")
            or ctx.session_id != sid
            or ctx.task_id != task
            or r.get("omit") is not False
        ):
            return {}
        return dict(
            owner=r.get("owner"),
            session=sid,
            task=r["task"],
            retain=True,
            omit=False,
            no_cross=r.get("no_cross"),
            private=bool(re.match(r"(?i)^\s*/private(?:\s|$)", r.get("q", ""))),
        )

    return hermes(
        hooks.DATA,
        owner=first["owner"],
        session=sid,
        task=task,
        current=current,
        stopped=lambda: hooks.collision(session_id=sid, task_id=task),
    )


def notice(home, scope, case, halt):
    """Do not expose values, unconfirmed text, identity, status, or batch on broad recall."""
    try:
        if (Path(home) / "revisions505").is_dir():
            extra = Ledger(home, scope, halt).alert(case)
            if extra and not halt():
                return {"欄位修訂提示": extra}
    except (ValueError, OSError, sqlite3.Error):
        pass
    return {}
