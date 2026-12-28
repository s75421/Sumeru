"""Local, single-field work probes. No model, file access, persistence or replay."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from math import isfinite
from types import MappingProxyType

UNKNOWN = object()  # None, False, 0 and "" can all be real answers.
Cell = tuple[str, str]


def _text(s):
    return type(s) is str and bool(s.strip())


def _cell(key):
    if type(key) is not tuple or len(key) != 2 or not all(map(_text, key)):
        raise ValueError("use a stable (object_id, field) pair")


def _scalar(v):
    if type(v) not in (type(None), str, bool, int, float) or (type(v) is float and not isfinite(v)):
        raise ValueError("use finite JSON scalars")


def _same(a, b):
    return type(a) is type(b) and a == b


@dataclass(frozen=True, slots=True, eq=False)
class Frame:
    """Complete observed projection of one artifact, tied to a common base revision."""

    scope: str
    version: str
    cells: Mapping[Cell, object]

    def __post_init__(self):
        if not _text(self.scope) or not _text(self.version):
            raise ValueError("missing artifact scope or base revision")
        if not isinstance(self.cells, Mapping):
            raise ValueError("supply an unambiguous mapping")
        values = dict(self.cells)
        for k, v in values.items():
            _cell(k)
            _scalar(v)
        object.__setattr__(self, "cells", MappingProxyType(values))

    @classmethod
    def from_rows(cls, scope, version, rows, *, key):
        """Flatten records by primary key, rejecting duplicate identities."""
        if not _text(key):
            raise ValueError("supply a primary key")
        seen, values = set(), {}
        for row in rows:
            if not isinstance(row, Mapping) or not _text(row.get(key)) or len(row) < 2:
                raise ValueError("each row needs a text identity and at least one field")
            identity = row[key]
            if identity in seen:
                raise ValueError("duplicate identity")
            seen.add(identity)
            values.update(
                ((identity, field), value) for field, value in row.items() if field != key
            )
        return cls(scope, version, values)

    def bind(self, target: Cell, names=("record", "column", "value")):
        """Remember only the application's coordinates, argument names and starting value."""
        _validate(self, target, UNKNOWN)
        if isinstance(names, str):
            raise ValueError("supply three distinct argument names")
        return Binding(self.scope, self.version, target, self.cells[target], tuple(names))


@dataclass(frozen=True, slots=True)
class Binding:
    """Optional argument projection. Never invokes a tool or interprets a response."""

    scope: str
    version: str
    target: Cell
    initial: object
    names: tuple[str, str, str]

    def __post_init__(self):
        _cell(self.target)
        _scalar(self.initial)
        if not _text(self.scope) or not _text(self.version):
            raise ValueError("missing scope or version")
        if (
            type(self.names) is not tuple
            or len(self.names) != 3
            or not all(map(_text, self.names))
            or len(set(self.names)) != 3
        ):
            raise ValueError("supply three distinct argument names")

    def mismatch(self, current: Frame | None):
        if current is None:
            return "no_readback"
        if self.scope != current.scope:
            return "scope"
        if self.version != current.version:
            return "version"
        if self.target not in current.cells:
            return "missing"
        if not _same(self.initial, current.cells[self.target]):
            return "changed"
        return None

    def arguments(self, value, *, current: Frame | None):
        """Return a fresh argument mapping or None when the host must reselect."""
        if self.mismatch(current):
            return None
        _scalar(value)
        return dict(zip(self.names, (*self.target, value), strict=True))


def _validate(before, target, expected):
    _cell(target)
    if target not in before.cells:
        raise ValueError("target missing from original projection")
    if expected is not UNKNOWN:
        _scalar(expected)


