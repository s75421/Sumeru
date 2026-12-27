"""Explain past decisions in the selected local vault, with visibility rechecked."""

import json

from sumeru.conversation.ledger import active_row
from sumeru.conversation.seals import trust

OBSERVED = {
    "exact": "原答只回了對應值",
    "mentioned": "原答提到該值，未判定含義",
    "abstained": "有依據，模型仍答不確定",
    "different": "未看到對應值，需人工核對",
    "changed": "原件或條件已變，無法核對",
}
EFFECTS = {
    "episode": "依時間重播的原句，未判定答案",
    "antecedent": "代名詞所指的上一筆",
    "boundary": "決定回查時點的更正",
    "required": "拿掉會改變判定",
    "off_target": "別的對象或欄位",
    "competing_value": "舊值可能混淆",
    "superseded": "已被後續指示取代",
    "redundant": "重複或不改變結果",
}
STATES = {
    "replay": "已提供對話片段，需另核對結論",
    "ambiguous": "無法確認是哪張工單",
    "no_prior": "沒有明確舊值",
    "acknowledge": "只需回覆收到",
    "current": "本輪已有指示",
    "cancel": "已撤回",
    "value": "有唯一依據",
    "unclear": "意思不清或互相矛盾",
    "unsupported": "非單列三欄交付",
    "missing": "缺少依據",
    "overflow": "超出檢查範圍",
    "unavailable": "原件不可用",
}


def recent(store, project="", limit=12):
    c = store.db
    if not c.execute("select 1 from sqlite_master where name='choice42'").fetchone():
        return []
    out = []
    for row in c.execute(
        """SELECT a.*,d.report FROM choice42 d JOIN agent37 a
        ON a.root=d.root AND a.tid=d.tid AND a.kind='user'
        WHERE (?='' OR a.project=?) ORDER BY a.id DESC LIMIT ?""",
        (project, project, min(50, max(1, int(limit)))),
    ):
        if not active_row(c, row) or trust(c, row) != "checked":
            continue
        info = json.loads(row["report"])
        audit = []
        for item in info["audit"]:
            num = item["event"] or row["id"]
            orig = c.execute("SELECT * FROM agent37 WHERE kind='user' AND id=?", (num,)).fetchone()
            if not orig or not active_row(c, orig) or trust(c, orig) != "checked":
                audit = [{"hidden": True}]
                break
            start, end = item["start"], item["end"]
            text = json.loads(orig["body"])["text"]
            audit.append(
                dict(
                    event=num,
                    start=start,
                    end=end,
                    quote=text[start:end],
                    effect=item["effect"],
                    changes=item.get("changes"),
                )
            )
        out.append(
            dict(
                number=row["id"],
                project=row["project"],
                state=info["state"],
                scope=info.get("scope", ""),
                use=info.get("use", ""),
                when=info.get("when", ""),
                field=info.get("field", ""),
                audit=audit,
            )
        )
    return out


def explain(rows):
    if not rows:
        return "尚無可顯示的取捨紀錄。請選擇有接入紀錄的個人庫，或清空專案欄。"
    lines = [
        "取捨依據是原文判定有沒有改變。實際模型可能答錯，也可能不受干擾。編號指對話事件，位置從 0 起算，結尾不含。"
    ]
    for row in rows:
        label = STATES.get(row["state"], row["state"])
        label = "　".join(x for x in (row.get("field"), row.get("when"), label) if x)
        if row.get("use") in OBSERVED:
            label += "　／　" + OBSERVED[row["use"]]
        where = "（含其他對話）" if row["scope"] == "cross" else ""
        if any(x.get("hidden") for x in row["audit"]):
            label = "原句目前無法核對"
        lines.append(f"\n#{row['number']}　{row['project']}　{label}{where}")
        for item in row["audit"]:
            if item.get("hidden"):
                continue
            effect = EFFECTS.get(item["effect"], item["effect"])
            lines.append(
                f"  #{item['event']} [{item['start']},{item['end']})　{effect}　{item['quote'][:150]}"
            )
    return "\n".join(lines)
