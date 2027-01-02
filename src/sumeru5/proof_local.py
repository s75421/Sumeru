"""Bounded projections of local evidence, separate from chat, never work orders."""

import re
from pathlib import Path

from .proof_bank import Bank, canonical, digest, identity, profile, require, summarize, word


def report(batch):
    return dict(
        **batch,
        groups=summarize(batch),
        limits=profile(batch["rows"]),
        use="historical_fields_only",
        automatic_action=False,
    )


def dispatch(bank, op, d, cwd):
    require(isinstance(d, dict))
    if op == "limits":
        return bank.limits(**d)
    if op == "file":
        from .proof_artifact import capture

        r = capture(Path(cwd), d)
        saved = bank.remember([r])
        return dict(
            added=len(saved), id=identity(r), **report(bank.read(r["case"], r["item"], limit=24))
        )
    if op == "withdraw":
        require(set(d) == {"case", "id", "reason"})
        return dict(snapshot=bank.withdraw(d["case"], d["id"], d["reason"]))
    require(
        op in ("read", "audit", "verify", "blind")
        and set(d)
        <= {
            "case",
            "item",
            "asof",
            "at",
            "limit",
            "task",
            "model",
            "rule",
            "field",
            "input",
            "attempt",
        }
    )
    if op in ("verify", "blind"):
        require(word(d.get("item")))
    batch = bank.read(**d, audit=op == "audit")
    if op == "blind":
        # Independent checking: all relevant inputs, no past answer, score or ranking.
        require(word(d.get("task")))
        candidates = {}
        for r in batch["rows"]:
            links = {
                k: v
                for k, v in r.get("links", {}).items()
                if k in ("original", "input", "artifact")
            }
            candidate = dict(input=r["input"], links=links)
            candidates[canonical(candidate)] = candidate
        return dict(partial=batch["partial"], inputs=[candidates[k] for k in sorted(candidates)])
    if op == "verify":
        from .proof_artifact import capture

        checked = {}
        for r in batch["rows"]:
            try:
                if r["method"] == "artifact":
                    data = {k: r[k] for k in ("case", "item", "task", "claim", "attempt", "model")}
                    v = capture(
                        Path(cwd),
                        dict(data, path=r["location"], sha256=r["input"], metric=r["field"]),
                    )
                    ok = identity(v) == r["id"] and r["observed"] == v["observed"]
                else:
                    ok = False
            except (OSError, ValueError, KeyError, TypeError, TimeoutError):
                ok = False
            checked[r["id"]] = ok
        return dict(
            snapshot=batch["snapshot"], partial=batch["partial"], source_matches_now=checked
        )
    return report(batch)


def overview(batch):
    return dict(
        snapshot=batch["snapshot"],
        partial=batch["partial"],
        records=len(batch["rows"]),
        limits=profile(batch["rows"]),
        summary=summary(batch),
    )


