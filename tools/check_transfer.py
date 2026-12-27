"""Test your own conversation examples offline. Run with an installed Sumeru wheel.

A record has history (an array of user statements), question (text) and
expected (a literal string, or JSON null when no value should be surfaced).
Only the scoped selector runs. This does not test a model or write a vault.
"""

import argparse
import json
from collections import Counter
from pathlib import Path
from random import Random

from sumeru.context.decision import decide


def samples(n=100):
    """Vary unrelated labels, units and the ordering of controlled changes."""
    gen = Random(182735)
    chars = "竹嶺霧弦角窗斗奇纖燈影度枝料翅雲階束面條圖紋花刻石"
    for i in range(n):
        k = f"RK-{i + 101}"
        header = f"【Check {i + 10}】"
        label, neighbor, other = ("".join(gen.sample(chars, 5)) for _ in range(3))
        v, w, z = gen.sample(range(100, 10000), 3)
        unit = gen.choice([" mm", " 個", " kg", "%", " 層"])
        a, b, c = [str(t) + unit for t in (v, w, z)]

        def row(field, value, op="是", code=k):
            return f"{header}{code} 的{field}{op}{value}。"

        def case(test, history, expected, field=label, when="最後", code=k):
            return dict(
                name=test,
                history=history,
                expected=expected,
                question=f"{header}{code} 的{field}{when}是多少？",
            )

        first = row(label, a)
        change = row(label, b, "改成")
        peer = row(neighbor, c)
        other_id = row(label, c, code=k + "1")
        yield case("change", [first, change], b)
        yield case("old", [first, change], a, when="更改前")
        yield case("missing", [first, peer], None, field=other)
        yield case("new name", [peer, first], c, field=neighbor)
        yield case("neighbour before", [peer, first, other_id, change], b)
        yield case("neighbour after", [first, change, other_id, peer], b)
        yield case("near ID", [first, change, other_id], c, code=k + "1")
        yield case("conflict", [first, row(label, c)], None)
        yield case("reverse conflict", [row(label, c), first], None)
        yield case("uncertain", [first, row(label, b, "可能改成")], None)
        yield case("withdrawn", [first, f"{header}{k} 的{label}撤回。"], "撤回")
        yield case("new project", [first, change.replace(header, "【somewhere else】")], a)


def check(item):
    history = item["history"]
    expected = item["expected"]
    question = item["question"]
    if not isinstance(history, list) or not all(isinstance(x, str) for x in history):
        raise ValueError("history must be a list of user messages")
    if not isinstance(question, str) or not (expected is None or isinstance(expected, str)):
        raise ValueError("question must be text and expected must be text or null")
    packet = decide(question, list(enumerate(history, 1))) or {}
    reading = packet.get("reading") or {}
    value = reading.get("value")
    # A free-text excerpt is not proof that the selector withheld a value.
    if not reading and packet.get("context") and packet.get("kind") not in {"spoken", "uncertain"}:
        return "inspect_excerpt"
    if expected is None:
        return "withheld" if not reading else "unexpected_value"
    if not reading:
        return "missed"
    if value != expected:
        return "wrong_value"
    if packet.get("state") == "cancel":
        return "matched"
    event = reading["event"]
    if not 1 <= event <= len(history):
        return "missing_reference"
    row = history[event - 1]
    if not any(
        r.get("event") == event and value in row[r["start"] : r["end"]]
        for r in packet.get("audit", [])
    ):
        return "missing_reference"
    return "matched"


def signal(packet):
    """Separate assertions from other excerpts or an absence of evidence."""
    reading = packet.get("reading")
    if not reading:
        return None
    return packet.get("state"), reading["value"]


def compare(item):
    """Caller, not Sumeru, asserts that both questions refer to the same fact."""
    questions = item["questions"]
    if (
        not isinstance(questions, list)
        or len(questions) != 2
        or not all(isinstance(q, str) for q in questions)
    ):
        raise ValueError("questions must contain two texts")
    history = item["history"]
    if not isinstance(history, list) or not all(isinstance(s, str) for s in history):
        raise ValueError("history must contain user statements")
    records = list(enumerate(history, 1))
    left, right = (decide(q, records) or {} for q in questions)
    a, b = map(signal, (left, right))
    if a is None and b is None:
        return "inconclusive"
    if a is None or b is None:
        return "one_sided"
    if a != b:
        return "different_values"
    if left["refs"] != right["refs"]:
        return "different_sources"
    return "stable_only"


def compare_all(items):
    counts = Counter()
    for idx, item in enumerate(items, 1):
        status = compare(item)
        counts[status] += 1
        print(f"row {idx}    {status}")
    if not counts:
        raise ValueError("No pairs.")
    print(json.dumps(dict(pairs=sum(counts.values()), observations=counts)))
    return int(bool(set(counts) - {"stable_only"}))


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--cases", type=Path, help="Local UTF-8 JSON array. No uploads.")
    ap.add_argument("--sets", type=int, default=100, help="Number of generated groups")
    ap.add_argument(
        "--pairs", type=Path, help="Two questions about the same fact. No expected answer."
    )
    args = ap.parse_args()
    if args.pairs:
        if args.cases:
            ap.error("Choose either --pairs or --cases.")
        return compare_all(json.loads(args.pairs.read_text("utf-8-sig")))
    if args.sets < 1:
        ap.error("Use a positive number of groups.")
    items = json.loads(args.cases.read_text("utf-8-sig")) if args.cases else samples(args.sets)
    count = Counter()
    for idx, item in enumerate(items, 1):
        status = check(item)
        count[status] += 1
        if status not in {"matched", "withheld"} and (args.cases or idx <= 24):
            print(f"row {idx}    {status}")
    if not count:
        ap.error("No cases.")
    print(json.dumps(dict(cases=sum(count.values()), outcomes=count)))
    return 1 if set(count) - {"matched", "withheld"} else 0


if __name__ == "__main__":
    raise SystemExit(main())
