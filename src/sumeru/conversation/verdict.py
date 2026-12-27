"""Reference verifier. Assumes trusted run bindings supplied by experiment harness.
No LLM, no write access to jobs, no scanning of model text. Two task formats only.
"""

import csv
import hashlib
import io
import json
import re


def digest(text):
    return hashlib.sha256(text.encode("utf8")).hexdigest()


def unique(pairs):
    if len(dict(pairs)) != len(pairs):
        raise ValueError("duplicate key")
    return dict(pairs)


def decode(s):
    return json.loads(s, object_pairs_hook=unique)


def readtab(s, d=","):
    return list(csv.reader(io.StringIO(s), delimiter=d, strict=True))


def report(x, spec):
    cols = re.fullmatch("輸出欄名依序為 (.+)，對應題號、耗時毫秒、呼叫數。", spec["欄名"])
    keys = cols[1].split(", ") if cols else []
    criteria = {
        "範圍為所有列。": lambda t: True,
        "範圍為只留呼叫數大於零的列。": lambda t: t[2] > 0,
        "範圍為只留呼叫數為零的列。": lambda t: t[2] == 0,
    }
    by = {
        "排序為輸入順序。": lambda t: 0,
        "排序為耗時由長到短。": lambda t: -t[1],
        "排序為耗時由短到長。": lambda t: t[1],
        "排序為題號由小到大。": lambda t: t[0],
    }
    if (
        len(set(keys)) != 3
        or len(keys) != 3
        or spec["範圍"] not in criteria
        or spec["排序"] not in by
    ):
        raise ValueError()
    src = readtab(x["data"])
    if src[0] != ["題號", "毫秒", "工具次數"] or any(len(r) != 3 for r in src):
        raise ValueError()
    target = sorted(
        filter(criteria[spec["範圍"]], (list(map(int, r)) for r in src[1:])), key=by[spec["排序"]]
    )
    if any(not re.fullmatch("[0-9]+", n) for row in src[1:] for n in row):
        raise ValueError()
    try:
        s = x["output"]
        if x["fmt"] in ("csv", "tsv"):
            table = readtab(s, "," if x["fmt"] == "csv" else "\t")
            if table[0] != keys:
                return "欄名或欄位順序不符"
            if any(not re.fullmatch("[0-9]+", c) for r in table[1:] for c in r):
                return "數字格式不符"
            got = [list(map(int, r)) for r in table[1:]]
        else:
            table = (
                decode(s)
                if x["fmt"] == "json"
                else [decode(v) for v in s.splitlines() if v.strip()]
            )
            if type(table) is not list or any(
                type(r) is not dict or list(r) != keys for r in table
            ):
                return "欄名或格式不符"
            got = [list(r.values()) for r in table]
            if any(type(c) is not int for r in got for c in r):
                return "非整數資料"
    except (IndexError, ValueError, csv.Error):
        return "成品無法解析"
    if sorted(got) != sorted(target):
        missing = [r[0] for r in target if r not in got]
        return "列或數值不符" + ("，應有完整題號 " + str(missing) + " 的資料" if missing else "")
    if spec["排序"] != "排序為輸入順序。" and sorted(got, key=by[spec["排序"]]) == got:
        return
    if got != target:
        idx = next(i for i in range(len(got)) if got[i] != target[i])
        return f"排序錯誤，第 {idx + 1} 列應是題號 {target[idx][0]}，實際是 {got[idx][0]}"


