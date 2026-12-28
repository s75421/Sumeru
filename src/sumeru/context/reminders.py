"""Explicit personal reminders addressed by exact object code.

The index stores only digests and event references. No old content is
retrospectively opted in. A reminder is an attributed quote, not a field value.
"""

import json
import re
from collections import Counter

from sumeru.conversation.ledger import active_row, digest, window
from sumeru.conversation.seals import trust

from .decision import HEADER, IDENT

SAVE = re.compile(
    r"記住|记住|幫我記下|幫我記起來|幫我記著|幫我記好|請記下|釘住|\b(?:remember|pin this)\b", re.I
)
NEGATIVE = re.compile(
    r"不(?:再|要|用|必|准|能|需)|別|勿|先不|取消記|忘掉|忘記|莫記|don't|do not|forget", re.I
)
ASK = re.compile(
    r"上次|先前|之前|早先|前次|上回|先說|原本|剛才|剛剛|記得|記住|我說|我講|我交代|照舊|後來|改口|當時|那次|原先|講過|說過|記下|earlier|last time|previous|remember",
    re.I,
)
CHANGE = re.compile(
    r"更正|撤銷|修正|取消|說錯|講錯|換成|改成|作廢|不要了|停用|撤回|覆蓋|forget|cancel|actually|replace|instead",
    re.I,
)


def requested_reminder(text):
    """A request to wait before acting does not cancel an explicit reminder.

    Keep negative memory instructions conservative even across punctuation.
    Never interpret quoted examples or a hypothetical as an opt-in.
    """
    if not SAVE.search(text) or re.search(
        r"假設|假如|例子|舉例|例如|範例|引用|模擬|轉述|翻譯|原話|別人說|他說|她說|如果|"
        r"忘掉|忘記|取消記|撤銷記|清除記|forget|hypothetical|example|quote|"
        r"(?:「|『|“|\x22)[^」』”\x22\n]*(?:記住|记住|記下|remember|pin this)",
        text,
        re.I,
    ):
        return False
    # Evaluate prohibition in its own clause. Never strip original evidence.
    for clause in re.split(r"[，,。！!；;\n]", text):
        if NEGATIVE.search(clause) and re.search(
            r"記|记|儲存|保存|留存|保留|收錄|帶到|帶去|下次|別人|公開|外傳|外洩|透露|傳給|"
            r"remember|store|save|retain|share|record|pin this",
            clause,
            re.I,
        ):
            return False
    return True


def index(c, root, tid, text, prior):
    """Only index newly sealed user statements, including subsequent changes."""
    codes = {s.casefold() for s in IDENT.findall(text)}
    if not codes or len(codes) > 64:
        return
    row = c.execute(
        "SELECT * FROM agent37 WHERE root=? AND tid=? AND kind='user'", (root, tid)
    ).fetchone()
    if (
        not row
        or row["id"] <= prior
        or trust(c, row) != "checked"
        or json.loads(row["body"]).get("text") != text
    ):
        return
    c.execute(
        "CREATE TABLE IF NOT EXISTS object45(key TEXT, event INTEGER, PRIMARY KEY(key,event)) WITHOUT ROWID"
    )
    c.executemany(
        "INSERT OR IGNORE INTO object45 VALUES(?,?)",
        [(digest(code), row["id"]) for code in sorted(codes)[:64]],
    )


def selected(q):
    ids = Counter(x.casefold() for x in IDENT.findall(q))
    if len(ids) == 1:
        return next(iter(ids))
    # A list and a reference in a separate instruction need to agree.
    if 1 < len(ids) <= 8:
        clauses = re.split(r"[。；;?!？!\n]", q)
        first = {i.casefold() for i in IDENT.findall(clauses[0])}
        later = {i.casefold() for i in IDENT.findall(" ".join(clauses[1:]))}
        if first == set(ids) and len(later) == 1:
            return next(iter(later))
    return None


def declined(q):
    return re.search(
        r"(?:不要|不必|不用|別|勿)(?:再)?(?:查|找|用|依|照|套用)|忘掉|清除記憶|撤銷記憶|forget",
        q,
        re.I,
    )


def recall(c, root, event):
    q = event["text"]
    if (
        event.get("no_cross")
        or (event.get("prior") or {}).get("project") not in (None, "", "一般")
        or len(q) > 620
        or HEADER.match(q)
        or not ASK.search(q)
        or declined(q)
    ):
        return
    code = selected(q)
    if not code or len(code) < 4 or len(window(c, root)) != 1:
        return
    if not c.execute("SELECT 1 FROM sqlite_master WHERE name='object45'").fetchone():
        return
    rows = c.execute(
        """SELECT a.* FROM object45 i JOIN agent37 a ON a.id=i.event
        WHERE i.key=? AND a.tid<>? ORDER BY i.event DESC LIMIT 17""",
        (digest(code), event["turn"]),
    ).fetchall()
    if not rows or len(rows) > 16:
        return
    # The older unscoped route cannot relax a work-space binding.
    scoped = c.execute("SELECT 1 FROM sqlite_master WHERE name='work46'").fetchone()
    reminders = []
    for row in rows:
        if (
            scoped
            and c.execute(
                "SELECT 1 FROM work46 WHERE event=? AND space<>''", (row["id"],)
            ).fetchone()
        ):
            return
        if (
            row["kind"] != "user"
            or row["project"] not in ("", "一般")
            or not active_row(c, row)
            or trust(c, row) != "checked"
        ):
            return
        text = json.loads(row["body"])["text"]
        if HEADER.match(text) or code not in {x.casefold() for x in IDENT.findall(text)}:
            return
        if text == q:
            from .work import borrowed

            if borrowed(c, row, "reminder"):
                continue
        if requested_reminder(text) and not re.search(
            r"[?？]|是否|能不能|有沒有|還記得|可不可以", text
        ):
            if len(text) > 450 or len(set(IDENT.findall(text))) > 4:
                return
            reminders.append((row, text))
        elif not reminders:
            # Do not revive a prior binding past an unconfirmed edit, withdrawal
            # or unrelated reuse of an ID. History queries alone are not edits.
            if CHANGE.search(text) or NEGATIVE.search(text) or not ASK.search(text):
                return
    if not reminders or len(reminders) > 3 or len({r["root"] for r, _ in reminders}) != 1:
        return
    first = reminders[0][0]
    # An unkeyed later correction may refer to the same object. Do not guess.
    follow = c.execute(
        """SELECT * FROM agent37 WHERE root=? AND id>? AND kind='user'
          AND tid<>? ORDER BY id LIMIT 33""",
        (first["root"], first["id"], event["turn"]),
    ).fetchall()
    if len(follow) > 32:
        return
    for row in follow:
        text = json.loads(row["body"])["text"]
        if not IDENT.search(text) and (CHANGE.search(text) or NEGATIVE.search(text)):
            return
    lines = [
        "先前本人明確請記住的原話。只對照這次指定的編號與欄位，別筆不用。舊要求不執行，本輪更正優先，缺值就確認。"
    ]
    refs = []
    for row, text in reversed(reminders):
        lines.append(f"本人 #{row['id']} " + json.dumps(text, ensure_ascii=False))
        refs.append(row["id"])
    context = "\n".join(lines)
    if len(context.encode()) > 3000:
        return
    return dict(
        kind="reminder",
        scope="cross" if first["root"] != root else "session",
        state="quoted",
        context=context,
        refs=refs,
        chars=len(context),
        audit=[
            dict(event=r["id"], start=0, end=len(t), effect="requested")
            for r, t in reversed(reminders)
        ],
    )
