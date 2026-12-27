"""Model-independent Sumeru 3.8 recipes. Only the given data enters a local computation.

run(request[, card]) -> operation receipt, verify(request, receipt) -> bool.
A verified receipt attests a computation on supplied evidence. It does not
authenticate the caller's project, source label, time, or interpretation.
Byte pointers are half-open UTF-8 ranges of the original, including any EOL.
No instructions are evaluated from data. No model or persistent state is used.
"""

from __future__ import annotations

import csv
import io
import json
import re
from hashlib import sha256

_VERSION = "3.8.0/table-1"
_OPS = {
    "lookup": ("查一格", (), ("id",), "找完全相同的代號，照抄指定欄位。"),
    "check": ("核對一格", ("lookup",), ("id", "expected"), "先查原表，再逐字比對你提供的值。"),
    "compare": (
        "兩表比對",
        ("lookup", "lookup"),
        ("id", "other", "other_source"),
        "同一代號各查一次，再比對兩個值。先後由你指定。",
    ),
    "sort": ("依整數排序", (), (), "按指定欄的整數排列代號。同分依照原表順序。"),
    "check_sort": ("核對排序", ("sort",), ("expected",), "重新排列全部代號，逐個核對交件順序。"),
}


class _Unknown(ValueError):
    pass


def _need(ok, message):
    if not ok:
        raise _Unknown(message)


def _json(value):
    return json.dumps(
        value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":")
    )


def _digest(value):
    return sha256(_json(value).encode("utf-8")).hexdigest()


def _example(op):
    example = dict(
        op=op, source="第一表", table="代號,數值\n甲,10\n乙,002\n丙,2", key="代號", field="數值"
    )
    if op in ("lookup", "check", "compare"):
        example["id"] = "乙"
    if op == "compare":
        example.update(other_source="第二表", other="代號,數值\n乙,2")
    if op == "check":
        example["expected"] = "2"
    if op == "check_sort":
        example["expected"] = ["乙", "丙", "甲"]
    return example


def _card(op):
    name, uses, required, guide = _OPS[op]
    conditions = [
        "原表要有標題。代號逐字比對，不能空白或重複。",
        "欄名、代號和表名兩邊不要留空白。",
    ]
    options = dict(delimiter=",")
    if op in ("sort", "check_sort"):
        options["descending"] = False
        conditions.append("排序欄只用十進位整數。由大到小時填 descending=true。")
    if op == "compare":
        conditions.append("兩表要有不同的名稱。左表是 table，右表是 other。")
    body = dict(
        name=name,
        op=op,
        version=_VERSION,
        guide=guide,
        applies=conditions,
        defaults=options,
        example=_example(op),
        required=["op", "table", "source", "key", "field", *required],
        acceptance="重新讀原表核對。無法確認就回報缺什麼。核對結果 false 表示有差異。",
        uses=[{"op": child, "digest": _card(child)["digest"]} for child in uses],
    )
    return {**body, "digest": _digest(body)}


def catalog():
    """Portable, public examples. No user rows, prompts or model scores."""
    return {op: _card(op) for op in _OPS}


def _label(text):
    return type(text) is str and bool(text) and text.strip() == text


def _validate(r):
    _need(
        type(r) is dict and type(r.get("op")) is str and r["op"] in _OPS,
        "請指定要查一格、核對、比較或排序。",
    )
    op = r["op"]
    spec = _card(op)
    _need(
        set(spec["required"]) <= r.keys() <= set(spec["required"]) | spec["defaults"].keys(),
        "參數有缺漏或多出不適用的條件，請對照範例。",
    )
    _need(r.get("delimiter", ",") in (",", "\t"), "請提供逗號或定位字元分隔的表格。")
    for k in ("source", "key", "field", "id", "other_source"):
        if k in r:
            _need(_label(r[k]), "請提供明確的來源名稱、欄名與文字代號。")
    _need(r["key"] != r["field"], "請分開指定代號欄和目標欄。")
    if op == "compare":
        _need(r["source"] != r["other_source"], "兩個來源同名，請標明各自版本。")
    if op == "check":
        _need(type(r["expected"]) is str and r["expected"].strip(), "請提供要核對的原文字串。")
    if op == "check_sort":
        e = r["expected"]
        _need(type(e) is list and all(_label(x) for x in e), "請用文字代號清單提供交件順序。")
    _need(type(r.get("descending", False)) is bool, "排序方向請用 true 或 false。")
    for key in ("table", "other"):
        if key in r:
            _need(type(r[key]) is str and r[key], "需要表格原文。")


