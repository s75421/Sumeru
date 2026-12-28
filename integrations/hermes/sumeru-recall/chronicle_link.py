"""Optional local handoff for a cooperating Chronicle provider.

Only digests and offsets enter this bounded in-process cache. Neither provider
loads the other. Missing, expired or ambiguous handoffs leave recall untouched.
The provider asks for a display copy, never an edit to its durable events.
"""

import hashlib
import json
import re
import sys
import threading
import time
from collections import OrderedDict
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
_KEY = "_sumeru_chronicle_v1"
_LOCK = threading.Lock()
_pending = OrderedDict()
_outputs = OrderedDict()
_header = re.compile(r"(?m)^\[SESSION ([^\s\]]+)(?: @ [^\]\r\n]*)?\]$")
_user = re.compile(
    r"(?m)^(user|User): ([^\r\n]+)(?=\n(?:user|User|assistant|Assistant|system|tool): |\Z)"
)
_assistant = re.compile(r"(?m)^(?:assistant|Assistant): ")


def _hash(text):
    return hashlib.sha256(text.encode("utf-8", "surrogatepass")).digest()


def _prune(cache, now):
    while cache and (len(cache) > 256 or next(iter(cache.values()))[0] <= now):
        cache.popitem(last=False)


def publish(session_id, user_message, context):
    """One prefetch, matched on both profile/session and exact query."""
    if not all(isinstance(v, str) and v for v in (session_id, user_message, context)):
        return
    if len(context) > 32768 or len(user_message) > 65536:
        return
    quotes = set()
    for line in context.splitlines():
        if line.startswith('"') and line.endswith('"'):
            try:
                value = json.loads(line)
            except ValueError:
                continue
            if isinstance(value, str) and value and "\n" not in value and "\r" not in value:
                quotes.add(_hash(value))
                if len(quotes) > 1:
                    # A pointer to one among several quotations is ambiguous.
                    quotes.clear()
                    break
    key = _hash(session_id), _hash(user_message)
    with _LOCK:
        now = time.monotonic()
        _prune(_pending, now)
        # Two in-flight turns with one identity cannot be disambiguated by
        # the provider API. Keep both payloads intact in that case.
        collision = _pending.pop(key, None) is not None
        _pending[key] = now + 30, None if collision else frozenset(quotes)
        _prune(_pending, now)
        sys.modules[_KEY] = sys.modules[__name__]


def rebind(old_session_id, session_id):
    """Hermes may rotate the session between before_start and prefetch."""
    if not old_session_id or not session_id or old_session_id == session_id:
        return
    if not isinstance(old_session_id, str) or not isinstance(session_id, str):
        return
    old, new = _hash(old_session_id), _hash(session_id)
    with _LOCK:
        _prune(_pending, time.monotonic())
        for key in list(_pending):
            if key[0] == old:
                expiry, quotes = _pending.pop(key)
                dest = new, key[1]
                if dest in _pending:
                    quotes = None
                _pending[dest] = expiry, quotes


def record_output(session_id, original, transformed):
    """Remember where an exact historical model answer gained a receipt."""
    if not all(isinstance(v, str) and v for v in (session_id, original, transformed)):
        return
    if original == transformed or len(transformed) > 32768:
        return
    if transformed.startswith(original) and transformed.endswith(original):
        # The host may emit the same short text at both ends.
        return
    if transformed.startswith(original):
        position = "suffix"
    elif transformed.endswith(original):
        position = "prefix"
    else:
        return
    key = _hash(session_id), _hash(transformed)
    with _LOCK:
        now = time.monotonic()
        _outputs.pop(key, None)
        _outputs[key] = now + 900, len(transformed), len(original), position
        _prune(_outputs, now)


def _mark_receipts(text, entries):
    if not entries:
        return text
    for start in reversed([match.end() for match in _assistant.finditer(text)]):
        for token, (_, size, raw_size, position) in entries:
            end = start + size
            if end > len(text) or (end < len(text) and text[end] not in "\n\r"):
                continue
            body = text[start:end]
            if _hash(body) != token:
                continue
            if position == "suffix":
                # Preserve historical citations and any warnings verbatim.
                shown = body[:raw_size] + "\n〔該次回條，非本輪查閱〕" + body[raw_size:]
            else:
                # Keep the historical verification result beside the claim.
                shown = "〔當時的驗收與模型自述〕" + body
            text = text[:start] + shown + text[end:]
            break
    return text


def present(provider_path, session_id, query, text):
    """Render a cross-reference only for verbatim, single-line user quotes."""
    if not text or not session_id or not isinstance(query, str) or len(query) > 65536:
        return text
    if Path(provider_path).resolve().parent.parent != _ROOT:
        return text
    with _LOCK:
        now = time.monotonic()
        _prune(_pending, now)
        _prune(_outputs, now)
        expires, quotes = _pending.pop((_hash(session_id), _hash(query)), (0, None))
        if expires <= now or quotes is None:
            return text
        by_session = {}
        for (sid, digest), row in _outputs.items():
            by_session.setdefault(sid, []).append((digest, row))

    def crossref(match):
        if _hash(match[2]) in quotes:
            return match[1] + ": 〔原句同須彌芥〕"
        return match[0]

    headers = list(_header.finditer(text))
    parts = [text[: headers[0].start()] if headers else text]
    for index, header in enumerate(headers):
        stop = headers[index + 1].start() if index + 1 < len(headers) else len(text)
        block = text[header.start() : stop]
        block = _mark_receipts(block, by_session.get(_hash(header[1])))
        parts.append(_user.sub(crossref, block))
    return (
        "〔與須彌芥同輪召回，重複原句不算獨立佐證。異文未判定新舊，歷史回條不證明本輪執行。〕\n"
        + "".join(parts)
    )
