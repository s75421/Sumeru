"""Map decoded character boundaries back to raw bytes only for verified transforms."""

import bisect
import re

from .offsets import bytemap


def mapper(b, text, spans, codec):
    if codec:
        return bytemap(text, spans, codec), "direct"
    try:
        raw = b.decode("utf-8-sig")
    except UnicodeDecodeError:
        return {}, "binary"
    normalized = raw.replace("\r\n", "\n").replace("\r", "\n")
    if normalized == text:
        start = 0
    elif normalized.strip() == text:
        start = len(normalized) - len(normalized.lstrip())
    else:
        return {}, "transformed"
    crlf = [m.start() - j for j, m in enumerate(re.finditer("\r\n", raw))]

    def pos(j):
        return j + start + bisect.bisect_left(crlf, j + start)

    remap = {j: pos(j) for r in spans for j in r[:2]}
    packed = bytemap(
        raw,
        [(remap[left_index], remap[r]) for left_index, r in spans],
        "utf-8-sig" if b.startswith(b"\xef\xbb\xbf") else "utf-8",
    )
    return {i: packed[k] for i, k in remap.items()}, "line_endings"


def locate_excerpt(m, sid, lo, hi):
    s = m.source(sid)
    blob, txt = m.decode(s)
    positions, mode = mapper(blob, txt, [(lo, hi)], s["codec"])
    if positions:
        return [positions[lo], positions[hi]]
    if json_match(blob, txt):
        a, b = next(align_json(blob, txt, [(lo, hi)]))
        if a is not None:
            return [a, b]
    return None


# Only enable for data whose EXACT transformation can be reproduced from the original JSON.
# A displayed indentation position may have no source byte. Map to the minimal enclosing content.
WS = b" \t\r\n"


def json_match(blob, text):
    import json

    if not text.startswith(("{", "[")):
        return False
    try:
        body = blob.decode("utf-8-sig")
        value = json.loads(body)
        return (
            json.dumps(value, ensure_ascii=False, indent=2) == text
            and json.dumps(value, ensure_ascii=False) == body.strip()
        )
    except (ValueError, RecursionError):
        return False


def align_json(blob, text, spans):

    from .integrity import require

    keys = sorted({x for span in spans for x in span})
    raw = blob[3:] if blob.startswith(b"\xef\xbb\xbf") else blob
    skip = len(blob) - len(raw)
    result = {}
    count = pos = 0
    for key in keys:
        count += len(text[pos:key].encode().translate(None, WS))
        result[key] = count
        pos = key
    # Locate only requested boundaries. Keep working memory bounded even for large JSON.
    targets = sorted(
        {
            n
            for left_pos, r in spans
            if result[left_pos] != result[r]
            for n in (result[left_pos], result[r] - 1)
        }
    )
    locations = {}
    idx = prior = 0
    for start in range(0, len(raw), 4096):
        if idx == len(targets):
            break
        part = raw[start : start + 4096]
        stop = prior + len(part.translate(None, WS))
        while idx < len(targets) and targets[idx] < stop:
            target = targets[idx] - prior
            left, right = 0, len(part)
            while left < right:
                mid = (left + right) // 2
                if len(part[: mid + 1].translate(None, WS)) <= target:
                    left = mid + 1
                else:
                    right = mid
            locations[targets[idx]] = start + left
            idx += 1
        prior = stop
    require(len(locations) == len(targets), "JSON 原件長度不符")
    for left, right in spans:
        first, last = result[left], result[right]
        if first == last:
            yield None, None
            continue
        lo = skip + int(locations[first])
        hi = skip + int(locations[last - 1]) + 1
        require(
            blob[lo:hi].translate(None, WS) == text[left:right].encode().translate(None, WS),
            "JSON 位置核對失敗",
        )
        yield lo, hi


def refresh_mapping(store):
    n = 0
    with store.atomic():
        for r in store.db.execute("select * from source where codec is null"):
            if store.one("select count(*) from piece where sid=? and b0 is null", r["id"]) == 0:
                continue
            b, txt = store.decode(r)
            rows = store.db.execute("select id,lo,hi from piece where sid=?", (r["id"],)).fetchall()
            spans = [(x[1], x[2]) for x in rows]
            coords, m = mapper(b, txt, spans, None)
            if coords:
                ranges = [(coords[a], coords[z]) for a, z in spans]
            elif json_match(b, txt):
                ranges = list(align_json(b, txt, spans))
            else:
                continue
            store.db.executemany(
                "update piece set b0=?,b1=? where id=?",
                [(lo, hi, row[0]) for (lo, hi), row in zip(ranges, rows)],
            )
            n += len(rows)
    return n
