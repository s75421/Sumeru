"""Keep program output separate from evidence and readback results."""

import collections
import json
import time

from .client import DATA, dump
from .hooks import LOCK, turn

HUMAN = frozenset(("desktop", "tui", "web", "webchat", "telegram"))
_audit = collections.OrderedDict()


def machine(record):
    return str(record.get("platform") or "").lower() not in HUMAN


def structured(text):
    if not isinstance(text, str):
        return True
    s = text.lstrip("\ufeff \n\r\t")
    # Keep even a truncated object/array or a fenced data payload intact.
    if not s or s.startswith(("{", "[", '"', chr(96) * 3, "\x1e", "<?xml")):
        return True
    if s[0] in "-0123456789ntf":
        try:
            json.loads(s.split("\n", 1)[0])
            return True
        except (TypeError, ValueError, RecursionError):
            pass
    return False


def previous(session_id, task_id):
    rec = turn(session_id=session_id, task_id=task_id)
    if (
        rec
        and not rec.get("omit")
        and not (DATA / "passive-paused").exists()
        and not (DATA / "context-paused").exists()
    ):
        with LOCK:
            item = _audit.get((session_id, rec["owner"]))
        if item and item[0] > time.monotonic() and item[1] != rec["tid"]:
            receipt = dict(status="上一回合的核對紀錄", turn=item[1], audit=item[2], evidence=[])
            if len(item) > 3 and item[3]:
                receipt["skill_evidence"] = item[3]
            return dump(receipt)
    return dump(dict(status="沒有可用的前次回條", evidence=[]))


def deliver(event, result, record):
    if not record or (DATA / "passive-paused").exists():
        return
    text = event.response_text
    if not record.get("omit"):
        from . import skill_evidence

        skills = skill_evidence.summary(record)
        if skills and (DATA / "context-paused").exists():
            skills = {}
        with LOCK:
            key = (event.session_id, record["owner"])
            _audit.pop(key, None)
            if result and text and text in result:
                note = (
                    result.removeprefix(text).strip()
                    if result.startswith(text)
                    else result.removesuffix(text).strip()
                )
                note = note.removesuffix("模型原答（以實檔驗收為準）").strip()
                if (
                    note
                    and len(note) <= 4096
                    and (result.startswith(text) or result.endswith(text))
                ):
                    _audit[key] = (time.monotonic() + 900, event.turn_id, note)
            if skills:
                note = _audit[key][2] if key in _audit else ""
                _audit[key] = (time.monotonic() + 900, event.turn_id, note, skills)
            while len(_audit) > 256:
                _audit.popitem(last=False)
    if not result or machine(record) or structured(text):
        return
    value = text.strip()
    if value and any(
        left + value + right in record["q"]
        for left, right in (("「", "」"), ("『", "』"), ('"', '"'), (chr(96), chr(96)), ("“", "”"))
    ):
        return
    return result
