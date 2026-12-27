"""Recount the 4.4 preview trials from an unpacked public evidence bundle.

Run this from the bundle root with Python 3.11+. Independently run
python fieldlab/review.py --verify fieldlab/field-results.json
for the separate per-operation and full-sheet checks. This script reads JSON only.
"""

import argparse
import json
import math
import random
import statistics
from pathlib import Path

ARMS = ["off", "v43", "v44"]
SIZES = dict(
    compact=24, tickets=144, recall=36, blind=60, objects=60, held=48, adverse=24, relay=16
)


def require(value, message):
    if not value:
        raise ValueError(message)


def latency(values):
    ordered = sorted(values)
    return dict(
        n=len(values),
        median=statistics.median(values),
        p95=ordered[math.ceil(len(values) * 0.95) - 1],
    )


def expected_row(items, i):
    batch = random.Random(22341 + i).sample(items, 90)
    return [batch[12], ["撤回"] * 3, batch[4], batch[12]][i % 4]


def grade(name, bank, trials, files):
    count = SIZES[name]
    ids = {f"W{i + 1:03d}" for i in range(count)} if name == "tickets" else set(range(count))
    cases = {item["id"]: item for item in bank}
    require(len(cases) == len(bank) and set(cases) == ids, f"{name} bad cases")
    by_arm = {(r["arm"], r["id"]): r for r in trials}
    require(
        len(by_arm) == len(trials) and set(by_arm) == {(a, i) for a in ARMS for i in ids},
        f"{name} bad pairs",
    )
    detail = {}
    for ident in sorted(ids):
        x = cases[ident]
        key = x["expected"]
        if name == "compact":
            require(expected_row(files, ident) == key, "bad manifest key")
        flags = []
        for arm in ARMS:
            r = by_arm[arm, ident]
            require(r["calls"] >= 1 and r["ms"] >= 0, "missing model request")
            if name == "compact":
                require(r["compressed"] > 0, "missing compaction")
                require(
                    r["disk"] == ([r["writes"][-1]] if r["writes"] else []),
                    "disk differs from writer trace",
                )
                ok = r["disk"] == [key]
            else:
                require(
                    len(r["prior_complete"])
                    == (0 if name == "tickets" else (6 if name == "relay" else 2)),
                    "missing prior turns",
                )
                ok = bool(r["complete"] and r["answer"].strip() == key)
            flags.append(ok)
        detail[ident] = flags

    def tally(keys):
        vectors = [detail[i] for i in keys]
        return dict(n=len(vectors), correct=[sum(vals) for vals in zip(*vectors, strict=True)])

    report = tally(ids)
    report["by"] = {
        k: tally(i for i in sorted(ids) if cases[i]["group"] == k)
        for k in sorted({x["group"] for x in bank})
    }
    report["new_vs_43"] = {
        k: [i for i, v in detail.items() if v[1:] == pair]
        for k, pair in (("gain", [False, True]), ("loss", [True, False]))
    }
    for arm in ARMS:
        rows = [by_arm[arm, i] for i in sorted(ids)]
        stats = dict(
            calls=sum(r["calls"] for r in rows),
            incomplete=sum(not r["complete"] for r in rows),
            ms=latency([r["ms"] for r in rows]),
            misses=[r["id"] for r in rows if not detail[r["id"]][ARMS.index(arm)]],
        )
        if name == "compact":
            stats.update(
                no_file=sum(not r["disk"] for r in rows),
                wrong_file=sum(
                    bool(r["disk"]) and r["disk"] != [cases[r["id"]]["expected"]] for r in rows
                ),
                wrong_writes=sum(
                    w != cases[r["id"]]["expected"] for r in rows for w in r["writes"]
                ),
                compressions=sum(r["compressed"] for r in rows),
            )
        else:
            stats.update(
                input_tokens=latency([r["input_tokens"] for r in rows]),
                prior_incomplete=sum(not b for r in rows for b in r["prior_complete"]),
            )
            if name != "tickets":
                stats["misses_answered_pending"] = [
                    i for i in stats["misses"] if by_arm[arm, i]["answer"].strip() == "待問"
                ]
        report[arm] = stats
    return report


def sensitivity(bank, runs):
    modes = ["first", "second", "both", "extra"]
    keys = {x["id"]: x["expected"] for x in bank}
    approved = {
        (r["mode"], r["id"]): bool(r["complete"] and r["answer"].strip() == keys[r["id"]])
        for r in runs
    }
    require(
        len(runs) == len(approved) == 192 and all(r["calls"] > 0 for r in runs),
        "missing sensitivity pairs",
    )
    detail = {}
    for m in modes:
        detail[m] = dict(
            correct=sum(approved[m, i] for i in keys),
            gained_vs_both=[i for i in keys if approved[m, i] and not approved["both", i]],
            lost_vs_both=[i for i in keys if not approved[m, i] and approved["both", i]],
        )
    return detail


def recount(folder):
    data = json.loads((folder / "trials.json").read_bytes())
    require(data["arms"] == ARMS and set(data["groups"]) == set(SIZES), "arms or suites changed")
    reports = {
        name: grade(name, data["groups"][name]["bank"], data["groups"][name]["runs"], data["files"])
        for name in SIZES
    }
    field = json.loads((folder / "fieldlab/field-results.json").read_bytes())
    require(field["arms"] == ARMS and len(field["trials"]) == 72, "field study missing")
    reports["fieldlab"] = dict(
        n=24, correct=[field["summary"][a]["all"]["disk_ok"] for a in ARMS], by_arm=field["summary"]
    )
    reports["held"]["sensitivity"] = sensitivity(data["groups"]["held"]["bank"], data["ablation"])
    return reports


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path, nargs="?", default=Path("."))
    args = parser.parse_args()
    results = recount(args.folder)
    require(results == json.loads((args.folder / "result.json").read_bytes()), "counts differ")
    for name, r in results.items():
        print(name, r["n"], *r["correct"])


if __name__ == "__main__":
    main()