def _standard(raw, delim):
    """Primary decoder: CPython CSV and physical line numbers."""
    n = 3 if raw.startswith("\ufeff") else 0
    text = raw.removeprefix("\ufeff")
    starts = [n]
    for line in io.StringIO(text, newline=""):
        starts.append(starts[-1] + len(line.encode("utf-8")))
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=delim, strict=True)
    prev = 0
    for row in reader:
        yield row, (starts[prev], starts[reader.line_num], prev + 1, reader.line_num)
        prev = reader.line_num


def _rescan(raw, delim):
    """Independent decoder: quoted and bare cells, CR, LF, CRLF and byte offsets."""
    i = int(raw.startswith("\ufeff"))
    pos = 3 * i
    line = 1
    while i < len(raw):
        cells, start, first = [], i, line
        while True:
            if raw.startswith('"', i):
                i += 1
                parts = []
                while True:
                    k = raw.find('"', i)
                    _need(k != -1, "引號沒有成對。")
                    parts.append(raw[i:k])
                    i = k + 1
                    if not raw.startswith('"', i):
                        break
                    parts.append('"')
                    i += 1
                cells.append("".join(parts))
            else:
                k = i
                while i < len(raw) and raw[i] not in (delim, '"', "\r", "\n"):
                    i += 1
                cells.append(raw[k:i])
            if not raw.startswith(delim, i):
                break
            i += 1
        _need(i == len(raw) or raw[i] in "\r\n", "表格的引號或分隔符號不明。")
        line += len(re.findall(r"\r\n|\r|\n", raw[start:i]))
        if i < len(raw):
            i += 2 if raw.startswith("\r\n", i) else 1
        end = pos + len(raw[start:i].encode("utf-8"))
        yield cells, (pos, end, first, line)
        line += 1
        pos = end


def _source(r, other, span):
    text = r["other" if other else "table"]
    return dict(
        source=r["other_source" if other else "source"],
        sha256=sha256(text.encode("utf-8")).hexdigest(),
        key=r["key"],
        field=r["field"],
        start_byte=span[0],
        end_byte=span[1],
        line_from=span[2],
        line_to=span[3],
    )


def _compute(r, other=False):
    """Primary operations. A table with a duplicate key is never guessed."""
    decoder = _standard(r["other" if other else "table"], r.get("delimiter", ","))
    head, _ = next(decoder, ([], None))
    _need(all(map(_label, head)) and len(set(head)) == len(head), "欄名有空白或重複。")
    _need(r["key"] in head and r["field"] in head, "找不到指定欄位，請確認欄名。")
    rows = {}
    for cells, where in decoder:
        _need(len(cells) == len(head), "表格有缺欄、多欄或空白列。")
        data = dict(zip(head, cells))
        key = data[r["key"]]
        _need(_label(key) and key not in rows, "代號空白或重複，無法確定是哪一筆。")
        rows[key] = data[r["field"]], where
    _need(rows, "表中沒有資料。")
    if "id" in r:
        _need(r["id"] in rows, "原表找不到這個代號。")
        value, span = rows[r["id"]]
        _need(value.strip(), "這一格沒有明確的值。")
        return value, _source(r, other, span)
    _need(
        all(re.fullmatch(r"[+-]?[0-9]+", v) for v, _ in rows.values()),
        "排序欄有空白或非整數，請確認欄位。",
    )
    values = sorted(rows, key=lambda ident: int(rows[ident][0]), reverse=r.get("descending", False))
    first, last = rows[next(iter(rows))][1], rows[next(reversed(rows))][1]
    return values, _source(r, other, (first[0], last[1], first[2], last[3]))


def _witness(r, other=False):
    """Reconstruct lookup by column offsets, or prove a sorted permutation by adjacency."""
    decoder = _rescan(r["other" if other else "table"], r.get("delimiter", ","))
    columns, _ = next(decoder, ([], None))
    _need(all(map(_label, columns)) and len(set(columns)) == len(columns), "無法重查欄位。")
    ix, fx = columns.index(r["key"]), columns.index(r["field"])
    seen, selected, numbers = set(), [], {}
    first = last = None
    for ordinal, (cells, span) in enumerate(decoder):
        _need(len(cells) == len(columns), "重查時欄數不一致。")
        ident, value = cells[ix], cells[fx]
        _need(_label(ident) and ident not in seen, "重查時代號無法辨認。")
        seen.add(ident)
        if "id" in r:
            if r["id"] == ident:
                selected.append((value, span))
        else:
            digits = value[1:] if value.startswith(("+", "-")) else value
            _need(digits.isascii() and digits.isdecimal(), "排序欄無法重查。")
            numbers[ident] = ((-1 if r.get("descending") else 1) * int(value), ordinal)
            first, last = first or span, span
    if "id" in r:
        _need(len(selected) == 1 and selected[0][0].strip(), "無法重查唯一一筆原文。")
        value, span = selected[0]
        return value, _source(r, other, span)
    _need(first, "沒有資料可以重查。")
    return numbers, _source(r, other, (first[0], last[1], first[2], last[3]))


