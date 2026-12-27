"""Two-snapshot rank and change analysis. Pure JSON in/out. Depends on table-1.

The caller supplies both originals for verification. No filenames are opened,
no model state is required and receipts attest only the supplied snapshots.
The execution path uses 3.8 table operations. Replay has its own CSV scanner,
ranking and set operations and never invokes the primary executor.
"""

from __future__ import annotations

import csv
import json
from hashlib import sha256

from . import concepts as base

_VERSION = "3.9.0/rank-delta-1"
_MATERIAL = ["source", "table", "other_source", "other"]
_DEFAULTS = dict(limit=3, descending=True, delimiter=",")
_ERRORS = (ValueError, TypeError, KeyError, IndexError, OverflowError, RecursionError, csv.Error)


def _json(value):
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":")
    )


def _hash(value):
    return sha256(_json(value).encode()).hexdigest()


def _require(condition, reason):
    if not condition:
        raise ValueError(reason)


def _unknown(exc):
    return dict(
        ok=False,
        status="unknown",
        value=None,
        proof={},
        sources=[],
        reason=str(exc),
        guide="無法確認兩版排名與異動。" + str(exc),
    )


def catalog():
    cards = base.catalog()
    card = dict(
        name="兩版排名與異動",
        version=_VERSION,
        op="rank_delta",
        required=["op", "key", "field", *_MATERIAL],
        defaults=dict(_DEFAULTS),
        guide="table 是前版，other 是新版。整數欄預設取最大三筆，同分維持各表原順序。"
        "枚舉全表新增、移除、數值原文變更，並分開列出進出前幾名的代號。",
        example=dict(
            op="rank_delta",
            key="代號",
            field="大小",
            limit=2,
            source="前版",
            table="代號,大小\n甲,5\n乙,4\n丙,3",
            other_source="新版",
            other="代號,大小\n甲,05\n丙,3\n丁,8",
        ),
        uses=[
            dict(op=op, digest=cards[op]["digest"])
            for op in ("sort", "check_sort", "lookup", "check", "compare")
        ],
    )
    return {"rank_delta": {**card, "digest": _hash(card)}}


def _options(request):
    required = set(catalog()["rank_delta"]["required"])
    _require(
        type(request) is dict
        and required <= request.keys() <= required | _DEFAULTS.keys()
        and request["op"] == "rank_delta",
        "請對照兩版排名與異動範例補齊欄位。",
    )
    r = {**_DEFAULTS, **request}
    _require(type(r["limit"]) is int and r["limit"] > 0, "請提供正整數筆數。")
    _require(r["source"] != r["other_source"], "兩版來源需要不同名稱。")
    return r


def _scan(q, witness):
    """Map ID to original cell, byte range and physical line range."""
    parser = base._rescan if witness else base._standard
    data = parser(q["table"], q["delimiter"])
    columns, _ = next(data, ([], None))
    i, j = columns.index(q["key"]), columns.index(q["field"])
    values = {}
    for row, span in data:
        _require(row[i] not in values and len(row) == len(columns), "代號重複或欄數有誤。")
        values[row[i]] = (row[j], span)
    return values, _hash(sorted(columns))


def _rank(values, descending):
    # Independent stable ordering by distinct numeric buckets.
    groups = {}
    for key, (raw, _) in values.items():
        groups.setdefault(int(raw), []).append(key)
    return [key for n in sorted(groups, reverse=descending) for key in groups[n]]


def _primitive(q, witness):
    """Reconstruct the canonical table-1 receipt on replay, including hidden inputs."""
    if not witness:
        receipt = base.run(q)
        _require(receipt["ok"], receipt.get("reason", "表格運算失敗。"))
        return receipt
    base._validate(q)
    v, location = base._witness(q)
    sources, child = [location], []
    if q["op"] in ("sort", "check_sort"):
        order = sorted(v, key=v.__getitem__)
        if q["op"] == "sort":
            v = order
        else:
            child = [order]
            v = order == q["expected"]
    elif q["op"] == "check":
        child = [v]
        v = v == q["expected"]
    elif q["op"] == "compare":
        right, other = base._witness(q, True)
        child = [v, right]
        sources.append(other)
        v = dict(left=v, right=right, changed=v != right)
    return base._answer(q, v, sources, child)


