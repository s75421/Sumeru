"""Optional, reversible file deltas. No package imports, network calls or database edits."""

import argparse
import base64
import hashlib
import json
import os
import stat
import sys
import tempfile
from pathlib import Path

EXPECTED = "9d93d6e93ed7ed4716fbf67fd8b816f6d784193f6895b1d650f15e6460e61c28"


def require(ok, message):
    if not ok:
        raise ValueError(message)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def paths(component, root):
    file = Path(__file__).with_name("changes.json")
    raw = file.read_bytes()
    require(sha(raw) == EXPECTED, "changes.json differs from this tool")
    entries = json.loads(raw)[component]
    portable = (
        component == "sumeru" and (root / "runtime/Lib/site-packages/sumeru").is_dir()
    )
    result = []
    for entry in entries:
        rel = entry["path"]
        if portable and rel.startswith("src/"):
            rel = "runtime/Lib/site-packages/" + rel[4:]
        result.append((safe(root, rel), entry))
    return result, portable


def safe(root, rel):
    p = root
    for s in Path(rel).parts:
        require(s not in ("..", ".") and not Path(s).anchor, "invalid path")
        p = p / s
        require(
            not p.is_symlink() and not getattr(p, "is_junction", lambda: False)(),
            "link: " + s,
        )
    require(
        p.parent.is_dir() and p.resolve() == p,
        "missing folder or redirected path: " + rel,
    )
    if p.exists():
        require(
            p.is_file() and p.stat().st_nlink == 1,
            "expected unshared regular file: " + rel,
        )
    return p


def current(p):
    return p.read_bytes() if p.exists() else None


def digest(data):
    return sha(data.replace(b"\r\n", b"\n")) if data is not None else None


def translate(path, data, item, undo):
    start, end = ("patched", "base") if undo else ("base", "patched")
    existing = digest(data)
    if existing == item[end]:
        return data
    require(existing == item[start], "unrecognized file: " + item["path"])
    if item[end] is None:
        return None
    raw = data or b""
    lines = raw.replace(b"\r\n", b"\n").decode("utf8").splitlines(keepends=True)
    for chunk in reversed(item["hunks"]):
        at = chunk["new_at" if undo else "old_at"]
        orig = chunk["add" if undo else "remove"]
        require(
            lines[at : at + len(orig)] == orig, "unexpected lines in " + item["path"]
        )
        lines[at : at + len(orig)] = chunk["remove" if undo else "add"]
    result = "".join(lines).encode()
    require(sha(result) == item[end], "incorrect delta: " + item["path"])
    if b"\r\n" in raw:
        require(
            b"\n" not in raw.replace(b"\r\n", b""), "mixed newlines: " + item["path"]
        )
        result = result.replace(b"\n", b"\r\n")
    if path.suffix == ".py":
        compile(result, str(path), "exec")
    return result


def wheel_row(relative, content):
    checksum = base64.urlsafe_b64encode(hashlib.sha256(content).digest()).rstrip(b"=")
    return (
        relative.encode() + b",sha256=" + checksum + b"," + str(len(content)).encode()
    )


def plan(component, root, undo=False):
    files, portable = paths(component, root)
    changes = {}
    states = set()
    for p, item in files:
        data = current(p)
        output = translate(p, data, item, undo)
        if item["base"] != item["patched"]:
            states.add("base" if digest(data) == item["base"] else "patched")
        if data != output:
            changes[p] = (data, output)
    if portable:
        base = root / "runtime/Lib/site-packages"
        record = safe(
            root,
            "runtime/Lib/site-packages/sumeru_external_memory-4.7.0.dist-info/RECORD",
        )
        old = updated = record.read_bytes()
        for p, (prior, after) in changes.items():
            if p.is_relative_to(base):
                rel = p.relative_to(base).as_posix()
                before = wheel_row(rel, prior)
                require(
                    updated.count(before) == 1, "wheel RECORD does not match " + rel
                )
                updated = updated.replace(before, wheel_row(rel, after))
        if old != updated:
            changes[record] = (old, updated)
    return changes, states


def write(path, expected, new):
    require(current(path) == expected, "file changed during operation: " + path.name)
    if new is None:
        # Only exact, unmodified files introduced by this kit are removable.
        path.unlink()
        return
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=".compat-")
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(new)
            stream.flush()
            os.fsync(stream.fileno())
        if expected is not None:
            os.chmod(name, stat.S_IMODE(path.stat().st_mode))
        else:
            os.chmod(name, 0o644)
        require(
            current(path) == expected, "file changed during operation: " + path.name
        )
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def commit(changes):
    done = []
    try:
        for f, (old, new) in changes.items():
            write(f, old, new)
            done.append(f)
        for f, (_, new) in changes.items():
            require(current(f) == new, "readback failed: " + f.name)
    except BaseException:
        errors = []
        for f in reversed(done):
            try:
                old, new = changes[f]
                write(f, new, old)
            except (OSError, ValueError):
                errors.append(f.name)
        if errors:
            print(
                "Rollback incomplete. Use the offline backup for:",
                errors,
                file=sys.stderr,
            )
        raise


def main():
    parser = argparse.ArgumentParser(
        description="Inspect by default. Stop the affected host first. Work on a detached test copy."
    )
    parser.add_argument("component", choices=["sumeru", "lcm", "chronicle"])
    parser.add_argument(
        "folder", type=Path, help="Sumeru distribution root or individual plugin folder"
    )
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument(
        "--apply", action="store_true", help="Apply verified file changes"
    )
    modes.add_argument(
        "--undo", action="store_true", help="Undo exact changes from this kit"
    )
    args = parser.parse_args()
    root = args.folder.expanduser().resolve(strict=True)
    require(root.is_dir(), "Expected a folder")
    changes, states = plan(args.component, root, args.undo)
    print(args.component, ", ".join(sorted(states)), len(changes), "file(s) to change")
    for p in changes:
        print(" ", p.relative_to(root))
    if not (args.apply or args.undo):
        print("CHECK ONLY. No files changed.")
        return
    if not changes:
        print("Already in the requested state.")
        return
    if args.component == "sumeru":
        require(
            not any((root / "data/connections").glob("*.json")),
            "Active desktop links. Disconnect from every profile first.",
        )
    require(
        len(states) == 1,
        "Mixed installation. Inspect the backup and restore the original set first.",
    )
    commit(changes)
    print("Verified. Restart affected hosts and use a new test session.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, SyntaxError) as exc:
        sys.exit("STOP: " + str(exc))
