import json


def explain(op, req, r):
    """The caller must first obtain a verified result. A materialized value removes sub-tasks."""
    if not r.get("ok"):
        return r.get("reason", "無法核對")
    if op == "sort":
        order = "大到小" if req.get("descending") else "小到大"
        return (
            "已按「"
            + req["field"]
            + "」從"
            + order
            + "排完並核對，同分維持原順序。下列就是排好的「"
            + req["key"]
            + "」，無需再排序。\n"
            + json.dumps(r["value"], ensure_ascii=False, separators=(",", ":"))
        )
    return r["guide"]
