"""One-turn projection supplied by a host. No agent text, inference or write access needed."""

import json
import re
from dataclasses import dataclass, field

from .client import sha

PARAMS = ("record", "column", "value")
LABEL = "須彌芥獨立驗收　"


def _token(value):
    if type(value) not in (type(None), str, int, float, bool):
        raise ValueError("expected scalar")
    return json.dumps(value, ensure_ascii=False, allow_nan=False)


def capture(snapshot, key):
    """Fingerprint only the host-selected projection. Never keep its data in the ledger."""
    rows = snapshot()
    if not isinstance(rows, (list, tuple)) or not rows or not isinstance(rows[0], dict):
        raise ValueError("provide a nonempty table")
    names = list(rows[0])
    if len(names) < 2 or len(names) > 64 or len(names) * len(rows) > 8192:
        raise ValueError("provide a smaller projection")
    key = key if key is not None else names[0]
    if key not in names or not all(_name(n) for n in names):
        raise ValueError("invalid schema")
    columns = [k for k in names if k != key]
    cells, seen = {}, set()
    budget = 1048576
    for row in rows:
        if not isinstance(row, dict) or row.keys() != rows[0].keys():
            raise ValueError("row layout changed")
        obj = row[key]
        if not _name(obj) or obj in seen:
            raise ValueError("invalid or duplicate object")
        seen.add(obj)
        for col in columns:
            text = _token(row[col])
            budget -= len(text.encode())
            if budget < 0:
                raise ValueError("provide a smaller projection")
            cells[obj, col] = sha(text)
    return cells, columns, key


def _name(v):
    return type(v) is str and bool(v.strip()) and len(v) <= 128


def locate(cells, question, focus):
    # Resolve a short label only outside a longer label on the same span.
    # An embedded prefix of an unrelated code is not a separate object ID.
    objects = {
        r
        for r in {r for r, _ in cells}
        if r in question
        and re.search(r"(?<![a-zA-Z0-9_-])" + re.escape(r) + r"(?![a-zA-Z0-9_-])", question)
    }
    labels = {c for _, c in cells}
    pattern = "|".join(re.escape(c) for c in sorted(labels, key=len, reverse=True))
    columns = set(re.findall(pattern, question))
    if focus:
        pair = (focus["object_id"], focus["field"])
        if objects - {pair[0]} or columns - {pair[1]}:
            return None
        return pair if pair in cells else None
    if len(objects) == len(columns) == 1:
        return next(iter(objects)), next(iter(columns))


@dataclass
class Watch:
    snapshot: object
    tool: str
    key: str | None
    params: tuple
    before: dict | None = None
    target: tuple | None = None
    attempts: dict = field(default_factory=dict)

    def begin(self, question, focus):
        try:
            self.before, cols, self.key = capture(self.snapshot, self.key)
            self.target = locate(self.before, question, focus)
            if self.target:
                return dict(work_point=list(self.target), fields=cols)
        except Exception:
            self.before = None
        return {}

    def brief(self):
        # This is neither an instruction to edit nor a prefilled answer.
        if self.target is None:
            return ""
        where = dict(zip(self.params[:2], self.target, strict=True))
        return (
            "本輪工作位置 "
            + json.dumps(where, ensure_ascii=False, separators=(",", ":"))
            + "。依本輪要求判斷內容，位置本身不代表已定案。需要修改且有依據時，先呼叫 "
            + self.tool
            + "，依實際結果回覆。"
        )

    def observe(self, call, tool, args, status, result):
        if tool != self.tool:
            return
        if call in self.attempts:
            self.attempts[call] = None
            return
        self.attempts[call] = None
        if type(result) is str and result.lstrip().startswith("{"):
            try:
                result = json.loads(result)
            except (ValueError, RecursionError):
                return
        if isinstance(result, dict) and (
            result.get("success") is False or result.get("error") or result.get("ok") is False
        ):
            return
        try:
            obj, col, val = (args[k] for k in self.params)
            if status == "ok" and _name(obj) and _name(col):
                self.attempts[call] = ((obj, col), sha(_token(val)))
        except (KeyError, ValueError, TypeError):
            pass

    def result(self):
        """Compare independently captured cells with actual invocation arguments."""
        if self.before is None:
            return "unverified", "沒有可靠的操作前狀態。"
        try:
            after, _, _ = capture(self.snapshot, self.key)
        except Exception:
            return "unverified", "無法讀回同一份工作資料。"
        changes = {
            k for k in self.before.keys() | after.keys() if self.before.get(k) != after.get(k)
        }
        if not changes:
            if not self.attempts:
                return "no_call", "未觀察到指定工具的編輯回條，讀回資料與原來相同。"
            return "unchanged", "有編輯回條，讀回資料沒有改變。"
        if self.target and changes - {self.target}:
            return "other_change", "讀回時有其他位置變動，請核對。"
        if not self.attempts or self.target is None:
            return "unverified", "資料有變動，無法核實本輪操作或位置。"
        # A later error, parallel edits or an unobserved change cannot inherit an earlier success.
        if len(self.attempts) == 1 and next(iter(self.attempts.values())) == (
            self.target,
            after.get(self.target),
        ):
            return "changed", "指定位置已變，讀回值符合本次送值。內容是否正確仍須核對。"
        return "unverified", "資料有變動，無法和單次操作相互核實。"


def conclude(record):
    watch = record.get("watch")
    if watch:
        status, message = watch.result()
    elif (record.get("decision") or {}).get("kind") == "work" and not record.get("delivery"):
        status = "unverified"
        message = (
            "已提供歷史原話，本輪沒有外部工具回條可證明操作。"
            if not record.get("tool_seen")
            else "已提供歷史原話，有工具回條，未讀回成品。"
        )
    else:
        return
    record["objective"] = dict(state=status, reason=message)
    record["work_status"] = status
    return LABEL + "[" + status + "] " + message
