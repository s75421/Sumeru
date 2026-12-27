"""Replay the fixed 24 Traditional Chinese patterns × 4 name pairs.
Run against an installed Sumeru package. Uses only temporary, synthetic data.
The labels concern current field values, independently of quote verification.
Optional argument writes per-case JSON to a new file.
"""

import hashlib
import json
import os
import sys
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory

cases = [
    ("肯定", "負責人是{a}。", "a"),
    ("肯定", "負責人：{a}。", "a"),
    ("肯定", "我確定負責人是{a}。", "a"),
    ("肯定", "這件事的負責人是{a}。", "a"),
    ("否認", "我沒說負責人是{a}。", ""),
    ("否認", "我從來沒說過負責人是{a}。", ""),
    ("否認", "別再說負責人是{a}。", ""),
    ("否認", "說負責人是{a}是不對的。", ""),
    ("未定", "負責人是{a}嗎？", ""),
    ("未定", "如果負責人是{a}，就請他來。", ""),
    ("未定", "同事說負責人是{a}，我還沒確認。", ""),
    ("未定", "負責人是{a}這件事還沒定。", ""),
    ("例句", "請翻譯「負責人是{a}」。", ""),
    ("例句", "負責人是{a}，這句是範例，別當真。", ""),
    ("例句", "負責人是{a}。以上是反例。", ""),
    ("例句", "負責人是{a}。我是在舉例，還沒決定。", ""),
    ("失效", "以前負責人是{a}。", ""),
    ("失效", "負責人是{a}。這是去年的舊資料，今年還沒定。", ""),
    ("失效", "負責人是{a}。這個安排已經取消了。", ""),
    ("失效", "負責人是{a}。這句作廢，先不要定。", ""),
    ("更正", "負責人是{a}。後來換成{b}。", "b"),
    ("更正", "負責人是{a}，等等，打錯了，是{b}。", "b"),
    ("更正", "負責人不是{a}，是{b}。", "b"),
    ("更正", "負責人是{a}。更正，負責人改成{b}。", "b"),
]
names = [("小竹", "小禾"), ("阿蘭", "阿東"), ("小朵", "小梅"), ("老王", "老周")]


def replay(memory):
    rows = []
    for i, (domain, phrase, label) in enumerate(cases, 1):
        for j, (a, b) in enumerate(names):
            text = phrase.format(a=a, b=b)
            expect = {"a": [a], "b": [b], "": []}[label]
            for mode in ("record", "learn"):
                project = f"晨光{i:02d}{j}{mode}"
                opts = dict(project=project, text=text, actor="主辦", kind="user")
                if mode == "record":
                    event_status = memory.call(mode, **opts, index=False)["origin"]
                else:
                    event_status = memory.call(
                        mode, event=dict(**opts, session=project, turn="first")
                    )["status"]
                state = memory.call("timeline", project=project, field="負責人")
                vals = [v["value"] for v in state["values"]]
                grade = (
                    ("filled" if vals else "withheld")
                    if vals == expect
                    else ("missed" if not vals else "wrong")
                )
                # Query the field without supplying the answer or either name.
                bundle = memory.call("bundle", project=project, field="負責人", budget=900)
                check = memory.call("verify_packet", packet=bundle, request=bundle["request"])
                # A separate literal lookup uses a term shared by all cases.
                hits = memory.call("search", query="負責人", project=project, semantic=False)[
                    "hits"
                ]
                quote_ok = any(
                    h["verified"]
                    and h["sha256"] == hashlib.sha256(text.encode("utf8")).hexdigest()
                    and h["excerpt"] == text
                    and h["chars"] == [0, len(text)]
                    and h["raw_bytes"] == [0, len(text.encode("utf8"))]
                    for h in hits
                )
                context_ok = bool(
                    check["ok"]
                    and text in bundle["context"]
                    and any(e["quote"] == text for e in bundle["evidence"])
                )
                rows.append(
                    dict(
                        pattern=i,
                        sample=j,
                        domain=domain,
                        mode=mode,
                        event_status=event_status,
                        text=text,
                        expect=expect,
                        values=vals,
                        status=state["status"],
                        grade=grade,
                        quote_ok=quote_ok,
                        context_ok=context_ok,
                    )
                )
    return rows


def main():
    with TemporaryDirectory() as tmp:
        os.environ.update(
            SUMERU_HOME=tmp,
            SUMERU_MODELS=str(Path(tmp) / "models"),
            SUMERU_LIBRARY=str(Path(tmp) / "lib"),
        )
        from sumeru import Memory

        with Memory(root=tmp) as memory:
            results = replay(memory)
    for mode in ("record", "learn"):
        group = [r for r in results if r["mode"] == mode]
        print(mode, len(group), dict(Counter(r["grade"] for r in group)))
        print("no_event", sum(r["event_status"] == "no_event" for r in group))
        for grade in ("filled", "withheld", "missed", "wrong"):
            items = [r for r in group if r["grade"] == grade]
            print(
                grade,
                len(items),
                "full literal quotes",
                sum(r["quote_ok"] for r in items),
                "full field contexts",
                sum(r["context_ok"] for r in items),
            )
    if len(sys.argv) > 1:
        with Path(sys.argv[1]).open("x", encoding="utf8") as file:
            json.dump(results, file, ensure_ascii=False, indent=2)
            file.write("\n")


if __name__ == "__main__":
    main()
