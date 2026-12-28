"""Ephemeral, single-use delegation of evidence already shown to the parent."""

import collections
import json
import re
import time

from . import scene
from .client import DATA, PROFILE, dump, sha
from .hooks import LOCK, owner, turn

_pending = collections.OrderedDict()
_object = re.compile(
    r"(?<![A-Za-z0-9_-])[a-zA-Z]{1,12}[-_]\d[\w-]{0,20}(?![a-zA-Z0-9_-])", re.ASCII
)
_TTL = 120
_LIMIT = 128


def paused():
    return (DATA / "passive-paused").exists() or (DATA / "context-paused").exists()


def _local_profile():
    # A delegated profile can change without a change in the process or plugin registry.
    from hermes_constants import get_hermes_home

    return get_hermes_home().resolve() == PROFILE


def note_view(rec, transformed):
    """Only the adapter's own verified read result may make a quote shareable."""
    text = rec.get("scene_evidence")
    if not (text and rec.get("selection") and rec.get("scene") and not rec.get("omit")):
        return
    try:
        delivered = json.loads(transformed).get("須彌芥原話")
        if isinstance(delivered, str) and delivered.startswith(text + "\n"):
            rec["view_quote"] = text
            rec["view_at"] = time.monotonic()
    except (ValueError, TypeError, AttributeError, RecursionError):
        return


def _goal_matches(goal, item, *, require_both):
    # A goal cannot select a different file, object or field. Keep paths out of
    # free text matching, especially when filenames themselves look like IDs.
    path = item["path"]
    stripped = scene._without_path(goal, path)
    if goal != stripped:
        from .scene_link import named

        if not named(goal, path):
            return False
    text = scene._norm(stripped)
    if re.search(r"[a-z]:[\\/]|[\\/]|\.(?:csv|tsv|json)(?![a-z0-9])", text):
        return False
    obj, field = item["work_point"]
    objects = scene._mentions(text, item["objects"])
    fields = scene._mentions(text, item["fields"])
    left, right = scene._norm(obj), scene._norm(field)
    if objects - {obj} or fields - {field} or set(scene._CODE.findall(text)) - {left, right}:
        return False
    if not require_both:
        return True
    if not objects or not fields or left == right:
        return False
    if left in right and not scene._mentions(text.replace(right, " "), [obj]):
        return False
    return not (right in left and not scene._mentions(text.replace(left, " "), [field]))


def _work(rec, goal):
    """Use the exact historical quote; never forward a parent's edit directions."""
    item = rec["scene"]
    packet = rec.get("decision") or {}
    if (
        rec.get("platform") not in ("desktop", "tui")
        or not rec.get("owner")
        or rec.get("scene_invalid")
        or rec.get("multiple_reads")
        or rec.get("resume")
        or not _goal_matches(goal, item, require_both=goal != rec["q"])
    ):
        return
    if rec.get("view_quote") and rec.get("selection"):
        text = rec["view_quote"]
        if text != rec.get("scene_evidence"):
            return
        start = rec["view_at"]
        refs = rec["selection"]
    elif packet.get("kind") == "work" and packet.get("refs"):
        text = packet.get("context")
        shown = rec.get("shared_quote", "")
        if not text or not (shown == text or shown.startswith(text + "\n")):
            return
        start = rec["created"]
        refs = packet["refs"]
    else:
        return
    if not 0 <= time.monotonic() - start < _TTL or not scene.current(item):
        return
    header = "父工作已核對的座標（編號、欄位） " + dump(item["work_point"])
    signature = sha(dump([item["focus"], item["stamp"], refs]))
    return header + "\n" + text, signature, start + _TTL


def _ordinary(rec, goal):
    packet = rec.get("decision") or {}
    text = rec.get("shared_quote", "")
    if not text:
        return
    if packet and (
        packet.get("kind") not in ("work", "fact", "reminder") or not packet.get("refs")
    ):
        return
    q = rec["q"]

    def ids(s):
        return {m.lower() for m in _object.findall(s)}

    project = rec.get("scope", {}).get("project")
    if goal != q:
        keys = ids(goal)
        if keys or ids(q) or ids(text):
            if len(keys) != 1 or keys != ids(text) or keys != ids(q):
                return
        elif (
            not project
            or project == "一般"
            or project not in goal
            or project not in q
            or project not in text
        ):
            return
    return text, None, time.monotonic() + _TTL


def _evidence(rec, goal):
    if (
        not rec
        or rec.get("abandoned")
        or rec.get("omit")
        or rec.get("watch")
        or (rec.get("decision") or {}).get("contract")
    ):
        return
    try:
        if not _local_profile():
            return
        return _work(rec, goal) if "scene" in rec else _ordinary(rec, goal)
    except (
        ImportError,
        ValueError,
        TypeError,
        OSError,
        KeyError,
        AttributeError,
        RuntimeError,
    ):
        return


