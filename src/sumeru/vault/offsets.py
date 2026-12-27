"""Text segmentation and original byte ranges, including a UTF-8 BOM."""


def parts(text):
    from .chunking import chunk_text

    for c in chunk_text(text, 1200, 120):
        left_index = c.char_start
        cut = text[left_index : c.char_end]
        start = left_index + len(cut) - len(cut.lstrip())
        yield start, start + len(c.text), c.text, None


def bytemap(text, spans, codec):
    if codec is None:
        return {}
    offsets = {}
    base = 3 if codec == "utf-8-sig" else 0
    pos = 0
    for i in sorted({j for r in spans for j in r[:2]}):
        base += len(text[pos:i].encode("utf8"))
        pos = i
        offsets[i] = base
    return offsets


def getcodec(b, text):
    if text.encode("utf8") == b:
        return "utf-8"
    if text.encode("utf-8-sig") == b:
        return "utf-8-sig"
    return None
