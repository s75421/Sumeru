"""Replay verifier cases and relational memory checks in isolated temporary stores."""

import copy
import hashlib
import json
import random
import statistics
import tempfile
from collections import Counter, defaultdict
from pathlib import Path

from sumeru import Memory

from .capture import learn
from .verdict import assess
from .witness import consult

HERE = Path(__file__).resolve().parent


def cases():
    blob = (HERE / "reference.json").read_bytes()
    if (
        hashlib.sha256(blob).hexdigest()
        != "5a48f1aeb0c3bdd5cfebd3f4c7e9d2887a14dc88180e55b8ec841aebb6d00399"
    ):
        raise ValueError("自測題庫與實驗版本不同，需重新確認")
    fixed = json.loads(blob.decode("utf-8-sig"))
    # Construct controls only from previously accepted inputs; keep labels outside x.
    first = next(row["x"] for row in fixed if row["expected"] == "已驗證通過")
    for i, (why, change) in enumerate(
        [
            ("成品指紋錯置", dict(artifact_sha="0" * 64)),
            ("來源指紋錯置", dict(source_sha="0" * 64)),
            ("同名換檔", dict(output=first["output"] + " ")),
            ("輸入被換", dict(data=first["data"] + " ")),
            ("空白識別", dict(job="  ")),
            ("缺工作識別", dict(job=None)),
        ]
    ):
        fixed.append(
            dict(id="T" + str(i), q=why, x={**copy.deepcopy(first), **change}, expected="無法確認")
        )
    return fixed