def _branch(op, children, output):
    body = dict(op=op, children=[item["digest"] for item in children], output=_hash(output))
    return dict(**body, digest=_hash(body))


def _ledger(old, new, witness):
    """Disjoint blocks of 16 keys. Parents commit ordered children and totals."""
    keys = sorted(set(old) | set(new))
    if witness:
        delta = dict(
            added=sorted(new.keys() - old.keys()),
            removed=sorted(old.keys() - new.keys()),
            changed=sorted(k for k in old.keys() & new.keys() if old[k][0] != new[k][0]),
        )
    else:
        delta = dict(added=[], removed=[], changed=[])
    leaves = []
    for start in range(0, len(keys), 16):
        chunk = keys[start : start + 16]
        evidence = []
        for k in chunk:
            if not witness:
                if k not in old:
                    delta["added"].append(k)
                elif k not in new:
                    delta["removed"].append(k)
                elif old[k][0] != new[k][0]:
                    delta["changed"].append(k)
            evidence.append([k, old.get(k), new.get(k)])
        leaves.append(_branch("rows", [], [start, evidence]))
    levels = [leaves]
    while len(levels[-1]) > 1:
        layer = levels[-1]
        levels.append(
            [_branch("merge", layer[i : i + 4], [len(levels), i]) for i in range(0, len(layer), 4)]
        )
    return levels, delta


def _build(request, witness):
    r = _options(request)
    steps = []

    def step(q, *inputs):
        rec = _primitive(q, witness)
        node = _branch(q["op"], inputs, rec)
        steps.append(node)
        return rec, node

    options = dict(key=r["key"], field=r["field"], delimiter=r["delimiter"])
    before = dict(**options, table=r["table"], source=r["source"])
    after = dict(**options, table=r["other"], source=r["other_source"])
    descending, n = r["descending"], r["limit"]

    def ranked(table):
        query = dict(**table, op="sort", descending=descending)
        sorted_receipt, sort = step(query)
        values, schema = _scan(query, witness)
        order = sorted_receipt["value"]
        if witness:
            _require(_rank(values, descending) == order, "排序與分組重查不符。")
        check, node = step(dict(query, op="check_sort", expected=order), sort)
        _require(check["value"] is True, "排序核對失敗。")
        return values, order, schema, sorted_receipt["sources"][0], node

    old, prior, a, left, old_node = ranked(before)
    new, current, b, right, new_node = ranked(after)
    levels, delta = _ledger(old, new, witness)
    ledger = _branch("changes", [old_node, new_node, levels[-1][0]], delta)
    steps.append(ledger)
    prior_set, current_set = set(prior[:n]), set(current[:n])
    entered = [k for k in current[:n] if k not in prior_set]
    exited = [k for k in prior[:n] if k not in current_set]
    top, dependencies = [], [ledger]
    for k in current[:n]:
        read, lookup = step(dict(**after, op="lookup", id=k), new_node)
        cell = read["value"]
        check, confirm = step(dict(**after, op="check", id=k, expected=new[k][0]), lookup)
        _require(check["value"] is True and cell == new[k][0], "排名與原值不一致。")
        prior_cell = old[k][0] if k in old else None
        links = [confirm, ledger]
        if k in old:
            compare, both = step(
                dict(
                    **before, op="compare", id=k, other=r["other"], other_source=r["other_source"]
                ),
                old_node,
                confirm,
            )
            _require(
                _json(compare["value"])
                == _json(dict(left=prior_cell, right=cell, changed=prior_cell != cell)),
                "兩表原文核對失敗。",
            )
            links.append(both)
        item = dict(
            id=k,
            value=cell,
            previous=prior_cell,
            difference=(int(cell) - int(prior_cell) if prior_cell is not None else None),
        )
        top.append(item)
        row = _branch("ranked_row", links, item)
        steps.append(row)
        dependencies.append(row)
    value = dict(top=top, entered=entered, exited=exited, **delta)
    if witness:
        _audit(value, steps, prior, current, old, new, n)
    card = catalog()["rank_delta"]
    sources = [left, right]
    root = _branch(
        "rank_delta", dependencies, [_hash(request), card["digest"], a, b, sources, value]
    )
    proof = dict(
        version=_VERSION,
        recipe_sha256=card["digest"],
        request_sha256=_hash(request),
        schema_sha256=[a, b],
        levels=levels,
        steps=steps,
        root=root,
    )
    guide = (
        "已核對新版前 " + str(len(top)) + " 筆及兩版全表異動。changed 按原文字串比較，"
        "difference 是新版整數減前版，新增項目沒有前值。" + _json(value)
    )
    return dict(
        ok=True,
        status="verified",
        value=value,
        sources=sources,
        proof=proof,
        reason="",
        guide=guide,
    )


