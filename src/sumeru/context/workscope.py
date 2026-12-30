"""Object boundaries for opportunistic work quotes, evaluated in the read snapshot.

The host supplies bound coordinates separately. A ticket in text or a prior
tool observation can constrain a quotation, never establish approval or a
version binding. No new index, backfill or lookup through a borrowed receipt.
"""

import json
import re

from sumeru.conversation.ledger import active_row

_ATOM = re.compile(r"[a-zA-Z0-9_-]+(?:[.:][a-zA-Z0-9_-]+)*")
_HEX = re.compile(r"[a-fA-F0-9]{8,128}")
_UUID = re.compile(r"[a-fA-F0-9]{8}(?:-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12}")
_DATE = re.compile(r"(?:19|20)[0-9]{2}-(?:0?[1-9]|1[0-2])-(?:0?[1-9]|[12]\d|3[01])")
_BAD = {
    "ref_mismatch",
    "invalid_ticket",
    "receipt_conflict",
    "version_changed",
    "stale_receipt",
    "not_found",
    "state_conflict",
}
_LIMIT = 24
_UNKNOWN = object()


def canonical(word):
    # Preserve case for opaque, potentially case-sensitive job handles.
    return word.lower() if _HEX.fullmatch(word) or _UUID.fullmatch(word) else word


def objects(text, legacy):
    """Recognise complete tokens even inside paths. Never expand a prefix.

    Known short codes continue through the sealed object45 index. Mixed
    opaque handles and long numbers need not have been seen in a tool yet.
    """
    result = set()
    for word in _ATOM.findall(text):
        if len(word) < 6 or legacy.fullmatch(word) or _DATE.fullmatch(word):
            continue
        if _HEX.fullmatch(word) or _UUID.fullmatch(word) or any(c.isdigit() for c in word):
            result.add(canonical(word))
    return result


def observations(c, root, turn, before):
    """Inspect only a single turn's visible work receipts. Bound fan-out and bytes."""
    rows = c.execute(
        """SELECT id,root,tid,project,
                  CASE WHEN length(CAST(body AS BLOB))<=32768 THEN body END AS body
           FROM agent37 WHERE root=? AND tid=? AND kind='jobs' AND id<? LIMIT ?""",
        (root, turn, before, _LIMIT + 1),
    )
    keys = set()
    for i, row in enumerate(rows):
        if i == _LIMIT or not row["body"] or not active_row(c, row):
            return _UNKNOWN
        try:
            items = json.loads(row["body"])["rows"]
            if not isinstance(items, list) or len(items) > _LIMIT:
                return _UNKNOWN
            for item in items:
                if item.get("kind") in ("call", "file", "process", "child", "handoff"):
                    continue
                ref = item.get("ref")
                if item.get("error") in _BAD or not isinstance(ref, str) or not ref:
                    return _UNKNOWN
                space = item.get("workspace") or row["project"] or "一般"
                if space != "一般" or row["project"] not in ("", "一般"):
                    return _UNKNOWN
                keys.add(
                    (
                        canonical(ref),
                        item.get("kind"),
                        item.get("tool"),
                        item.get("version"),
                        item.get("owner"),
                        item.get("scope"),
                    )
                )
                if len(keys) > 1:
                    return _UNKNOWN
        except (ValueError, AttributeError, KeyError, TypeError):
            return _UNKNOWN
    return next(iter(keys), None)


def previous(c, root, before, legacy, include_text=False):
    row = c.execute(
        """SELECT tid, CASE WHEN length(CAST(body AS BLOB))<=16384 THEN body END AS body
           FROM agent37 WHERE root=? AND kind='user' AND id<? ORDER BY id DESC LIMIT 1""",
        (root, before),
    ).fetchone()
    if not row:
        return None
    receipt = observations(c, root, row[0], before)
    if include_text and not receipt:
        # A prior mention without any matching receipt is an ambiguity, not
        # an implicit binding. In particular, don't quote an older approval.
        if not row["body"]:
            return _UNKNOWN
        text = json.loads(row["body"])["text"]
        if objects(text, legacy) or legacy.search(text):
            return _UNKNOWN
    return receipt


class Scope:
    def __init__(self, c, root, turn, q, legacy):
        self.c, self.root, self.legacy = c, root, legacy
        self.q = q
        self.ids = objects(q, legacy)
        self.codes = {s.casefold() for s in legacy.findall(q)}
        row = c.execute(
            "SELECT id FROM agent37 WHERE root=? AND tid=? AND kind='user'", (root, turn)
        ).fetchone()
        self.before = row[0] if row else 2**62
        self.prior = previous(c, root, self.before, legacy, not self.ids and not self.codes)

    def accepts(self, row, text):
        if row["id"] >= self.before:
            return False
        named = objects(text, self.legacy)
        if len(named) > 1:
            return False
        if self.ids != named:
            # A mixed-script name can share a short ASCII stem. Require a
            # matching continuation and an adjacent local exchange
            # without job receipts. Never join two different standalone IDs.
            if not (named and named < self.ids and all(len(x) < 12 for x in self.ids)):
                return False
            token = next(iter(named))
            name = re.search(re.escape(token) + r"[^\W\d_]{2}", text)
            return bool(
                name
                and name[0] in self.q
                and row["root"] == self.root
                and not self.codes
                and not self.prior
                and not observations(self.c, row["root"], row["tid"], self.before)
                and not self.c.execute(
                    "SELECT 1 FROM agent37 WHERE root=? AND kind='user' AND id>? AND id<? LIMIT 1",
                    (self.root, row["id"], self.before),
                ).fetchone()
            )
        # Same-turn results belong to the *historical* statement only, never
        # to the current request. A previous turn is only a consistency check.
        source = observations(self.c, row["root"], row["tid"], self.before)
        if source is _UNKNOWN:
            return False
        if self.ids or self.codes:
            # An explicit change of target takes precedence over prior context.
            key = next(iter(self.ids or self.codes))
            if source and source[0] != key and source[0].casefold() not in self.codes:
                return False
            if self.prior is _UNKNOWN:
                return False
            if self.prior and (self.prior[0] == key or self.prior[0].casefold() in self.codes):
                return not source or source == self.prior
            return True
        if not source:
            source = previous(self.c, row["root"], row["id"], self.legacy, True)
        if self.prior is _UNKNOWN or source is _UNKNOWN:
            return False
        # Preserve the named-object route in ordinary non-job conversations.
        # When both sides omit an ID, never infer cross-dialogue equivalence
        # from matching prose or from the fact that only one job was seen.
        return source == self.prior and (not source or self.root == row["root"])
