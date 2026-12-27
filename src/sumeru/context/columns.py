"""Make the user's declared column order visible beside the evidence.

The helper never writes output, invents a status code or marks a task complete.
"""

import re

from .decision import fact_point, pieces, target, transition

ORDER = re.compile(
    r"(?:依序(?:是|為)?|順序(?:是|為)?|欄位(?:是|為)?|字段(?:为|是)?)[：:\s]*([^，,、。；\n]{1,16})[，,、]([^、。；\n]{1,48})[、，,]([^。，,、；\n]{1,12})[。；\n]",
    re.I,
)


def guide(q, result):
    fmt = ORDER.search(q)
    if (
        not fmt
        or not re.search("一(?:列|行)|單列|单行", q)
        or re.search("多列|多行|含標題|附標題", q)
    ):
        return result
    key, field = target(q)
    if (
        not key
        or not field
        or fmt[1].strip()
        not in ("代碼", "代号", "代號", "代码", "編號", "單號", "工單", "id", "ID")
    ):
        return result
    if result.get("state") not in ("current", "value", "cancel", "missing"):
        return result
    note = f"按本人要求，第一欄是 {fmt[1]} {key}，第二欄是{fmt[2]}，第三欄是{fmt[3]}。"
    if result["state"] == "current":
        # Re-display a short explicit update only. A table, truncated excerpt
        # or quoted alternative stays with the original question.
        if not re.search("重新確認|改成|更正為|改為|換成|改为", q) or re.search(
            "節錄|摘錄|完整紀錄|如果|假如|以前|上次|舊版|[「『].*改", q
        ):
            return result
        events = [
            fact_point(0, start, stop, line, key, field)
            for start, stop, line in pieces(q[: fmt.start()])
            if key in line and field in line
        ]
        evidence = [e for e in events if e and e.op != "other"]
        state, values = transition(evidence)
        if len(evidence) != 1 or state != "value" or not re.fullmatch(r"[\w.:/-]{1,22}", values[0]):
            return result
        point = evidence[0]
        result = dict(
            result,
            refs=[0],
            kind="columns",
            context=f"本輪指定　{key}｜{field}｜{values[0]}",
            audit=[
                dict(
                    event=0,
                    start=point.start,
                    end=point.end,
                    effect="required",
                    role=point.op,
                    probe="remove",
                    changes=True,
                )
            ],
        )
    if result["state"] == "cancel":
        note += "這筆已暫停，仍須保留代碼和全部欄位。"
    if result["state"] == "missing":
        return result
    return dict(result, context=result["context"] + "\n" + note)
