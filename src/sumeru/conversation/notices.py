"""Join local background cards to submitted tool receipts. No live status claims.

The caller must also match the receipt to a retained call in the owner's timeline.
This projection is ephemeral. Card text, user turns and tool outputs are never
returned wholesale.
"""

import hashlib
import json
import math
import re
import sqlite3
import time
from contextlib import closing
from pathlib import Path

_ROWS = 256
_MAX_BYTES = 32768
_MAX_RESULTS = 32
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}")
_PHASES = {
    "reserved": "reserved",
    "queued": "reserved",
    "render": "running",
    "running": "running",
    "failed": "failed",
    "error": "failed",
    "stopped": "stopped",
    "cancelled": "stopped",
    "review": "review",
    "completed": "reported_complete",
}


def _identifier(value):
    return value if isinstance(value, str) and _ID.fullmatch(value) else ""


def _unique(items):
    obj = dict(items)
    if len(obj) != len(items):
        raise ValueError("duplicate field")
    return obj


def _object(text):
    if isinstance(text, str):
        try:
            obj = json.loads(text, object_pairs_hook=_unique)
            if isinstance(obj, dict):
                return obj
        except (ValueError, RecursionError):
            pass
    return {}


def _paused(profile):
    link = profile / "sumeru-link.json"
    if not link.is_file():
        base = profile
    else:
        with link.open("rb") as stream:
            home = _object(stream.read(8192).decode("utf-8")).get("home")
        if not isinstance(home, str) or not Path(home).is_absolute():
            return True
        base = Path(home)
    data = base / "standalone" / "memory3"
    return (data / "passive-paused").exists() or (data / "context-paused").exists()


def _evidence(plugin, attrs, phase):
    code = attrs.get("error_code")
    if isinstance(code, str) and re.fullmatch(r"[A-Z][A-Z_]{0,23}[0-9]{1,6}", code):
        return code
    return phase


def _dispatch(row, text):
    tool = _identifier(row["tool_name"])
    call = _identifier(row["tool_call_id"])
    original = text.partition("\n\n[Tool loop warning:")[0]
    doc = _object(original)
    if (
        doc.get("submitted") is not True
        or doc.get("error")
        or doc.get("ok") is False
        or doc.get("success") is False
    ):
        return
    plugin = _identifier(doc.get("plugin_id"))
    ref = _identifier(doc.get("ticket"))
    attempt = _identifier(doc.get("attempt"))
    if all((tool, call, plugin, ref, attempt)):
        return dict(
            ref=ref,
            attempt=attempt,
            tool=tool,
            call=call,
            dispatch_sha=hashlib.sha256(text.encode()).hexdigest(),
            catalog_sha=hashlib.sha256(
                json.dumps(original, ensure_ascii=False).encode()
            ).hexdigest(),
            dispatch_id=row["id"],
            plugin_id=plugin,
        )


def _card(text):
    obj = _object(text).get("plugin_card")
    if not isinstance(obj, dict):
        return
    plugin = _identifier(obj.get("plugin_id"))
    card = _identifier(obj.get("card_id"))
    directive = obj.get("directive")
    if not plugin or not card or not isinstance(directive, dict):
        return
    attrs = directive.get("attrs")
    if not isinstance(attrs, dict):
        return
    phase = _identifier(attrs.get("phase"))
    ref = _identifier(attrs.get("ticket"))
    token = _identifier(attrs.get("attempt"))
    if ref:
        kind = phase
    else:
        return
    if token and kind in _PHASES:
        return (plugin, card, ref, token, phase, _PHASES[kind], _evidence(plugin, attrs, phase))


