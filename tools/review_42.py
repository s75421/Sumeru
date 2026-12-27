"""Re-score the independent observations in Sumeru-4.2.0-trials.zip offline."""

import csv
import io
import json
import sys
from collections import Counter
from pathlib import Path
from zipfile import ZipFile

ARMS = ["off", "v41", "v42"]
GROUPS = {
    "compact": 24,
    "live": 36,
    "write": 18,
    "damage": 6,
    "tickets": 144,
    "novel": 24,
    "ablate": 36,
}
VARIANTS = ["selected", "omit", "old", "neighbour", "stale_only", "reversed"]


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
        arms = VARIANTS if group == "ablate" else ARMS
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
            a, b = (0, i + 1) if group == "ablate" else (i, len(arms) - 1)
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
        if group in ("compact", "live", "write", "damage"):
            states = Counter()
            for case in items:
                obs = case["runs"]["v42"]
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
    data = read(Path(sys.argv[1] if len(sys.argv) > 1 else "Sumeru-4.2.0-trials.zip"))
    for name, part in evaluate(data).items():
        print(name, part["n"], dict(zip(VARIANTS if name == "ablate" else ARMS, part["correct"])))
        print(part["pairs"], part.get("receipts", ""))
