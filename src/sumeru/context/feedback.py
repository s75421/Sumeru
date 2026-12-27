"""Compare a model's use of a fact, never turn an abstention into a model success."""

import json
import re
from contextlib import closing

from sumeru.conversation.ledger import active_row, db, digest, enc
from sumeru.conversation.seals import trust

from .decision import plan

ABSTAIN = re.compile(
    r"不知道|不曉得|不清楚|不確定|無法(?:確定|確認|判斷|查到)|沒有(?:提到|資料|記錄|紀錄|說明)|沒(?:有)?(?:說|查到|找到|記得)|待問|查無|找不到|未(?:記錄|記載|確認|提供)|不详|不确定|不知道|无法确认|待问|^未知$|^不明$"
)
EXACT = re.compile(
    "不加|別加|不要加|限回|別補|不要補|照抄|不准多|直接回|僅需|只.{0,6}(?:回|答|說|給|填|寫|輸出|名字|姓名)|就回|一行|原樣|不要.{0,5}解釋|僅|仅|JSON|CSV|格式|一個字|一個詞|簡答",
    re.I,
)


def observe(value, text):
    stripped = text.strip()
    if stripped.rstrip("。.!！") == value:
        return "exact"
    if value in stripped:
        return "mentioned"
    if ABSTAIN.search(stripped):
        return "abstained"
    return "different"


def review(data, owner, item):
    """Recheck the original record and its scope after generation. Store no response text."""
    if not re.fullmatch("[a-z0-9_-]{1,20}-[0-9a-f]{24}", owner):
        return {}
    path = data / "passive" / (owner + ".sqlite3")
    index = data / "compression37.sqlite3"
    if (
        not path.is_file()
        or not index.is_file()
        or any((data / x).exists() for x in ("context-paused", "passive-paused"))
    ):
        return {}
    with closing(db(index)) as aux:
        root = aux.execute(
            "SELECT root FROM path WHERE sid=?", (digest(item["session"]),)
        ).fetchone()
    if not root:
        return {}
    keys = root[0], item["turn"]
    with closing(db(path)) as c, c:
        c.execute("BEGIN IMMEDIATE")
        match = c.execute("SELECT report FROM choice42 WHERE root=? AND tid=?", keys).fetchone()
        row = c.execute(
            "SELECT * FROM agent37 WHERE root=? AND tid=? AND kind='user'", keys
        ).fetchone()
        if not match or not row or trust(c, row) != "checked" or not active_row(c, row):
            return {}
        saved = json.loads(match[0])
        if saved.get("kind") != "spoken":
            return {}
        question = json.loads(row["body"])["text"]
        check = (
            plan(
                c,
                root[0],
                dict(text=question, turn=item["turn"], no_cross=saved.get("scope") != "cross"),
            )
            or {}
        )
        record = check.get("reading")
        if not record or record != item.get("reading") or check.get("refs") != saved.get("refs"):
            verdict = "changed"
        else:
            verdict = observe(record["value"], item["answer"])
        saved["use"] = verdict
        c.execute("UPDATE choice42 SET report=? WHERE root=? AND tid=?", (enc(saved), *keys))
        out = dict(use=verdict)
        if verdict == "abstained" and not EXACT.search(question):
            source = "本輪" if not record["event"] else "對話原件 #" + str(record["event"])
            out["note"] = (
                f"須彌芥原件核對　模型回覆中有不確定的說法。{source} 的{record['when']}紀錄為「{record['field']}＝{record['value']}」。這只核對你當時的說法。"
            )
        return out