def _project(rows):
    dispatches, calls, latest, cards = {}, {}, {}, {}
    unknown = {}
    private = len(rows) > _ROWS  # cannot tell whether an incomplete first turn was private
    for row in reversed(rows[:_ROWS]):
        text = row["payload"]
        if row["role"] == "user" and not row["display_kind"]:
            private = bool(text)
            continue
        if private:
            continue
        if not isinstance(text, str):
            # A later oversized receipt from the same tool may be a new
            # dispatch. Keep the old observation historical in that case.
            if row["role"] == "tool":
                unknown[row["tool_name"]] = row["id"]
            continue
        if row["role"] == "tool" and not row["display_kind"]:
            dispatch = _dispatch(row, text)
            if dispatch:
                key = (dispatch["plugin_id"], dispatch["attempt"])
                call = dispatch["call"]
                scope = (dispatch["plugin_id"], dispatch["ref"])
                latest[scope] = row["id"]
                # Reused attempts or calls never tie two tasks together.
                dispatches[key] = None if key in dispatches else dispatch
                calls[call] = None if call in calls else key
        elif row["display_kind"] == "plugin_card" and row["role"] == "user":
            card = _card(text)
            if card:
                key = card[:2]
                if key not in cards:
                    cards[key] = (card, row["id"], row["timestamp"])
                elif cards[key] and cards[key][0] != card:
                    cards[key] = None

    results, current = [], {}
    for entry in cards.values():
        if not entry:
            continue
        (plugin, card, ref, token, phase, state, evidence), mid, ts = entry
        dispatch = dispatches.get((plugin, token))
        if not dispatch or not calls[dispatch["call"]] or mid <= dispatch["dispatch_id"]:
            continue
        if ref and dispatch["ref"] != ref:
            continue
        if not isinstance(ts, (float, int)) or not math.isfinite(ts):
            continue
        scope = (plugin, dispatch["ref"])
        is_last = dispatch["dispatch_id"] == latest[scope] and dispatch[
            "dispatch_id"
        ] > unknown.get(dispatch["tool"], -1)
        event = dict(
            dispatch,
            card_id=card,
            message_id=mid,
            ts=float(ts),
            phase=phase,
            state=state,
            evidence=evidence,
            untrusted=True,
            latest_attempt=is_last,
            current=False,
        )
        results.append(event)
        if is_last:
            rank = {"reserved": 0, "running": 1, "review": 2}.get(state, 3)
            previous = current.get(scope)
            if not previous or rank >= previous[0]:
                if previous:
                    previous[1]["current"] = False
                event["current"] = True
                current[scope] = (rank, event)
    return results[-_MAX_RESULTS:]


# Bound the *whole* session window before filtering for card types. No scan
# through an arbitrarily long conversation when a session has zero cards.
_SQL = """
SELECT id, role, display_kind, timestamp, substr(tool_call_id,1,129) AS tool_call_id,
 substr(tool_name,1,129) AS tool_name,
 CASE
  WHEN role='user' AND display_kind='plugin_card'
       AND length(CAST(display_metadata AS BLOB)) <= :size THEN display_metadata
  WHEN role='tool' AND length(CAST(content AS BLOB)) <= :size THEN content
  WHEN role='user' AND coalesce(display_kind,'')='' THEN
       lower(substr(ltrim(content,char(9,10,11,12,13,28,29,30,31,32,133,160,5760,8192,8193,8194,8195,8196,8197,8198,8199,8200,8201,8202,8232,8233,8239,8287,12288)),1,8))='/private'
 END AS payload
FROM messages WHERE session_id=:sid COLLATE BINARY ORDER BY id DESC LIMIT :rows
"""


def read(profile: Path, session_id: str) -> list[dict]:
    """Return recent historical observations, oldest first. Fail closed on busy DB."""
    if not isinstance(session_id, str) or not session_id.strip() or len(session_id) > 512:
        return []
    try:
        profile = Path(profile)
        path = profile / "state.db"
        if not path.is_file() or path.is_symlink() or _paused(profile):
            return []
        deadline = time.monotonic() + 0.035
        with closing(
            sqlite3.connect(path.absolute().as_uri() + "?mode=ro", timeout=0.005, uri=True)
        ) as db:
            db.execute("PRAGMA query_only=ON")
            db.execute("PRAGMA trusted_schema=OFF")
            db.set_progress_handler(lambda: time.monotonic() > deadline, 500)
            db.row_factory = sqlite3.Row
            rows = db.execute(
                _SQL, dict(sid=session_id, size=_MAX_BYTES, rows=_ROWS + 1)
            ).fetchall()
        if not any(r["display_kind"] == "plugin_card" for r in rows):
            return []
        return _project(rows)
    except (OSError, sqlite3.Error, ValueError, TypeError, OverflowError):
        return []