def _audit(value, steps, prior, current, old, new, n):
    """Check the final projection independently of the producing loop."""
    wanted = ["sort", "check_sort"] * 2 + ["changes"]
    projected = []
    for k in current[:n]:
        wanted.extend(["lookup", "check"])
        a = old[k][0] if k in old else None
        if a is not None:
            wanted.append("compare")
        wanted.append("ranked_row")
        b = new[k][0]
        projected.append(
            dict(id=k, previous=a, value=b, difference=None if a is None else int(b) - int(a))
        )
    _require([s["op"] for s in steps] == wanted, "缺少中間運算。")
    _require(_json(projected) == _json(value["top"]), "前列變化不符。")
    for name, order, previous in [("entered", current, prior), ("exited", prior, current)]:
        diff = set(order[:n]).difference(previous[:n])
        _require(value[name] == [k for k in order if k in diff], "進出排名不符。")


def replay(request, receipt, expected_digest=None):
    """Rebuild every leaf and edge and check exact JSON, optional externally held root."""
    try:
        reference = _build(request, True)
        proof = reference["proof"]
        if expected_digest is not None:
            _require(expected_digest == proof["root"]["digest"], "與另存根指紋不符。")
        _require(type(receipt) is dict and type(receipt.get("proof")) is dict, "缺少回執。")
        for name in ("request_sha256", "recipe_sha256", "levels", "steps", "root"):
            _require(_json(receipt["proof"].get(name)) == _json(proof[name]), "重播不符 " + name)
        _require(
            reference == receipt and _json(reference) == _json(receipt), "交付內容與重播不符。"
        )
        return reference
    except _ERRORS as exc:
        return _unknown(exc)


def verify(request, receipt, expected_digest=None):
    return replay(request, receipt, expected_digest)["ok"]


def run(request):
    try:
        return replay(request, _build(request, False))
    except _ERRORS as exc:
        return _unknown(exc)


def request_from_tree(
    tree,
    left_ref,
    right_ref,
    key,
    field,
    *,
    scope="default",
    limit=3,
    descending=True,
    delimiter=",",
):
    """Expand two current 3.8 references. Rebuild on each live check.

    Returns a portable request. Raises ValueError for stale or partial data,
    following Tree.read. Two file reads do not provide a filesystem transaction.
    """

    def snapshot(ref):
        hit = tree.read(ref, scope)
        length = tree.guide(hit["source"], scope)["end"]
        full = tree.expand(ref, scope, before=length, after=length)
        raw = full["quote"]
        _require(
            full["start"] == 0
            and full["end"] == length
            and full["revision"] == hit["revision"]
            and sha256(raw.encode()).hexdigest() == hit["sha256"],
            "無法還原完整表格。",
        )
        return _json([scope, hit["source"], full["revision"], full["ref"]]), raw

    left, a = snapshot(left_ref)
    right, b = snapshot(right_ref)
    return _options(
        dict(
            op="rank_delta",
            key=key,
            field=field,
            limit=limit,
            descending=descending,
            delimiter=delimiter,
            source=left,
            table=a,
            other_source=right,
            other=b,
        )
    )


