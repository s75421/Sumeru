"""Canonical serialization and record seals shared by storage and verification."""

import hashlib
import json


def dump(x):
    return json.dumps(x, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def sha(b):
    return hashlib.sha256(b if isinstance(b, bytes) else dump(b).encode()).hexdigest()


def require(t, reason):
    if not t:
        raise ValueError(reason)


SOURCE = "uid request_sha sha text_sha codec project subject actor kind uri session family parent seen observed meta".split()
FACT = "sid field value op v0 v1 ref lo hi".split()


def seal(r, fields):
    return sha([r[k] for k in fields])