def replay():
    tests = cases()
    seen = {}
    errors = []
    if len(tests) != 116 or len({t["id"] for t in tests}) != len(tests):
        raise ValueError("測試集不完整")
    for t in tests:
        k = t["id"]
        x = t["x"]
        goal = t["expected"]
        f = hashlib.sha256(json.dumps(x, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
        if seen.setdefault(f, goal) != goal:
            errors.append(k + " 相同條件標籤互斥")
        a, b = assess(copy.deepcopy(x)), assess(copy.deepcopy(x))
        if a != b or a["state"] != goal:
            errors.append(k + " 預期 " + goal + "，實際 " + a["state"])
    return errors


def relations(n=6, seed=91):
    """No expected world facts. Compare projections of paired operations."""
    rng = random.Random(seed)
    stats = Counter()
    fail = []

    def test(k, b):
        stats[k] += 1
        if not b:
            fail.append([i, k])

    with tempfile.TemporaryDirectory(prefix="s35-") as tmp, Memory(Path(tmp) / "rel.db") as app:
        m = app.store
        for i in range(n):
            p = "山谷" + str(i)
            b = "清河" + str(i)
            a1 = "R" + str(rng.randint(10000, 99999))
            a2 = "V" + str(rng.randint(10000, 99999))

            def post(name, text, turn):
                return learn(
                    app, dict(kind="user", text=f"【{name}】" + text, session=p, turn=turn)
                )

            def state(name=p, known=None):
                return sorted(r["value"] for r in m.timeline("代碼", name, known=known)["values"])

            first = post(p, f"代碼是 {a1}。", "1")
            old = state()
            stamp = m.source(first["sid"])["seen"]
            test(
                "有原句且有值",
                bool(old) and m.trace(first["sid"])["quote"] == f"【{p}】代碼是 {a1}。",
            )
            post(p, f"代碼是 {a1}。", "1")
            test(
                "重播不增原件",
                state() == old and m.one("select count(*) from source where project=?", p) == 1,
            )
            post(b, f"專案代碼是 {a1}。", "2")
            test("等義並保留歸屬", bool(old) and state(b) == old)
            post(b, f"更正，代碼改為 {a2}。", "3")
            test("近似案不互換", state() == old and bool(state(b)) and state(b) != old)
            post(p, f"假設代碼是 {a2}。", "4")
            test("假設未取代決定", state() == old)
            post(p, f"更正，代碼改為 {a2}。", "5")
            test(
                "更正前可還原", state(known=stamp) == old and state() == state(b) and state() != old
            )
            new = consult(app, f"【{p}】依我的紀錄，目前的代碼是什麼？")
            test(
                "新值能追溯", bool(new) and [q["值"] for q in new["context"]["原句所記"]] == state()
            )
            food = rng.choice(["烏龍茶", "薑汁豆花", "紙本書", "橄欖色", "海風", "靠窗座位"])

            def values(name):
                return [r["value"] for r in m.timeline("偏好", name)["values"]]

            post(p, "我喜歡" + food + "。", "6")
            before = values(p)
            post(b, "「我喜歡" + food + "」是別人的原話。", "7")
            test("說話者不同", bool(before) and not values(b))
            post(p, "要是我喜歡別的就好了。", "8")
            test("假想不抹除偏好", values(p) == before)
            post(b, "我偏好" + food + "。", "9")
            test("換句話保留核心詞", all(any(food in v for v in values(name)) for name in [p, b]))
            m.add(
                text="第一份說法" + a1,
                project=p,
                kind="user",
                actor="甲",
                claims=[dict(field="地點", op="新增", value=a1)],
            )
            m.add(
                text="第二份說法" + a2,
                project=p,
                kind="user",
                actor="乙",
                claims=[dict(field="地點", op="新增", value=a2)],
            )
            test("不同說法不強選", m.timeline("地點", p)["status"] == "衝突")
    return dict(count=sum(stats.values()), tests=dict(stats), errors=fail, seed=seed)


def performance(app, project=""):
    """Observational only. Do not promote historical actions on counts alone."""
    m = app.store
    groups = defaultdict(dict)
    unseen = Counter()
    for sid, p, subject in m.db.execute(
        """select id,project,subject from source where actor='sumeru_objective' and kind='tool'
        and (?='' or project=?) order by seen desc,id desc limit 3000""",
        (project, project),
    ):
        row = json.loads(m.source(sid)["meta"])
        if row.get("tool") != "sumeru_objective":
            continue
        o = row["observation"]
        tags = tuple(sorted(set(o.get("evidence") or [])))
        if not tags or not o.get("source_sha") or not o.get("artifact_sha256"):
            unseen["缺少規格連結或完整檔案"] += 1
            continue
        if o["outcome"] not in ("已驗證通過", "驗收未通過"):
            unseen["未完整驗收"] += 1
            continue
        key = (p, subject, o.get("condition"), tags, o.get("version"))
        groups[key].setdefault(o["source_sha"], (o["outcome"], sid))
    lines = [
        "個人庫最近 3,000 筆回執內，依同案、對象、工作、規格原件與驗收版本分組。相同輸入只列最後一次可驗結果。",
        "這是使用後的結果，沒有配對對照就無法判定記憶帶來的改善。",
    ]
    for (p, s, c, ids, v), g in groups.items():
        won = sum(a == "已驗證通過" for a, _ in g.values())
        lines.append(
            f"{p} ／ {s} ／ {c}　規格 "
            + "、".join("#" + str(i) for i in ids)
            + f"　驗收 {v}\n　不同輸入 {len(g)} 份　合格 {won}　未過 {len(g) - won}　最近回執 #"
            + str(next(iter(g.values()))[1])
        )
    if not groups:
        lines.append("此範圍沒有能綁定規格及輸入的驗收回執。")
    lines.extend(f"{key}　{count} 筆未列入" for key, count in unseen.items())
    return "\n".join(lines)


def paired(rows, control, variant):
    """Each item has a stable experimental key. Require identical input and rubric."""
    pairs = defaultdict(dict)
    for r in rows:
        if r["arm"] not in (control, variant):
            continue
        k = (r["p"], r["j"])
        if r["arm"] in pairs[k]:
            raise ValueError("duplicate assignment")
        pairs[k][r["arm"]] = r
    if not pairs:
        raise ValueError("empty")
    counts = Counter()
    diff = []
    per = defaultdict(list)
    for key, g in pairs.items():
        a, b = g[control], g[variant]
        if (
            a["input_sha"] != b["input_sha"]
            or a["contract"] != b["contract"]
            or a["model"] != b["model"]
            or (a["q"] != b["q"] and "explicit" not in (control, variant))
        ):
            raise ValueError("unmatched")
        x, y = a["passed"], b["passed"]
        counts["both" if x and y else "help" if y else "hurt" if x else "neither"] += 1
        diff.append(b["ms"] - a["ms"])
        per[key[0]].append(int(y) - int(x))
    delta = counts["help"] - counts["hurt"]
    return dict(
        control=control,
        variant=variant,
        n=len(pairs),
        counts=dict(counts),
        net=delta,
        median_delta=statistics.median(diff),
        by_project=dict(per),
    )


def selftest():
    return run_checks()[1]


def run_checks() -> tuple[bool, str]:
    errors = replay()
    r = relations()
    from .calibration import calibrate

    probes = calibrate()
    return not (errors or r["errors"] or probes["errors"]), (
        f"原件與驗收器對照　{probes['count'] - len(probes['errors'])}/{probes['count']} {'、'.join(probes['errors'])}\n"
        f"驗收題庫　{116 - len(errors)}/116，逐題重播兩次\n非數值關係檢查　{r['count'] - len(r['errors'])}/{r['count']}\n"
        + "\n".join(errors[:10] + [str(x) for x in r["errors"][:10]])
        + "\n通過只代表這些案例沒有發現矛盾，不能證明所有答案正確。"
    )
