"""Build the Windows x64 ZIP from a checked wheel and a stock CPython 3.12 distribution."""

import argparse
import hashlib
import struct
import sys
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from release import audit_wheel, ensure, source_files


def build(python, wheels, output):
    ensure(
        sys.platform == "win32" and sys.version_info[:2] == (3, 12) and struct.calcsize("P") == 8,
        "Use Windows CPython 3.12 x64",
    )
    source = dict(source_files())
    audit_wheel(wheels, source)
    wheel = next(wheels.glob("*.whl"))
    checks = {}
    with ZipFile(output, "x", compression=ZIP_DEFLATED) as z:

        def put(path, data):
            key = "Sumeru/" + path
            ensure(key.casefold() not in checks, "duplicate name " + key)
            ensure(".." not in Path(path).parts and not Path(path).is_absolute(), "invalid name")
            checks[key.casefold()] = hashlib.sha256(data).hexdigest()
            entry = ZipInfo(key, (2025, 1, 1, 0, 0, 0))
            entry.compress_type = ZIP_DEFLATED
            z.writestr(entry, data)

        def add(path):
            put("runtime/" + path.relative_to(python).as_posix(), path.read_bytes())

        for name in (
            "python.exe",
            "pythonw.exe",
            "python3.dll",
            "python312.dll",
            "LICENSE.txt",
            "vcruntime140.dll",
            "vcruntime140_1.dll",
        ):
            add(python / name)
        for name in ("Lib", "DLLs", "tcl"):
            for item in sorted((python / name).rglob("*")):
                rel = item.relative_to(python)
                if not item.is_file() or set(rel.parts) & {
                    "__pycache__",
                    "site-packages",
                    "test",
                    "tests",
                    "idlelib",
                    "nmake",
                    "ensurepip",
                    "venv",
                }:
                    continue
                if item.suffix.lower() in (
                    ".pyc",
                    ".pyo",
                    ".pdb",
                    ".chm",
                    ".lib",
                    ".sh",
                ) or item.name.startswith("_test"):
                    continue
                ensure(item.resolve().is_relative_to(python), "outside distribution")
                add(item)
        put("runtime/python312._pth", b".\r\nLib\r\nDLLs\r\nLib/site-packages\r\n")
        with ZipFile(wheel) as package:
            for name in sorted(package.namelist()):
                put("runtime/Lib/site-packages/" + name, package.read(name))
        for n, data in source.items():
            if n.startswith("integrations/hermes/") or n.startswith("docs/") or n.endswith(".md"):
                if n.startswith("docs/"):
                    data = data.replace(b"../src/sumeru/", b"../runtime/Lib/site-packages/sumeru/")
                if n == "integrations/hermes/README.md":
                    data = data.replace(
                        "[自動測試](../../tests/test_hermes.py)".encode(),
                        "原始碼包的自動測試".encode(),
                    )
                put(n, data)
        put("desktop.pyw", source["tools/desktop.py"])
        for label, mode in [("開", "show"), ("關", "stop"), ("背景啟動", "background")]:
            launch = f"""Option Explicit
Dim shell, top, q
Set shell = CreateObject("WScript.Shell")
top = CreateObject("Scripting.FileSystemObject").GetParentFolderName(WScript.ScriptFullName)
q = Chr(34)
shell.Run q & top & "\\runtime\\pythonw.exe" & q & " -I -B -X utf8 " & q & top & "\\desktop.pyw" & q & " {mode}", 0, False
"""
            put("須彌芥－" + label + ".vbs", launch.replace("\n", "\r\n").encode("ascii"))
        cmd = """@echo off
setlocal
set "SUMERU_HOME=%~dp0data"
set "SUMERU_LIBRARY=%~dp0data\\library"
set "SUMERU_MODELS=%~dp0data\\standalone\\models"
"%~dp0runtime\\python.exe" -I -B -X utf8 -m sumeru %*
exit /b %ERRORLEVEL%
"""
        put("sumeru.cmd", cmd.replace("\n", "\r\n").encode("ascii"))
        for label, mode in [("開啟介面", "show"), ("結束背景", "stop")]:
            put(
                label + ".cmd",
                (
                    '@echo off\r\nstart "" "%~dp0runtime\\pythonw.exe" -I -B -X utf8 "%~dp0desktop.pyw" '
                    + mode
                    + "\r\n"
                ).encode("ascii"),
            )
        put("使用說明.txt", b"\xef\xbb\xbf" + source["docs/four.md"])
    with ZipFile(output) as z:
        ensure(len(z.infolist()) == len(checks), "missing file")
        for item in z.namelist():
            ensure(
                hashlib.sha256(z.read(item)).hexdigest() == checks[item.casefold()],
                "mismatch " + item,
            )
    print(len(checks), hashlib.sha256(output.read_bytes()).hexdigest(), output.name)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("wheel_dir", type=Path)
    p.add_argument("archive", type=Path)
    args = p.parse_args()
    build(Path(sys.base_prefix).resolve(), args.wheel_dir, args.archive)