def _ordered(ids, ranks):
    return (
        type(ids) is list
        and len(ids) == len(ranks)
        and set(ids) == set(ranks)
        and all(ranks[a] < ranks[b] for a, b in zip(ids, ids[1:]))
    )


def _answer(r, value, sources, children):
    op = r["op"]
    if op == "lookup":
        guide = "按原表逐字回答。這一格是" + _json(value) + "。"
    elif op == "compare":
        guide = (
            "第一表是"
            + _json(value["left"])
            + "，第二表是"
            + _json(value["right"])
            + ("。兩值不同。" if value["changed"] else "。兩值相同。")
        )
    elif op == "sort":
        guide = "照這個順序列出代號。" + _json(value)
    else:
        guide = "已比對，和原表要求相符。" if value else "已比對，交來的內容和原表要求不符。"
    for src in sources:
        lines = str(src["line_from"])
        if src["line_from"] != src["line_to"]:
            lines += " 至 " + str(src["line_to"])
        guide += "依據" + _json(src["source"]) + "第 " + lines + " 行。"
    receipt = dict(ok=True, status="verified", value=value, sources=sources, guide=guide, reason="")
    # Bind intermediate results even when a wrong intermediate would still
    # return the same final Boolean. Keep only the digests in the receipt.
    card = _card(op)
    steps = [
        {**child, "binding": _digest([src, provisional])}
        for child, src, provisional in zip(card["uses"], sources, children)
    ]
    _need(len(steps) == len(card["uses"]), "缺少中間步驟。")
    receipt["proof"] = dict(
        version=_VERSION,
        recipe_sha256=card["digest"],
        steps=steps,
        request_sha256=_digest(r),
        output_sha256=_digest(dict(receipt)),
    )
    return receipt


def verify(request, result):
    """Independently re-read input. Returns False on unknown or edited receipts."""
    r = request
    try:
        _validate(r)
        op = r["op"]
        v, src = _witness(r)
        sources = [src]
        children = []
        if op == "sort":
            ordered = result["value"]
            if not _ordered(ordered, v):
                return False
            v = ordered
        elif op == "check_sort":
            children.append(sorted(v, key=v.__getitem__))
            v = _ordered(r["expected"], v)
        elif op == "compare":
            right, src2 = _witness(r, True)
            sources.append(src2)
            children.extend((v, right))
            v = dict(left=v, right=right, changed=(v != right))
        elif op == "check":
            children.append(v)
            v = v.encode("utf-8") == r["expected"].encode("utf-8")
        expected = _answer(r, v, sources, children)
        return expected == result and _json(expected) == _json(result)
    except (ValueError, TypeError, IndexError, KeyError, RecursionError, OverflowError):
        return False


def _unknown(message):
    return dict(
        ok=False,
        status="unknown",
        value=None,
        sources=[],
        proof={},
        reason=message,
        guide="目前無法確認。" + message,
    )


def run(request, card=None):
    """Only local op definitions run. A negative check is verified with value=False."""
    try:
        _validate(request)
        op = request["op"]
        if card is not None:
            _need(transfer(card)["ok"] and op == card["op"], "提供的程序和這次工作不符。")
        value, src = _compute(request)
        sources = [src]
        children = []
        if op == "compare":
            other, src2 = _compute(request, True)
            sources.append(src2)
            children.extend((value, other))
            value = dict(left=value, right=other, changed=(other != value))
        elif op in ("check", "check_sort"):
            children.append(value)
            value = value == request["expected"]
        receipt = _answer(request, value, sources, children)
        _need(verify(request, receipt), "兩種算法無法得到一致結果，請回查原表。")
        return receipt
    except _Unknown as exc:
        return _unknown(str(exc))
    except (ValueError, TypeError, IndexError, KeyError, csv.Error, RecursionError, OverflowError):
        return _unknown("無法完整解讀資料，請檢查格式或欄位長度。")


