"""Shape only the local display of an already selected, historical receipt.
No fallback retrieval, new user instructions, job state changes, or new authority.
"""

import re

_FIELDS = ("本回條清單長度", "本回條明示counts")
_LITERAL = re.compile(r'「([^」\r\n]+)」|『([^』\r\n]+)』|"([^"\r\n]+)"|`([^`\r\n]+)`')
_NAME = re.compile(r"[\w.:-]{1,96}")


def _number(x):
    return type(x) is int and 0 <= x <= 2**53 - 1


def _scalars(tree, depth=0):
    if depth > 2 or type(tree) is not dict or len(tree) > 32:
        raise ValueError("not a compact count object")
    for key, item in tree.items():
        if depth == 0 and key == "索引不完整" and item is True:
            continue
        if type(key) is not str or len(key) > 96:
            raise ValueError("invalid name")
        if type(item) is dict:
            yield from _scalars(item, depth + 1)
        elif _number(item):
            yield key, item
        else:
            raise ValueError("non-numeric observation")


def focus(query, packet):
    if type(query) is not str or len(query) > 4096 or type(packet) is not dict:
        return packet
    jobs = packet.get("過去工單")
    if type(jobs) is not list or len(jobs) != 1 or type(jobs[0]) is not dict:
        return packet
    row = jobs[0]
    ref = row.get("ref")
    if (
        type(ref) is not str
        or not ref
        or len(ref) > 180
        or query.count(ref) != 1
        or not re.search(r"(?<![a-zA-Z0-9_-])" + re.escape(ref) + r"(?![a-zA-Z0-9_-])", query)
        or row.get("kind") != "job"
        or not row.get("event_id")
        or any(
            row.get(k)
            for k in ("error", "gap", "retirement", "truncated", "last_known", "trace504")
        )
        or row.get("state") in ("retired", "deleted", "unknown", "withdrawn")
    ):
        return packet
    f = row.get("facts504")
    if not f or type(f) is not dict:
        return packet
    quotes = [m[m.lastindex] for m in _LITERAL.finditer(query)]
    if len(quotes) != 1 or not _NAME.fullmatch(quotes[0]):
        return packet
    field = quotes[0]
    if field in (ref, row.get("tool"), row.get("state"), row.get("title")):
        return packet
    # Quotes establish a literal, not a claim that no other fields were requested.
    if not isinstance(packet.get("提示"), str) or set(packet) != {"過去工單", "提示"}:
        return packet
    if set(row) - {
        "ref",
        "kind",
        "tool",
        "state",
        "acceptance",
        "event_id",
        "order_basis",
        "facts504",
        "本案當時狀態",
    }:
        return packet
    if field in row or field in f and type(f[field]) is dict or field in _FIELDS:
        return packet
    # Keep the full evidence. An explicit alias or a multi-field question must
    # never erase sibling data. The annotation describes the index only.
    if f.get("欄位待核"):
        return dict(
            packet,
            摘要核對={"欄位待核": True, "可確定的數量": "未知"},
            提示=packet["提示"] + " 回條待核，歷史回答不能補值。",
        )
    try:
        values = list(_scalars(f))
    except ValueError:
        return packet
    matches = {n for name, n in values if name == field}
    if not matches:
        if f.get("索引不完整"):
            return dict(
                packet,
                摘要核對={field: "回條索引不完整，該計數未知"},
                提示=packet["提示"] + " 其他對話的數字不能補值。",
            )
        if any(k.casefold() == field.casefold() for k, _ in values):
            return packet
        return dict(
            packet,
            摘要核對={field: "摘要未列同名計數，該計數未知"},
            提示=packet["提示"] + " 只能依當次回條。其他對話的數字不能補值。",
        )
    if len(matches) > 1:
        return dict(packet, 摘要核對={field: "數值不一，數量未知"})
    if not any(type(f.get(k)) is dict and field in f[k] for k in _FIELDS):
        return packet
    # Put a single exact count first without changing any sibling field.
    ordered = {k: f[k] for k in _FIELDS if k in f}
    ordered.update(f)
    return dict(packet, 過去工單=[dict(row, facts504=ordered)])
