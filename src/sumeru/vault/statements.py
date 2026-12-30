"""Assert only whole declarations. Literal path spans in mixed messages stay unconfirmed."""

import re

from .chinese import FIELD, canonical

HEADER = re.compile(r"^\s*(?:【[^】\n]+】|\[[^\]\n]+\])\s*")
CHANGE = re.compile(
    r"^(?:後來|剛剛|我剛|剛才|等等|更正|撤回|收回|取消|作廢|換成|改成|那個|這句|前面|上述|先前|我說錯|打錯|不對)"
)
ASSIGN = re.compile(
    r"(?:(?:專案|這件事的|我確定|我確認|更正[，,]\s*))?("
    + FIELD
    + r")\s*(?:是|為|[：:]|改成|改為|改用|換成)\s*([\w./+\-]{1,64})"
)

LOCATION = ("位置", "路徑", "檔案")
PATH_START = re.compile(r"(?:[A-Za-z]:[\\/]|\\\\|\.{1,2}[\\/]|~/|(?<![A-Za-z0-9_/])/)")
PATH_FIELD = re.compile(r"(位置|路徑|檔案)\s*(?:改成|改為|位於|在|是|為)?\s*[:：=]?\s*")
PATH_END = re.compile(
    r"""[^\s，,、。；;！？!?「」『』“”"'\x60<>]+(?=\s*(?:$|[，,、。；;！？!?\n]))"""
)
QUOTES = dict(zip("「『“\"'\x60", "」』”\"'\x60"))


def candidates(text, msg, fields):
    """Keep paths verbatim. Skip ambiguous boundaries instead of projecting a whole command."""
    paths = []
    has_path = any(f in LOCATION for f in fields) and PATH_START.search(text)
    if has_path:
        for match in PATH_FIELD.finditer(text):
            if match[1] not in fields or (paths and match.start() < paths[-1]["hi"]):
                continue
            lo = match.end()
            close = QUOTES.get(text[lo : lo + 1])
            lo += bool(close)
            if not PATH_START.match(text, lo):
                continue
            if close:
                hi = text.find(close, lo)
                if hi < 0 or "\n" in text[lo:hi]:
                    continue
            else:
                token = PATH_END.match(text, lo)
                if not token:
                    continue
                hi = token.end()
            paths.append(dict(field=match[1], op="待確認", value=text[lo:hi], lo=lo, hi=hi))
            if len(paths) == 16:
                break
    rest = [
        dict(field=f, op="待確認", value=msg, lo=0, hi=len(text))
        for f in fields
        if not (has_path and f in LOCATION)
    ]
    return (paths + rest)[:16]


def body(text):
    return HEADER.sub("", text).strip().rstrip("。．!！").strip()


def simple(text):
    """The entire utterance must fit a literal field declaration, including both ends."""
    msg = body(text)
    # An explicit same-field replacement can be projected while keeping both clauses.
    if "。更正" in msg:
        left, _, right = msg.partition("。")
        a = ASSIGN.fullmatch(left)
        b = ASSIGN.fullmatch(right)
        if a and b and right.startswith("更正") and canonical(a[1]) == canonical(b[1]):
            msg = right
    match = ASSIGN.fullmatch(msg)
    if match:
        field, value = match.groups()
        if re.search(
            r"嗎$|吧$|呢$|以[前後]|[不未沒]|待[定核]|作廢|取消|如果|假設|可能|還在|據說|轉述|聽說|算了|只是|好像|大概|尚待|說錯|反例|範例|已經|才對|應該|似乎|別人說|不是",
            value,
        ):
            return None
        return canonical(field), value
    return None


def project(m, text, proposed, project, subject, actor, session, sid, seen):
    # No inference of who is right. The original remains available by source id.
    statement = simple(text)
    msg = body(text)
    if statement:
        field, value = statement
        action = (
            "更正" if msg.startswith("更正") or re.search("改為|改成|改用|換成", msg) else "新增"
        )
        return [dict(field=field, value=value, lo=0, hi=len(text), op=action)], "declaration"
    if re.fullmatch(r"我(?:喜歡|偏好)[\w\-]{1,24}", msg) and not re.search(
        "不|過去|以前|但|如果|只是|還沒|才怪|的話", msg
    ):
        return [dict(field="偏好", value=msg, op="偏好", lo=0, hi=len(text))], "declaration"
    if re.search(r"[?？]", msg):
        return [], "original"
    # A follow-up without a field is a link, not a new value or an automatic revocation.
    if CHANGE.match(msg) or re.search(r"(?:取消|撤回|作廢|還沒定|不算|改成|換成|更正|不是)", msg):
        mentioned = {canonical(k) for k in re.findall(FIELD, msg)}
        # An explicitly named field may have unrelated turns in between.
        # With no named field, only consider the last user turn in this session.
        field = next(iter(mentioned)) if len(mentioned) == 1 else None
        prior = m.row(
            """select s.id from source s where s.project=? and s.subject=? and s.actor=? and s.session=?
           and s.kind='user' and s.id<? and (select active from visibility where sid=s.id order by tx desc limit 1)=1
           and (? is null or exists(select 1 from fact where sid=s.id and field=?))
           order by s.id desc limit 1""",
            project,
            subject,
            actor,
            session,
            sid,
            field,
            field,
        )
        if prior:
            fields = list(m.db.execute("select distinct field from fact where sid=?", (prior[0],)))
            if len(fields) == 1 and (not mentioned or mentioned == {fields[0][0]}):
                m.db.execute("insert or ignore into link values(?,?,'接續待核')", (sid, prior[0]))
                return candidates(text, msg, [fields[0][0]]), "followup"
    names = list(
        dict.fromkeys(
            [canonical(k) for k in re.findall(FIELD, msg)]
            + [canonical(x["field"]) for x in proposed if x.get("field")]
        )
    )
    if not msg or not names or len(msg) > 4096:
        return [], "original"
    return candidates(text, msg, names[:16]), "candidate"


def affected(m, sid, valid, known):
    return m.one(
        """select l.a from link l join source s on s.id=l.a
        join fact f on f.sid=l.a where (select active from visibility where sid=l.a and tx<=? order by tx desc limit 1)=1 and l.b=? and l.kind='接續待核' and s.seen<=?
        and f.v0<=? and (f.v1 is null or f.v1>?) order by l.a desc limit 1""",
        known,
        sid,
        known,
        valid,
        valid,
    )
