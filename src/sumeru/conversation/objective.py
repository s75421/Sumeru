"""Independent artifact checks. Only host observations, no assistant output."""

import hashlib
import json
import re
from pathlib import Path

from .capture import learn
from .policy import contextual, literal_request
from .verdict import assess, digest


def canonical(z):
    return json.dumps(z, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def verify(app, v, paused=False):
    p = v["project"]
    sub = v.get("subject") or "預設"
    sid = v["session"]
    tid = v["turn"]
    job = digest(canonical([sid, tid, v["call"]]))
    review = dict(
        job=job, project=p, state="無法確認", reason="未取得完整驗收資料", checker="3.7.0"
    )
    ctx = v.get("context") or {}
    review.update(
        spec_sha=digest(canonical(ctx)),
        subject=sub,
        artifact_sha=v.get("sha"),
        source_sha=v.get("src"),
    )
    exact = literal_request(v["q"])
    if v.get("failure"):
        review.update(state="執行失敗", reason="本回合的檔案寫入失敗，不能用舊檔代替")
    elif v.get("ambiguous"):
        review.update(reason="多個輸入、輸出或後續操作，無法確認最後交件")
    elif not v.get("sha"):
        review.update(reason="缺少可核實的本次寫入回執")
    elif exact and not paused:
        path = Path(exact[2].strip(' 「」"'))
        dest = Path(v.get("path") or "")
        if (
            not path.is_absolute()
            or path != dest
            or "output" not in v
            or digest(v["output"]) != v["sha"]
        ):
            review.update(reason="指定位置或檔案內容無法核對")
        else:
            good = exact[1] == v["output"]
            review.update(
                state="已驗證通過" if good else "驗收未通過",
                reason="指定位置與逐字內容相符" if good else "內容與指定原文不同，包含換行與空白",
                metrics=["指定路徑", "逐字內容"],
                source_sha=digest(exact[1]),
                spec_sha=digest(v["q"]),
            )
    elif not ctx or paused:
        review.update(state="尚未完整驗收", reason="已寫入，沒有本回合適用的完整驗收規格")
    elif v.get("data") is None:
        review.update(state="尚未完整驗收", reason="已寫入，未取得可獨立比對的完整輸入")
    else:
        now = contextual(app, dict(text=v["q"]))
        if not now or now["context"] != ctx or ctx.get("專案") != p or ctx.get("對象") != sub:
            review.update(reason="規格或歸屬已變動，原回執不適用")
        else:
            e = now["evidence"][0]
            kind = {"效能報表": "報表", "版本稽核": "稽核"}.get(e["condition"])
            ext = v.get("fmt", "")
            if (
                not kind
                or not re.search(r"(?<![a-zA-Z])" + re.escape(ext) + r"$", e["method"], re.I)
                or ext not in ("csv", "tsv", "jsonl", "json")
            ):
                review.update(state="尚未完整驗收", reason="已寫入，這類工作或格式尚無對應驗收器")
            else:
                rules = [
                    dict(
                        field=r["檢查項目"],
                        text=r["驗收標準"].removeprefix("匯入規約，"),
                        condition=r["條件"],
                        version=r["版次"] or ("v1" if e["tool"] == "使用者明示" else ""),
                        source=r["原件"],
                        project=p,
                    )
                    for r in ctx["驗收標準"]
                ]
                result = assess(
                    dict(
                        job=job,
                        project=p,
                        attempt="delivered",
                        kind=kind,
                        fmt=ext,
                        rules=rules,
                        source_sha=v["src"],
                        artifact_sha=v["sha"],
                        data=v["data"],
                        output=v["output"],
                    )
                )
                review.update(result)
                if result.get("state") in ("已驗證通過", "驗收未通過"):
                    from .focus import counters

                    review.update(counters(v, rules, kind))
                if e["tool"] == "使用者明示":
                    review["reason"] = "按使用者明示規格，" + review["reason"]
                review["metrics"] = [r["field"] for r in rules]
    # Persist compact current-run provenance. No file contents, paths or generated answers in the receipt.
    review["scope"] = "僅限本次檔案與列明項目，未獨立證實資料來源是否符合原始目的"
    if exact:
        review["scope"] = "僅核對指定文字與位置"
    if review["state"] == "已驗證通過" and not exact:
        review["reason"] = "兩種算法核對一致，僅限本次成品及列明規格。目的與來源另核。"
    obs = dict(
        checks=review.get("independent"),
        scope=review["scope"],
        method="驗收" + v.get("fmt", "").upper(),
        condition=(ctx.get("驗收標準") or [{}])[0].get("條件"),
        outcome=review["state"],
        reason=review["reason"],
        sample=job,
        artifact_sha256=review.get("artifact_sha"),
        source_sha=review.get("source_sha"),
        spec_sha=review["spec_sha"],
        version="3.7.0",
        evidence=review.get("evidence", []),
        metrics=review.get("metrics", []),
    )
    from .focus import annotate

    annotate(obs, v, review)
    tx = learn(
        app,
        dict(
            kind="tool",
            session=sid,
            turn=tid,
            call="objective-" + v["call"],
            tool="sumeru_objective",
            project=p,
            subject=sub,
            actor="sumeru_objective",
            text=canonical(obs),
            observation=obs,
        ),
    )
    review.update(sid=tx["sid"])
    return review


def recent(app, project="", limit=100):
    from sumeru.vault.clock import iso

    m = app.store
    out = []
    for (sid,) in m.db.execute(
        """select id from source where kind='tool' and actor='sumeru_objective'
            and (?='' or project=?) order by seen desc,id desc limit ?""",
        (project, project, min(500, max(1, int(limit)))),
    ):
        s = m.source(sid)
        meta = json.loads(s["meta"])
        if meta.get("tool") != "sumeru_objective":
            continue
        r = meta["observation"]
        out.append(
            dict(
                sid=sid,
                project=s["project"],
                subject=s["subject"],
                time=iso(s["seen"])[:19].replace("T", " "),
                **r,
            )
        )
    return out


def match_file(record, path):
    if not record.get("artifact_sha256"):
        return "這筆回執沒有成品指紋，無法確認。"
    with Path(path).open("rb") as f:
        actual = hashlib.file_digest(f, "sha256").hexdigest()
    if record["artifact_sha256"] != actual:
        return "檔案內容不同。舊回執不適用，這份需要重新驗收。"
    return "檔案內容相符。當時的判定為「" + record["outcome"] + "」，此比對不代表今天的規格仍相同。"
