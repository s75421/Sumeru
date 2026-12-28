"""Short-lived file-bound coordinates. No field names, values or raw paths on disk."""

import hashlib
import json
import os
import time
import uuid
from pathlib import Path


def signal(data):
    return Path(data) / "hermes-cell.json"


def clear(data, owner):
    f = signal(data)
    try:
        if json.loads(f.read_bytes()).get("owner") == owner:
            f.unlink(missing_ok=True)
    except (ValueError, OSError, AttributeError):
        pass


def publish(data, path, digest, row, key, column, owner):
    f = signal(data)
    clear(data, owner)
    if (f.parent / "passive-paused").exists():
        return
    f.parent.mkdir(parents=True, exist_ok=True)
    temp = f.with_suffix("." + uuid.uuid4().hex + ".tmp")
    try:
        identity = hashlib.sha256(
            os.path.normcase(str(Path(path).resolve())).encode("utf8")
        ).hexdigest()
        now = time.time()
        temp.write_bytes(
            json.dumps(
                dict(
                    path_id=identity,
                    version=digest,
                    row=row,
                    key=key,
                    column=column,
                    owner=owner,
                    at=now,
                )
            ).encode()
        )
        os.replace(temp, f)
    finally:
        temp.unlink(missing_ok=True)