def revision(x, spec):
    match = re.fullmatch("狀態依序以 (.+) 代表新增、修改、相同。", spec["狀態"])
    tags = match[1].split("、") if match else []
    scopes = {
        "只交付新增和修改，略過相同。": (0, 1),
        "只交付修改，略過新增和相同。": (1,),
        "只交付相同，略過新增和修改。": (2,),
        "只交付新增，略過相同和修改。": (0,),
    }
    if len(tags) != 3 or len(set(tags)) != 3 or not all(tags) or spec["範圍"] not in scopes:
        raise ValueError()
    src = readtab(x["data"])
    if src[0] != ["file", "old", "new"] or len(src) < 2:
        raise ValueError()
    target = []
    for name, before, after in src[1:]:
        if not re.fullmatch(r"[a-f0-9]{12}", after) or not re.fullmatch(r"[a-f0-9]{12}|-", before):
            raise ValueError()
        k = 0 if before == "-" else 2 if before == after else 1
        if k in scopes[spec["範圍"]]:
            target.append(dict(file=name, status=tags[k]))
    try:
        got = decode(x["output"])
    except ValueError:
        return "稽核檔無法解析"
    if got != target:
        if type(got) is not list:
            return "不是規定的 JSON 陣列"
        if len(got) != len(target):
            return f"納入範圍錯誤，應交 {len(target)} 筆，收到 {len(got)} 筆"
        for i, (item, want) in enumerate(zip(got, target), 1):
            if type(item) is not dict or set(item) != {"file", "status"}:
                return f"第 {i} 筆欄位不符"
            if item["file"] != want["file"]:
                return f"檔案或順序不符，第 {i} 筆錯誤"
            if item["status"] != want["status"]:
                return f"狀態代碼不符，第 {i} 筆應填 " + want["status"][:32]
        return "清單不符"


def primary(x):
    def result(state, reason):
        return dict(
            job=x.get("job"),
            project=x.get("project"),
            state=state,
            reason=reason,
            source_sha=x.get("source_sha"),
            artifact_sha=x.get("artifact_sha"),
            evidence=[
                z.get("source")
                for z in (x.get("rules") if isinstance(x.get("rules"), list) else [])
                if isinstance(z, dict)
            ],
        )

    try:
        if (
            x.get("attempt") == "not_started"
            and x.get("capable") is False
            and x.get("output") is None
        ):
            return result("目前做不到", "本次環境已確認缺必要能力，工作尚未執行")
        if x.get("attempt") == "failed":
            return result("執行失敗", "有失敗回執，本次未完成")
        if x.get("attempt") != "delivered" or x.get("output") is None:
            return result("無法確認", "未取得這次的交件與完整執行結果")
        if (
            not str(x.get("job") or "").strip()
            or not str(x.get("project") or "").strip()
            or digest(x["output"]) != x["artifact_sha"]
            or digest(x["data"]) != x["source_sha"]
        ):
            return result("無法確認", "交件或輸入身分不符，需要重新驗收")
        condition, fields, formats, fn = {
            "報表": ("效能報表", {"欄名", "範圍", "排序"}, {"csv", "tsv", "json", "jsonl"}, report),
            "稽核": ("版本稽核", {"狀態", "範圍"}, {"json"}, revision),
        }[x["kind"]]
        if x["fmt"] not in formats:
            return result("無法確認", "缺少這種成品的驗收器")
        spec = {}
        for rule in x["rules"]:
            if (
                not rule.get("source")
                or rule["project"] != x["project"]
                or rule["condition"] != condition
                or rule["version"] != "v1"
                or rule.get("revoked")
                or rule.get("partial")
            ):
                return result("無法確認", "原件歸屬、版本、有效性或完整性待核")
            k = "範圍" if rule["field"] == "納入範圍" and x["kind"] == "報表" else rule["field"]
            if k not in fields or (k in spec and spec[k] != rule["text"]):
                return result("無法確認", "規格互相矛盾或超過驗收範圍")
            spec[k] = rule["text"]
        if fields - set(spec):
            return result(
                "尚未完整驗收",
                "已交件，缺少可核對的規格「" + "、".join(sorted(fields - set(spec))) + "」",
            )
        error = fn(x, spec)
        return (
            result("驗收未通過", error) if error else result("已驗證通過", "僅限本次成品及所列規格")
        )
    except (AttributeError, TypeError, KeyError, ValueError, IndexError, csv.Error, RecursionError):
        return result("無法確認", "輸入或規格無法核對")


def assess(x):
    from .second import check

    if not isinstance(x, dict):
        return dict(state="無法確認", reason="工作資料不完整")
    try:
        r = primary(x)
    except Exception:
        return dict(state="無法確認", reason="主檢未完成")
    a = r["state"]
    if a not in ("已驗證通過", "驗收未通過"):
        return r
    try:
        b = check(x)
    except Exception:
        b = None
    r["independent"] = [a, ("已驗證通過" if b else "驗收未通過") if b is not None else "無法確認"]
    if len(set(r["independent"])) > 1:
        r.update(state="無法確認", reason="兩次檢查未能一致確認，請核對原始輸入和規格")
    return r