def summary(batch, *, automatic=False):
    # Safe for automatic display. No quotes, imported prose, paths or executable instructions.
    rows = batch["rows"]
    if not rows:
        return None

    def tag(x):
        return x if re.fullmatch(r"[\w./:+-]{1,52}", x) else "#" + digest(x)[:16]

    def context(r):
        return {
            "模型": tag(r["model"]),
            "任務": tag(r["task"]),
            "規則": tag(r["rule"]),
            "欄位": tag(r["field"]),
        }

    compact = []
    seen = set()
    for bad in rows:
        if bad["state"] != "refuted":
            continue
        key = tuple(bad[k] for k in ("case", "item", "task", "field", "rule", "model"))
        if key in seen:
            continue
        seen.add(key)
        entry = {
            "物件": tag(bad["item"]),
            "嘗試": tag(bad["attempt"]),
            **context(bad),
            "證據": bad["id"][:16],
            "輸入": bad["input"][:16],
        }
        if type(bad["claim"]) is int:
            entry.update(原判要求=bad["claim"], 實測=bad["observed"])
        else:
            entry.update(核對="與檔案指紋不符")
        group = [
            r
            for r in rows
            if tuple(r[k] for k in ("case", "item", "task", "field", "rule", "model")) == key
        ]
        previous = next(
            (
                r
                for r in group
                if r["stamp"] < bad["stamp"]
                and r["input"] != bad["input"]
                and r["observed"] == bad["claim"]
            ),
            None,
        )
        if previous:
            entry["另版待核"] = tag(previous["attempt"])
        newer = [r for r in group if r["stamp"] > bad["stamp"]]
        if newer:
            entry["另有較新檢查"] = True
        incompatible = any(r["input"] != bad["input"] and r["stamp"] >= bad["stamp"] for r in group)
        inconsistent = any(
            r["input"] == bad["input"]
            and r["observed"] is not None
            and r["observed"] != bad["observed"]
            for r in group
        )
        if automatic and (
            incompatible or inconsistent or any(r["state"] == "consistent" for r in newer)
        ):
            # Retain the method and a pointer to the incident. Never hand the
            # model a stale target or an apparently verified replacement.
            entry = {k: entry[k] for k in ("物件", "模型", "任務", "規則", "欄位", "證據")}
            entry["適用性"] = (
                "同一輸入量測互異，需重查"
                if inconsistent
                else "輸入有變，保留曾出錯的欄位"
                if incompatible
                else "後續有相符紀錄，保留曾出錯的欄位"
            )
        compact.append(entry)
        if len(compact) == 3:
            break
    pending = []
    candidates = {}
    for r in rows:
        key = tuple(r[k] for k in ("case", "item", "task", "field", "rule", "model"))
        candidates.setdefault(key, []).append(r)
    for history in candidates.values():
        if not all(x.get("note_code") == "unconfirmed_candidate" for x in history):
            continue
        distinct = len({x["input"] for x in history})
        if distinct < 2:
            continue
        head = history[0]
        pending.append(
            {
                "物件": tag(head["item"]),
                **context(head),
                "不同輸入": distinct,
                "最近證據": head["id"][:16],
            }
        )
        if len(pending) == 2:
            break
    if not compact and not pending:
        return None
    out = {
        "範圍": "只限歷史欄位，非整件判錯，不代表現況或授權。",
        "可能未列全": batch["partial"] or len(compact) >= 3 or len(pending) >= 2,
    }
    if compact:
        out["歷史欄位反證"] = compact
    if pending:
        out["多次未確認，非證錯"] = pending
    return out


def recall(home, project, text):
    """Automatic Codex access is confined to registered, project-local cases."""
    if type(text) is not str or len(text) > 420:
        return None
    # Bind whole keys only. Never delete punctuation, an unsupported qualifier
    # or non-Latin text in order to make the request match something broader.
    if any(x in text for x in "\n\r\v\f\x85\u2028\u2029"):
        return None
    parts = text.split()
    if parts[:1] == ["查工單"]:
        parts = parts[1:]  # existing exact client command
    code = r"(?:[0-9a-f]{32}|[A-Za-z]{2,16}-[0-9]{4,18}[\w+.-]{0,40})"
    if len(parts) not in (1, 2) or not re.fullmatch(code, parts[0]):
        return None
    if len(parts) == 2 and (not word(parts[1]) or re.fullmatch(code, parts[1])):
        return None
    from .life503 import View

    if View().text_reason(parts[0]):
        return None
    bank = Bank(home, project)
    case = parts[0]
    notice = {}
    if (Path(home) / "revisions505").is_dir():
        from .ports505 import notice as revision_hint

        notice = revision_hint(home, project, case, lambda: False)
    if not bank.path.is_file():
        return dict(case=case, **notice) if notice else None
    batch = bank.read(case, parts[1] if len(parts) == 2 else None, limit=128)
    clue = summary(batch, automatic=True)
    if clue or notice:
        return dict(case=case, snapshot=batch["snapshot"], **(clue or {}), **notice)