def transfer(card):
    """Revalidate the versioned plan and its components after a model change.

    Only the local definition and its public fixtures are used for testing.
    A successful check is about the local procedure, not the new model.
    """
    try:
        op = card["op"]
        local = _card(op)
        _need(_json(card) == _json(local), "程序版本或內容不一致，請先比對原始定義。")
        expected = {
            "lookup": "002",
            "check": False,
            "compare": {"left": "002", "right": "2", "changed": True},
            "sort": ["乙", "丙", "甲"],
            "check_sort": True,
        }
        tested = []
        for name in dict.fromkeys((*_OPS[op][1], op)):
            sample = _example(name)
            actual = run(sample)
            _need(
                actual["ok"] and _json(actual["value"]) == _json(expected[name]), "程序自測未通過。"
            )
            _need(
                run({**sample, "table": sample["table"] + "\n乙,3"})["status"] == "unknown",
                "重複代號測試未通過。",
            )
            tested.append(name)
        return dict(
            ok=True,
            status="verified",
            op=op,
            version=_VERSION,
            tested=tested,
            digest=local["digest"],
            guide="本機程序已重查。新模型的表現要另外驗收。",
        )
    except _Unknown as exc:
        return _unknown(str(exc))
    except (ValueError, TypeError, IndexError, KeyError, RecursionError, OverflowError):
        return _unknown("找不到相容的本機程序。")


def _template_for(request):
    """Compute the public schema projection, never the examples, values or user identity."""
    _validate(request)
    op = request["op"]
    card = _card(op)
    bindings = {k: request[k] for k in ("key", "field")}
    for k, default in card["defaults"].items():
        bindings[k] = request.get(k, default)
    schemas = []
    for key in ("table", "other"):
        if key not in request:
            continue
        raw, delim = request[key], bindings["delimiter"]
        header = next(_standard(raw, delim), (None, None))[0]
        second = next(_rescan(raw, delim), (None, None))[0]
        _need(header and header == second, "這一份原表無法確認欄名。")
        # Reordering is fine. Added, dropped or renamed columns require review.
        schemas.append(_digest(sorted(header)))
    required = [k for k in card["required"] if k not in ("op", "key", "field")]
    template = dict(
        ok=True,
        status="verified",
        op=op,
        version=_VERSION,
        bindings=bindings,
        requires=required,
        schema_sha256=schemas,
        recipe_sha256=card["digest"],
        guide=card["guide"] + "請補上這次的原表與資料。欄名相同仍要確認用途相同。",
    )
    return {**template, "digest": _digest(template)}


def compile_template(request, receipt):
    """Export a verified plan as JSON data, excluding all previous rows and model scores.

    This projection includes the chosen column names and a digest of each header.
    It does not persist anything, declare a user preference, or authorize re-use.
    """
    try:
        _need(verify(request, receipt), "無法從本次原表重現驗收結果。")
        if request["op"] in ("check", "check_sort"):
            _need(receipt["value"] is True, "核對結果不符，未把這次經驗當成成功範例。")
        return _template_for(request)
    except _Unknown as exc:
        return _unknown(str(exc))
    except (ValueError, TypeError, KeyError, IndexError, csv.Error, RecursionError, OverflowError):
        return _unknown("無法建立程序範例。")


def apply_template(template, material, expected_digest=None):
    """Apply a previously selected plan to fresh evidence with mandatory revalidation.

    The optional digest only authenticates continuity with an independently
    trusted copy. Never use a digest from the same untrusted message as proof
    of origin. Caller decides whether the two tasks have equivalent semantics.
    """
    try:
        _need(type(template) is dict and type(material) is dict, "請分開提供範例和本次資料。")
        if expected_digest is not None:
            _need(
                type(expected_digest) is str and expected_digest == template.get("digest"),
                "和先前保存的範例指紋不同。",
            )
        op = template["op"]
        card = _card(op)
        fields = set(card["required"]) - {"op", "key", "field"}
        _need(material.keys() == fields, "請補齊這次的資料，欄位與排序條件沿用範例。")
        bindings = template["bindings"]
        _need(
            type(bindings) is dict and set(bindings) == {"key", "field", *card["defaults"]},
            "範例的欄名或條件缺漏。",
        )
        request = dict(op=op, **bindings, **material)
        expected = _template_for(request)
        _need(_json(template) == _json(expected), "範例或表格欄位不同，請先查明版本與用途。")
        # Re-run transfer checks on public fixtures, then verify this new result.
        return run(request, card)
    except _Unknown as exc:
        return _unknown(str(exc))
    except (ValueError, TypeError, KeyError, IndexError, csv.Error, RecursionError, OverflowError):
        return _unknown("範例沒有相容的程序或欄位。")