def trace(request, receipt, ident, expected_digest=None):
    """Expand one verified record to exact slices and a path through the proof."""
    try:
        verified = replay(request, receipt, expected_digest)
        _require(verified["ok"], verified["reason"])
        r = _options(request)
        proof = verified["proof"]
        evidence, ids = [], set()
        for source, raw in ((r["source"], r["table"]), (r["other_source"], r["other"])):
            rows, _ = _scan(dict(r, table=raw), True)
            ids.update(rows)
            if ident not in rows:
                evidence.append(dict(source=source, present=False))
                continue
            value, (lo, hi, first, last) = rows[ident]
            evidence.append(
                dict(
                    source=source,
                    present=True,
                    value=value,
                    start_byte=lo,
                    end_byte=hi,
                    line_from=first,
                    line_to=last,
                    quote=raw.encode()[lo:hi].decode(),
                )
            )
        _require(ident in ids, "兩份原表都沒有此代號。")
        pos = sorted(ids).index(ident) // 16
        path = []
        for level in proof["levels"]:
            path.append(level[pos]["digest"])
            pos //= 4
        path.extend([proof["steps"][4]["digest"], proof["root"]["digest"]])
        return dict(ok=True, status="verified", id=ident, sources=evidence, path=path)
    except _ERRORS as exc:
        return _unknown(exc)


def impact(request, receipt, other, expected_digest=None):
    """Replace the current snapshot in memory. Always verify before comparing."""
    try:
        prior = replay(request, receipt, expected_digest)
        _require(prior["ok"], prior["reason"])
        revised = dict(request, other=other)
        result = run(revised)
        if not result["ok"]:
            return result
        previous, updated = prior["proof"], result["proof"]
        a, b = prior["value"], result["value"]
        trees = [previous["levels"], updated["levels"]]
        current = {node["digest"] for layer in trees[1] for node in layer}
        retired = [sum(node["digest"] not in current for node in layer) for layer in trees[0]]
        return dict(
            ok=True,
            status="verified",
            receipt=result,
            retired_by_level=retired,
            stale=previous["root"]["digest"] != updated["root"]["digest"],
            changed_outputs=[key for key in a if _json(a[key]) != _json(b[key])],
        )
    except _ERRORS as exc:
        return _unknown(exc)


def _template(request, receipt):
    r = _options(request)
    body = dict(
        ok=True,
        status="verified",
        op="rank_delta",
        version=_VERSION,
        bindings={k: r[k] for k in ("key", "field", *_DEFAULTS)},
        requires=list(_MATERIAL),
        recipe_sha256=catalog()["rank_delta"]["digest"],
        schema_sha256=receipt["proof"]["schema_sha256"],
    )
    return {**body, "digest": _hash(body)}


def compile_template(request, receipt):
    try:
        verified = replay(request, receipt)
        _require(verified["ok"], verified["reason"])
        return _template(request, verified)
    except _ERRORS as exc:
        return _unknown(exc)


def apply_template(template, material, expected_digest=None):
    """Reuse only the table contract. Header order may change. Supply fresh snapshots."""
    try:
        _require(
            type(template) is dict and type(material) is dict and set(material) == set(_MATERIAL),
            "需要模板與本次兩份原表及來源名。",
        )
        _require(expected_digest is None or expected_digest == template["digest"], "模板指紋不符。")
        request = dict(op="rank_delta", **template["bindings"], **material)
        result = run(request)
        _require(result["ok"], result["reason"])
        _require(_json(template) == _json(_template(request, result)), "模板、欄位或版本不同。")
        return result
    except _ERRORS as exc:
        return _unknown(exc)
