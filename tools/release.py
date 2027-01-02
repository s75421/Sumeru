"""Audit a candidate and optionally create a repeatable source ZIP. No network access."""

import argparse
import hashlib
import re
import stat
import subprocess
import tomllib
from pathlib import Path, PurePosixPath
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = "release-files.txt"
NEEDED = {
    "pyproject.toml",
    "src/sumeru5/hermes.py",
    "src/sumeru/conversation/receipt504.py",
    "src/sumeru/conversation/delivery503.py",
    "integrations/hermes/sumeru-recall/passive506.py",
    "src/sumeru5/capture.py",
    "src/sumeru/conversation/notices.py",
    "src/sumeru/conversation/counterevidence.py",
    "src/sumeru/context/workscope.py",
    "src/sumeru5/journal.py",
    "tests/audit_cases.json",
    "README.md",
    "src/sumeru/conversation/reference.json",
    "src/sumeru/vault/schema.sql",
    "src/sumeru/__init__.py",
    "integrations/hermes/sumeru-recall/plugin.yaml",
    ".github/workflows/check.yml",
}
PRIVATE_PATH = re.compile(
    r"(?i)(?:(?<![\\\w])[a-z]:[\\/]+[\w.-]+[\\/]|/(?:Users|home|mnt)/[\w.-]+/)"
)
SECRET = re.compile(
    r"(?:-----BEGIN (?:[A-Z0-9]+ )?PRIVATE KEY-----|(?:gh[pousr]_|github_pat_|sk-)[A-Za-z0-9_-]{20,}|AKIA[0-9A-Z]{16})"
)
EMAIL = re.compile(r"(?i)\b[\w.+-]+@[\w.-]+\.[a-z]{2,}\b")


def ensure(ok, message):
    if not ok:
        raise ValueError(message)


def inspect_text(name, blob):
    text = blob.decode("utf8")
    for rule, label in [
        (PRIVATE_PATH, "machine path"),
        (SECRET, "credential-like text"),
        (EMAIL, "email-like text"),
    ]:
        found = rule.search(text)
        if found:
            line = text.count("\n", 0, found.start()) + 1
            raise ValueError(f"{name} line {line} contains {label}. Review before release.")
    ensure("\0" not in text, f"unexpected binary content in {name}")


def source_files():
    names = (ROOT / MANIFEST).read_text("utf8").splitlines()
    ensure(len(names) == len(set(names)) and NEEDED.issubset(names), "invalid source inventory")
    ensure(MANIFEST in names, "inventory missing from itself")
    if (ROOT / ".git").exists():
        listing = subprocess.check_output(["git", "ls-files", "-z"], cwd=ROOT).decode("utf8")
        tracked = set(listing.rstrip("\0").split("\0"))
        delta = tracked.symmetric_difference(names)
        ensure(not delta, f"Git inventory differs from manifest {sorted(delta)}")
        result = subprocess.run(["git", "diff", "--quiet", "--"], cwd=ROOT)
        ensure(result.returncode == 0, "working files and Git index differ")
    for name in sorted(names):
        rel = PurePosixPath(name)
        ensure(
            not rel.is_absolute()
            and ".." not in rel.parts
            and "\\" not in name
            and ":" not in name
            and name == rel.as_posix()
            and ".git" not in rel.parts,
            f"invalid entry {name}",
        )
        path = ROOT / name
        ensure(path.resolve() == path and path.is_file(), f"missing file or link {name}")
        allowed = (
            rel.suffix in {".md", ".py", ".toml", ".yml", ".yaml"}
            or name in NEEDED
            or name in {MANIFEST, ".gitignore", ".gitattributes", "LICENSE"}
        )
        ensure(allowed, f"unexpected source file format {name}")
        blob = path.read_bytes()
        inspect_text(name, blob)
        yield name, blob


def audit_wheel(folder, sources):
    wheels = list(folder.glob("*.whl"))
    ensure(len(wheels) == 1, "expected one wheel")
    expected = {
        k.removeprefix("src/"): v
        for k, v in sources.items()
        if k.startswith(("src/sumeru/", "src/sumeru5/"))
    }
    version = re.search(r'__version__\s*=\s*"([^"]+)"', expected["sumeru/_version.py"].decode())[1]
    project = tomllib.loads(sources["pyproject.toml"].decode())["project"]
    metadata = project["name"].replace("-", "_") + "-" + version + ".dist-info/"
    with ZipFile(wheels[0]) as z:
        names = z.namelist()
        ensure(len(set(names)) == len(names), "duplicate wheel entry")
        actual = {n for n in names if not n.startswith(metadata)}
        ensure(
            actual == set(expected),
            f"wheel payload mismatch {actual.symmetric_difference(expected)}",
        )
        ensure(
            {metadata + n for n in ("METADATA", "RECORD", "WHEEL", "entry_points.txt")}
            <= set(names),
            "incomplete wheel metadata",
        )
        for name in names:
            blob = z.read(name)
            if name in expected:
                ensure(blob == expected[name], f"wheel contains a stale copy of {name}")
            else:
                ensure(
                    name[len(metadata) :]
                    in {
                        "METADATA",
                        "RECORD",
                        "WHEEL",
                        "entry_points.txt",
                        "top_level.txt",
                        "licenses/LICENSE",
                        "licenses/NOTICE.md",
                    },
                    f"unexpected wheel metadata {name}",
                )
                inspect_text(name, blob)
    print("Verified wheel", wheels[0].name, len(names), "files")


def archive(path, sources):
    path.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(path, "x") as z:
        for name, blob in sources.items():
            item = ZipInfo("Sumeru/" + name, date_time=(2025, 1, 1, 0, 0, 0))
            item.create_system = 3
            item.external_attr = (stat.S_IFREG | 0o644) << 16
            z.writestr(item, blob, compress_type=ZIP_DEFLATED, compresslevel=9)
    with ZipFile(path) as z:
        ensure(z.testzip() is None, "archive CRC mismatch")
        for name, blob in sources.items():
            ensure(z.read("Sumeru/" + name) == blob, f"archive mismatch {name}")
    print(hashlib.sha256(path.read_bytes()).hexdigest(), path.name)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--check", action="store_true", help="audit source files only (default)")
    p.add_argument("--wheel-dir", type=Path)
    p.add_argument("--archive", type=Path)
    args = p.parse_args()
    sources = dict(source_files())
    print("Verified source inventory", len(sources), "files")
    if args.wheel_dir:
        audit_wheel(args.wheel_dir, sources)
    if args.archive:
        archive(args.archive, sources)


if __name__ == "__main__":
    main()
