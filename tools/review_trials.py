"""Score the exported public Sumeru 4.1 trial JSON without a model or installed package."""

import json
import sys
from pathlib import Path


def passed(case, side):
    result = case[side]
    if case["trial"] == "ticket":
        return bool(
            result["complete"] and result["calls"] and result["text"].strip() == case["key"]
        )
    return result["file"] == [case["key"]]


def review(data):
    if len(set(r["id"] for r in data)) != len(data):
        raise ValueError("Duplicate case")
    for trial, count in (("ticket", 144), ("field", 24), ("live", 36)):
        group = [r for r in data if r["trial"] == trial]
        if len(group) != count:
            raise ValueError(f"Missing pairs in {trial}")
        for name in ["", *dict.fromkeys(r["group"] for r in group)]:
            rows = [r for r in group if not name or r["group"] == name]
            pairs = [(passed(r, "off"), passed(r, "on")) for r in rows]
            print(
                f"{trial} {name or 'all'}  n={len(pairs)}",
                "off",
                sum(x for x, _ in pairs),
                "on",
                sum(y for _, y in pairs),
                "gains",
                pairs.count((False, True)),
                "losses",
                pairs.count((True, False)),
            )


if __name__ == "__main__":
    review(json.loads(Path(sys.argv[1]).read_text(encoding="utf8"))["pairs"])
