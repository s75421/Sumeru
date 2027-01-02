"""Trace a bounded set of named subjects without guessing their values.

Explicit lanes belong to the caller. Missing labels, mixed references or possible
unscoped revisions keep the ordinary replay semantics. We never pick a winner
between two versions of a field.
"""

import re

from .decision import ACK, HEADER, IDENT

# A standalone line naming a field or an object. Allow quoted key names as well
# as the common "field: value" form. Values are always taken from the full row.
LABEL = re.compile(
    r"^(?:釘住|固定記住|记住|記住|pin\s+)?"
    r"(?:[「『]([^」』\n]{2,48})[」』]|([^:=：＝\n，。！？;；]{2,36}))\s*[:=：＝]\s*\S",
    re.I,
)
PIN = re.compile(r"^(?:釘住|固定記住|pin\s+)", re.I)


AMEND = re.compile(
    r"(?:更正|更新|修正|修訂|最新|最後|訂正|備註|例外|注意|變更|補充|取代|聲明|更改|"
    r"撤銷|作廢|暫停|取消|說錯|改[成為到用交]|換[成到用]|前面|剛才|前一|原本|有誤|"
    r"cancel|correct|revis|amend|update|instead|actually|replac|override|final\b)",
    re.I,
)


def _body(text):
    return ACK.sub("", HEADER.sub("", text)).strip()


def _name(text):
    m = LABEL.match(_body(text))
    return (m[1] or m[2]).strip().casefold() if m else ""


def _mentions(key, text):
    if key.isascii():
        return bool(
            re.search(r"(?<![a-z0-9_-])" + re.escape(key) + r"(?![a-z0-9_-])", text, re.ASCII)
        )
    return key in text


def partition(q, source, max_turns):
    """Return exact source records, plus an audit with event IDs only."""
    # Retain complete short exchanges. A short line like "Update: X" may be
    # a correction to the prior field, not a distinct subject.
    if len(source) <= max_turns:
        return source, None
    body = HEADER.sub("", q).casefold()
    labels = [_name(t) for _, t in source]
    names = {label for label in labels if label}
    if len(names) > 48:
        return source, None
    hit = [name for name in names if _mentions(name, body)]
    if len(hit) != 1:
        return source, None
    name = hit[0]
    if any(name != other and (name in other or other in name) for other in names):
        return source, None
    keep = []
    excluded = []
    pinned = []
    for (r, text), label in zip(source, labels, strict=True):
        phrase = _body(text)
        # Any unlabelled line may amend an earlier fact. Account for it in
        # the same budget, even if a later record concerns another subject.
        if not label or label == name or _mentions(name, phrase.casefold()) or AMEND.search(phrase):
            keep.append((r, text))
            if label == name and PIN.match(phrase):
                pinned.append(r["id"])
        elif IDENT.search(phrase) and IDENT.search(body):
            return source, None
        else:
            excluded.append(r["id"])
    if not excluded or not 0 < len(keep) <= max_turns or not any(_name(t) == name for _, t in keep):
        return source, None
    # Avoid detaching an unlabelled reply from an omitted antecedent.
    if any(not label and (i == 0 or labels[i - 1] != name) for i, label in enumerate(labels)):
        return source, None
    return keep, dict(
        omitted=excluded, declared=pinned, selected=[r["id"] for r, _ in keep], basis="named_field"
    )


def receipt(packet):
    """Preserve scoped tool receipts. A past state never certifies live status."""
    if not isinstance(packet, dict):
        return None
    if packet.get("案號未定"):
        return {"案號未定": packet["案號未定"], "範圍": "請先核對目標，不能猜案號。"}
    jobs = packet.get("過去工單")
    if not isinstance(jobs, list) or len(jobs) != 1 or not jobs[0].get("ref"):
        return None
    allowed = (
        "ref",
        "tool",
        "kind",
        "state",
        "observed_at",
        "event_id",
        "acceptance",
        "attempt_id",
        "facts504",
        "trace504",
        "order_basis",
        "counterparts",
        "gap",
        "version",
        "error",
    )
    entry = {k: jobs[0][k] for k in allowed if k in jobs[0]}
    # Keep the string enum for software. Render a short local gloss from
    # trusted state codes only, without copying descriptions from a tool.
    from ..conversation.jobs import LABELS

    state = entry.get("state")
    if isinstance(state, str) and state in LABELS:
        entry["本案當時狀態"] = {
            "unknown": "無法確認",
            "blocked": "等待處理",
            "completed": "工具回報已結束，驗收另計",
        }.get(state, LABELS[state])
    hint = packet.get("提示", "歷史工單，現況需查原工具。")
    ref = entry.get("ref")
    if (
        "本案當時狀態" in entry
        and isinstance(ref, str)
        and re.fullmatch(r"[a-zA-Z0-9_.:-]{1,72}", ref)
    ):
        hint += f" 工單 {ref} 當時的進度是「{entry['本案當時狀態']}」。"
    return {"過去工單": [entry], "提示": hint}
