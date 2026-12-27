"""Dissimilar check: count row multisets, check adjacent order and file transitions.
No dependency on the original verifier, generated answer or known test outputs."""

import csv
import hashlib
import io
import json
import re
from collections import Counter


def check(x):
    if not isinstance(x, dict):
        return None
    for key, d in [("data", "source_sha"), ("output", "artifact_sha")]:
        s = x.get(key)
        if not isinstance(s, str) or hashlib.sha256(s.encode()).hexdigest() != x.get(d):
            return None
    if x.get("attempt") != "delivered" or not x.get("project") or not x.get("job"):
        return None
    rev = x["kind"] == "稽核"
    if x["kind"] not in ("稽核", "報表"):
        return None
    cfg = {}
    for r in x["rules"]:
        if (
            r.get("revoked")
            or r.get("partial")
            or not r.get("source")
            or r["project"] != x["project"]
            or r["condition"] != ("版本稽核" if rev else "效能報表")
            or r["version"] != "v1"
        ):
            return None
        k = "範圍" if not rev and r["field"] == "納入範圍" else r["field"]
        if cfg.setdefault(k, r["text"]) != r["text"]:
            return None
    if set(cfg) != ({"範圍", "狀態"} if rev else {"範圍", "欄名", "排序"}):
        return None
    rows = csv.reader(io.StringIO(x["data"], newline=""), strict=True)
    if next(rows, None) != (["file", "old", "new"] if rev else ["題號", "毫秒", "工具次數"]):
        return None
    src = list(rows)
    if any(len(a) != 3 for a in src):
        return None

    def parse(s):
        def obj(items):
            if len(dict(items)) != len(items):
                raise ValueError()
            return dict(items)

        return json.loads(s, object_pairs_hook=obj)

    dest = x["output"]
    fmt = x["fmt"]
    if rev:
        if not src or fmt != "json":
            return None
        rule = cfg["狀態"]
        if not rule.startswith("狀態依序以 ") or not rule.endswith(" 代表新增、修改、相同。"):
            return None
        tags = rule.removeprefix("狀態依序以 ").removesuffix(" 代表新增、修改、相同。").split("、")
        if len(tags) != 3 or len(set(tags)) != 3 or not all(tags):
            return None
        scope = {
            "只交付新增和修改，略過相同。": "AM",
            "只交付修改，略過新增和相同。": "M",
            "只交付相同，略過新增和修改。": "K",
            "只交付新增，略過相同和修改。": "A",
        }[cfg["範圍"]]
        if any(
            not name.strip()
            or not re.fullmatch("[0-9a-f]{12}", new)
            or not re.fullmatch("-|[0-9a-f]{12}", old)
            for name, old, new in src
        ):
            return None
        try:
            items = parse(dest)
        except ValueError:
            return False
        if type(items) is not list:
            return False
        pos = 0
        for name, old, new in src:
            t = "K" if new == old else "M" if old != "-" else "A"
            if t not in scope:
                continue
            if pos >= len(items) or items[pos] != {"status": tags["AMK".index(t)], "file": name}:
                return False
            pos += 1
        return pos == len(items)
    fields = (
        cfg["欄名"]
        .removeprefix("輸出欄名依序為 ")
        .removesuffix("，對應題號、耗時毫秒、呼叫數。")
        .split(", ")
    )
    if len(fields) != 3 or len(set(fields)) != 3 or not all(f.strip() for f in fields):
        return None
    if any(not v.isascii() or not v.isdecimal() for row in src for v in row):
        return None
    target = []
    fil = {
        "範圍為所有列。": None,
        "範圍為只留呼叫數大於零的列。": True,
        "範圍為只留呼叫數為零的列。": False,
    }[cfg["範圍"]]
    for row in src:
        row = tuple(map(int, row))
        if fil is None or bool(row[2]) == fil:
            target.append(row)
    idx, sign = {
        "排序為輸入順序。": (None, 0),
        "排序為耗時由短到長。": (1, 1),
        "排序為耗時由長到短。": (1, -1),
        "排序為題號由小到大。": (0, 1),
    }[cfg["排序"]]
    try:
        actual = []
        if fmt in ("csv", "tsv"):
            it = csv.reader(
                io.StringIO(dest, newline=""), delimiter="," if fmt == "csv" else "\t", strict=True
            )
            if next(it, None) != fields:
                return False
            for row in it:
                if len(row) != 3 or any(not v.isascii() or not v.isdecimal() for v in row):
                    return False
                actual.append(tuple(map(int, row)))
        elif fmt in ("jsonl", "json"):
            it = (
                parse(dest) if fmt == "json" else [parse(z) for z in dest.splitlines() if z.strip()]
            )
            if type(it) is not list:
                return False
            for obj in it:
                if (
                    type(obj) is not dict
                    or list(obj) != fields
                    or any(type(v) is not int for v in obj.values())
                ):
                    return False
                actual.append(tuple(obj.values()))
        else:
            return None
    except (csv.Error, ValueError):
        return False
    if idx is None:
        return actual == target
    return Counter(actual) == Counter(target) and all(
        sign * (b[idx] - a[idx]) >= 0 for a, b in zip(actual, actual[1:])
    )