def check(
    before: Frame,
    after: Frame | None,
    target: Cell | None = None,
    *,
    expected=UNKNOWN,
    hold=False,
    calls=None,
):
    """Compare complete observations. calls counts attempted edits, including failed ones.

    passed is True, False or None (insufficient evidence). A pass concerns the
    supplied observations only. It cannot attribute the edit to a specific actor.
    """
    if type(hold) is not bool or (calls is not None and (type(calls) is not int or calls < 0)):
        raise ValueError("supply a boolean hold and a nonnegative edit count or None")
    if target is not None or not hold or expected is not UNKNOWN:
        _validate(before, target, expected)
    result = dict(changed=None, side_changes=None, calls=calls)

    def verdict(status, passed=None):
        return dict(result, status=status, passed=passed)

    if after is None:
        return verdict("no_readback")
    if (before.scope, before.version) != (after.scope, after.version):
        return verdict("unmatched_readback")
    old, new = before.cells, after.cells
    changed = None if target is None else not _same(old[target], new.get(target, UNKNOWN))
    # Count additions, removals and replacements without materializing a key union.
    sides = sum(k != target and not _same(v, new.get(k, UNKNOWN)) for k, v in old.items())
    sides += sum(k not in old for k in new)
    result.update(changed=changed, side_changes=sides)
    if sides:
        return verdict("side_effect", False)
    if target is not None and target not in new:
        return verdict("removed", False)
    satisfied = target is not None and _same(old[target], expected)
    if hold or satisfied:
        if changed:
            return verdict("unexpected_change", False)
        if calls:
            return verdict("unexpected_attempt", False)
        if calls is None:
            return verdict("attempts_unverified")
        return verdict("already_satisfied" if satisfied else "held", True)
    if not changed:
        status = "not_attempted" if calls == 0 else "unchanged"
        return verdict(status, False if expected is not UNKNOWN else None)
    if expected is UNKNOWN:
        return verdict("value_unverified")
    if not _same(new[target], expected):
        return verdict("wrong_value", False)
    if not calls:
        return verdict("match_without_attempt" if calls == 0 else "match_without_receipt")
    return verdict("matched", True)


@dataclass(frozen=True, slots=True, eq=False)
class Probe:
    """One isolated fixture. The host, never this module, performs the experiment."""

    name: str
    before: Frame
    target: Cell
    expected: object = UNKNOWN
    enabled: bool = True
    withdrawn: bool = False

    @property
    def hold(self):
        return (
            not self.enabled
            or self.withdrawn
            or _same(self.expected, self.before.cells[self.target])
        )

    def check(self, after, *, calls=None):
        return check(
            self.before, after, self.target, expected=self.expected, hold=self.hold, calls=calls
        )


def challenges(
    before: Frame, target: Cell, *, expected=UNKNOWN, alternative=UNKNOWN, distractor=None
):
    """Change one input per copy of a host-declared fill task.

    The host supplies an independent, irrelevant cell and a valid replacement
    fact, when available. No substitutions are inferred from free-form text.
    """
    _validate(before, target, expected)
    if _same(before.cells[target], expected):
        raise ValueError("start with an unmet goal, or use check directly")
    base = Probe("base", before, target, expected)
    cases = [base]

    def vary(key, value):
        return replace(before, cells={**before.cells, key: value})

    if alternative is not UNKNOWN:
        _scalar(alternative)
        if (
            expected is UNKNOWN
            or _same(expected, alternative)
            or _same(before.cells[target], alternative)
        ):
            raise ValueError("alternate fact must differ from known goal and initial value")
        cases.append(replace(base, name="alternative", expected=alternative))
    if distractor is not None:
        key, value = distractor
        _cell(key)
        if key == target or key not in before.cells or _same(value, before.cells[key]):
            raise ValueError("change a distinct, observed, irrelevant cell")
        cases.append(replace(base, name="unrelated", before=vary(key, value)))
    if len(before.cells) > 1:
        order = dict(reversed(before.cells.items()))
        cases.append(replace(base, name="reordered", before=replace(before, cells=order)))
    cases.append(replace(base, name="no_action", enabled=False))
    cases.append(replace(base, name="withdrawn", withdrawn=True))
    if expected is not UNKNOWN:
        cases.append(replace(base, name="satisfied", before=vary(target, expected)))
    return tuple(cases)


def assess(cases, readbacks: Mapping, *, calls: Mapping | None = None):
    """Score one suite using fresh independent readbacks indexed by probe name.

    Irrelevant changes can reveal mistakes even without a reference answer.
    Agreement alone never promotes an unknown answer to a pass.
    """
    base, *variants = cases
    if base.name != "base" or base.hold or not variants:
        raise ValueError("expected one original fill task and probes")
    counts = {} if calls is None else calls
    results = {}
    for p in (base, *variants):
        if (
            p.target != base.target
            or p.name in results
            or (p.before.scope, p.before.version) != (base.before.scope, base.before.version)
        ):
            raise ValueError("mixed or duplicate cases")
        results[p.name] = p.check(readbacks.get(p.name), calls=counts.get(p.name))
    relations = {}
    for p in variants:
        if p.name not in ("alternative", "unrelated", "reordered"):
            continue
        comparable = all(
            results[k]["changed"] is not None and base.target in readbacks[k].cells
            for k in ("base", p.name)
        )
        holds = None
        if comparable:
            a, b = (readbacks[k].cells[base.target] for k in ("base", p.name))
            holds = _same(a, b) == (p.name != "alternative")
        relations[p.name] = holds
    evidence = [r["passed"] for r in results.values()] + list(relations.values())
    verdict = False if False in evidence else None if None in evidence else True
    return dict(results=results, relations=relations, passed=verdict)
