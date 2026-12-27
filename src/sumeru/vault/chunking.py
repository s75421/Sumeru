from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class TextChunk:
    ordinal: int
    char_start: int
    char_end: int
    text: str


def chunk_text(text: str, max_chars: int = 1800, overlap: int = 200) -> list[TextChunk]:
    if not text:
        return []
    max_chars = max(256, int(max_chars))
    overlap = max(0, min(int(overlap), max_chars // 2))
    n = len(text)
    out = []
    start = 0
    ordinal = 0
    while start < n:
        target = min(n, start + max_chars)
        end = target
        if target < n:
            # Prefer a human boundary but never shrink too aggressively.
            floor = start + max_chars // 2
            best = -1
            for sep in ("\n\n", "\n", ". ", "。", "！", "？", " "):
                pos = text.rfind(sep, floor, target)
                if pos > best:
                    best = pos + len(sep)
            if best > floor:
                end = best
        piece = text[start:end].strip()
        if piece:
            out.append(TextChunk(ordinal, start, end, piece))
            ordinal += 1
        if end >= n:
            break
        next_start = max(start + 1, end - overlap)
        if next_start <= start:
            next_start = end
        start = next_start
    return out
