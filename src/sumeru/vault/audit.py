"""Independent checks on provenance, labels, vectors and passive turns."""

import json

from .integrity import require, sha
from .models import BGE_VERSION, E5_VERSION


def inspect_extras(m):
    require(
        not m.one("""select 1 from source s where not exists(select 1 from visibility where sid=s.id)
             or not exists(select 1 from assignment where sid=s.id) limit 1"""),
        "缺失歷史或分類版本",
    )
    require(
        not m.one(
            """select 1 from labels l where not exists(select 1 from assignment a where (a.sid,a.rev)=(l.sid,l.rev)) limit 1"""
        ),
        "分類版本不符",
    )
    require(
        not m.one("""select 1 from link l join source a on l.a=a.id join source b on l.b=b.id
              where a.project<>b.project limit 1"""),
        "來源關聯範圍不符",
    )
    require(
        not m.one(
            "select 1 from raw where not exists(select 1 from source where source.sha=raw.sha) limit 1"
        ),
        "原件與清單不一致",
    )
    dimensions = {E5_VERSION: 384, BGE_VERSION: 512}
    for version, size in m.db.execute("select distinct model,length(data) from vector"):
        require(
            version in dimensions and size > 0 and size % (4 * dimensions[version]) == 0,
            "向量長度不符",
        )
    sealed = legacy = 0
    if m.one("select 1 from sqlite_master where name='agent37'"):
        sealed_table = m.one("select 1 from sqlite_master where name='seal38'")
        if sealed_table:
            require(
                not m.one(
                    "select 1 from seal38 z left join agent37 a on z.id=a.id where a.id is null limit 1"
                ),
                "接續原件遺失",
            )
        for row in m.db.execute("select * from agent37 where kind in ('user','assistant')"):
            key = m.one("select hash from seal38 where id=?", row["id"]) if sealed_table else None
            if key is None:
                legacy += 1
                continue
            raw = json.dumps(
                [
                    row[k]
                    for k in ("id", "root", "tid", "kind", "body", "project", "model", "at", "ev")
                ],
                ensure_ascii=False,
                separators=(",", ":"),
            )
            require(sha(raw.encode()) == key, "對話原文校驗不符")
            sealed += 1
    return dict(
        turns_verified=sealed,
        turns_without_seal=legacy,
        vector_rows=m.one("select count(*) from vector"),
    )


def audit(m, expected=None):
    from .maintenance import check

    try:
        with m.atomic():
            info = check(m, deep=True)
            if expected is not None:
                require(info["checkpoint"] == expected, "外部摘要不同，請核對新增、遺漏或更動")
            info["complete_text_coverage"] = info["unlocated_pieces"] == 0
            info["complete_turn_coverage"] = info["turns_without_seal"] == 0
            info["snapshot_compared"] = expected is not None
            info["scope"] = (
                "檢查現存原件、可定位片段、欄位、文字索引和現有向量。請另查定位與對話覆蓋，結果不代表說法屬實。"
            )
            return info
    except Exception as exc:
        return {"ok": False, "error": type(exc).__name__, "reason": str(exc)}