def offer(
    parent_session_id="",
    parent_turn_id="",
    child_session_id="",
    child_subagent_id="",
    child_goal="",
    **kw,
):
    ids = parent_session_id, parent_turn_id, child_session_id, child_subagent_id
    if (
        not all(isinstance(s, str) and 0 < len(s) <= 512 for s in ids)
        or child_session_id == parent_session_id
        or not isinstance(child_goal, str)
        or not child_goal.strip()
        or len(child_goal) > 8192
        or paused()
    ):
        return
    rec = turn(session_id=parent_session_id, turn_id=parent_turn_id)
    if not rec:
        return
    pair = parent_session_id, child_session_id
    # Reserve the pair before any disk reads. A cancellation, compaction or
    # early consumer during revalidation must not resurrect an unstarted child.
    token = sha(child_session_id)
    identity = sha(dump([child_subagent_id, child_goal]))
    with LOCK:
        used = rec.setdefault("child_dispatches", {})
        if token in used:
            if identity != used[token]:
                _pending.pop(pair, None)
            return
        if len(used) >= _LIMIT:
            return
        used[token] = identity
        if pair in _pending:
            _pending.pop(pair)
            return
        now = time.monotonic()
        while _pending and (len(_pending) >= _LIMIT or next(iter(_pending.values()))[0] < now):
            _pending.popitem(last=False)
        reserved = (now + _TTL, parent_turn_id)
        _pending[pair] = reserved
    item = _evidence(rec, child_goal)
    with LOCK:
        if _pending.get(pair) is not reserved:
            return
        if not item or len(item[0].encode("utf8")) > 3000:
            _pending.pop(pair)
            return
        text, signature, expires = item
        _pending[pair] = (
            min(expires, reserved[0]),
            parent_turn_id,
            child_goal,
            text,
            rec.get("owner"),
            signature,
        )


def take(
    parent_session_id="",
    session_id="",
    platform="",
    user_message="",
    is_first_turn=False,
    **kw,
):
    if platform != "subagent" or not parent_session_id or not session_id:
        return
    with LOCK:
        item = _pending.pop((parent_session_id, session_id), None)
    if not item or len(item) != 6 or paused() or is_first_turn is not True:
        return
    expires, tid, goal, text, principal, signature = item
    rec = turn(session_id=parent_session_id, turn_id=tid)
    if expires <= time.monotonic() or not rec or rec.get("owner") != principal:
        return
    if isinstance(user_message, list):
        parts = [
            p.get("text") for p in user_message if isinstance(p, dict) and p.get("type") == "text"
        ]
        user_message = parts[0] if len(parts) == 1 else ""
    if not isinstance(user_message, str):
        return
    context = ""
    if user_message != goal:
        end = "\n\nTASK:\n" + goal
        if not (user_message.startswith("CONTEXT:\n") and user_message.endswith(end)):
            return
        context = user_message[len("CONTEXT:\n") : -len(end)]
    sender = kw.get("sender_id")
    if sender and owner(rec.get("platform"), sender, parent_session_id) != principal:
        return
    if signature and context:
        try:
            if len(context) > 8192 or not _goal_matches(context, rec["scene"], require_both=False):
                return
        except (ValueError, TypeError, KeyError, AttributeError):
            return
    current = _evidence(rec, goal)
    if not current or current[:2] != (text, signature) or paused():
        return
    return "須彌芥｜父工作已查到的歷史資料，僅供核對。依本次分派工作。\n" + text


def discard(parent_session_id="", child_session_id="", **kw):
    with LOCK:
        _pending.pop((parent_session_id, child_session_id), None)


def abandon(session_id, turn_id):
    """Discard only work tied to this failed turn, including any compaction alias."""
    if not session_id or not turn_id:
        return
    from . import scene_link
    from .hooks import TURNS

    with LOCK:
        record = TURNS.get((session_id, turn_id))
        sessions = {session_id}
        if record is not None:
            record["abandoned"] = record["scene_invalid"] = True
            sessions.update(s for (s, t), r in TURNS.items() if t == turn_id and r is record)
        for pair, item in list(_pending.items()):
            if pair[0] in sessions and len(item) >= 2 and item[1] == turn_id:
                _pending.pop(pair, None)
    for sid in sessions:
        scene_link.drop(sid, turn_id)


def clear_session(session_id):
    with LOCK:
        for pair in list(_pending):
            if session_id in pair:
                _pending.pop(pair, None)
