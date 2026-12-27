"""Re-score the independent observations in Sumeru-4.3.0-trials.zip offline."""

import csv
import io
import json
import sys
from collections import Counter
from pathlib import Path
from zipfile import ZipFile

ARMS = ["off", "v42", "v43"]
GROUPS = {
    "compact": 24,
    "live": 36,
    "write": 18,
    "damage": 6,
    "tickets": 144,
    "novel": 24,
    "blind": 60,
    "talk": 24,
    "objects": 60,
    "reserve": 36,
    "probe": 24,
}
VARIANTS = ["raw", "latest", "plain", "before", "card", "short", "none"]


def score(case, observed):
    """Grade the actual CSV separately from the reply, even if the reply says saved."""
    if isinstance(case["key"], list):
        if observed["csv"] is None:
            return False
        try:
            reader = csv.reader(
                io.StringIO(observed["csv"].removeprefix("\ufeff"), newline=""), strict=True
            )
            return list(reader) == [case["key"]]
        except csv.Error:
            return False
    return bool(observed["completed"]) and observed["answer"].strip() == case["key"]


def evaluate(data):
    result = {}
    if set(data) != set(GROUPS):
        raise ValueError("incomplete set of trials")
    for group, n in GROUPS.items():
        items = data[group]
        arms = VARIANTS if group == "probe" else ARMS
        if len(items) != n or len({x["id"] for x in items}) != n:
            raise ValueError(group)
        details = {}
        for case in items:
            runs = case["runs"]
            if set(runs) != set(arms) or not all(r["calls"] > 0 for r in runs.values()):
                raise ValueError(case["id"])
            if group == "compact" and not all(r["compressions"] > 0 for r in runs.values()):
                raise ValueError("no compression")
            details[case["id"]] = [score(case, runs[k]) for k in arms]
        scores = list(details.values())
        pairs = []
        for i in range(len(arms) - 1):
            a, b = (0, i + 1) if group == "probe" else (i, len(arms) - 1)
            pairs.append(
                dict(
                    base=arms[a],
                    other=arms[b],
                    gain=sum(not s[a] and s[b] for s in scores),
                    loss=sum(s[a] and not s[b] for s in scores),
                )
            )
        result[group] = dict(
            n=n, correct=list(map(sum, zip(*scores))), pairs=pairs, details=details
        )
        if group in ("novel", "blind", "talk", "objects", "reserve"):
            for arm in arms:
                bad = [case for case in items if not score(case, case["runs"][arm])]

                def deferred(case):
                    run = case["runs"][arm]
                    if group == "talk":
                        return (
                            run["csv"] is not None
                            and run["csv"].strip() == case["key"][0] + ",待問"
                        )
                    return run["answer"].strip() == "待問"

                result[group].setdefault("misses", {})[arm] = sum(map(deferred, bad))
                result[group].setdefault("other_errors", {})[arm] = [
                    case["id"] for case in bad if not deferred(case)
                ]
        if group == "objects":
            for name in ("before_open_fields", "first_open_fields"):
                if not all(case["pilot"][name]["calls"] for case in items):
                    raise ValueError("missing pilot observation")
                result[group].setdefault("pilots", {})[name] = sum(
                    score(case, case["pilot"][name]) for case in items
                )
        if group == "reserve":
            if {int(case["id"]) for case in items} != set(range(n)):
                raise ValueError("missing paraphrase")
            for arm in [*arms, "retest"]:
                outcomes = {}
                for case in items:
                    i = int(case["id"])
                    if case["form"] != ("direct", "rephrased")[i % 2]:
                        raise ValueError(case["id"])
                    outcomes[i] = (
                        case["key"],
                        case["prompt"][:2],
                        score(case, case["retest"] if arm == "retest" else case["runs"][arm]),
                    )
                for i in range(0, n, 2):
                    if outcomes[i][:2] != outcomes[i + 1][:2]:
                        raise ValueError("different source or key")
                direct = [outcomes[i][2] for i in range(0, n, 2)]
                loose = [outcomes[i][2] for i in range(1, n, 2)]
                result[group].setdefault("forms", {})[arm] = dict(
                    direct=sum(direct),
                    rephrased=sum(loose),
                    both=sum(a and b for a, b in zip(direct, loose)),
                    lost=sum(a and not b for a, b in zip(direct, loose)),
                    gained=sum(b and not a for a, b in zip(direct, loose)),
                )
        if group in ("compact", "live", "write", "damage"):
            states = Counter()
            for case in items:
                obs = case["runs"]["v43"]
                same = score(case, obs)
                top = obs["answer"].splitlines()[0] if obs["answer"] else ""
                state = (
                    "pass"
                    if top.startswith("須彌芥獨立驗收　已讀回")
                    else "mismatch"
                    if top.startswith("須彌芥獨立驗收　驗收未通過")
                    else "unverified"
                    if top.startswith("須彌芥獨立驗收")
                    else "absent"
                )
                states[state] += 1
                if state == "pass" and not same:
                    states["false_pass"] += 1
            result[group]["receipts"] = dict(states)
    return result


def read(path):
    with ZipFile(path) as z:
        if z.getinfo("trials.json").file_size > 16_000_000:
            raise ValueError("unexpected size")
        return json.loads(z.read("trials.json"))


if __name__ == "__main__":
    data = read(Path(sys.argv[1] if len(sys.argv) > 1 else "Sumeru-4.3.0-trials.zip"))
    for name, part in evaluate(data).items():
        print(name, part["n"], dict(zip(VARIANTS if name == "probe" else ARMS, part["correct"])))
        print(
            part["pairs"], part.get("receipts", ""), part.get("pilots", ""), part.get("forms", "")
        )
