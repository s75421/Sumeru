"""Single resident desktop for Sumeru 4.0, scoped to the Windows logon session."""

import ctypes as ct
import os
import sys
import traceback
from ctypes import wintypes as w
from datetime import datetime
from pathlib import Path

HOME = Path(__file__).resolve().parent
os.environ["SUMERU_HOME"] = str(HOME / "data")
os.environ["SUMERU_LIBRARY"] = str(HOME / "data" / "library")
os.environ["SUMERU_MODELS"] = str(HOME / "data" / "standalone" / "models")
PREFIX = "Local\\Sumeru.Memory4.Desktop." + str(os.stat(HOME).st_ino) + "."
k = ct.WinDLL("kernel32", use_last_error=True)


def api(name, result, *args):
    fn = getattr(k, name)
    fn.restype, fn.argtypes = result, args
    return fn


create_mutex = api("CreateMutexW", w.HANDLE, w.LPVOID, w.BOOL, w.LPCWSTR)
open_mutex = api("OpenMutexW", w.HANDLE, w.DWORD, w.BOOL, w.LPCWSTR)
create_event = api("CreateEventW", w.HANDLE, w.LPVOID, w.BOOL, w.BOOL, w.LPCWSTR)
signal = api("SetEvent", w.BOOL, w.HANDLE)
clear = api("ResetEvent", w.BOOL, w.HANDLE)
wait = api("WaitForSingleObject", w.DWORD, w.HANDLE, w.DWORD)
close = api("CloseHandle", w.BOOL, w.HANDLE)


def checked(value):
    if not value:
        raise ct.WinError(ct.get_last_error())
    return value


def pending(handle):
    n = wait(handle, 0)
    if n not in (0, 258):
        raise ct.WinError(ct.get_last_error())
    return n == 0


def resident(events, path=None, setup=None):
    import tkinter as tk

    from sumeru import Memory
    from sumeru.gui import View

    root = tk.Tk()
    root.withdraw()
    view = View(root, path)
    with Memory(path) as app:
        number = app.store.one("select count(*) from source")
    msg = f"已連接記憶庫，共 {number} 份原件。按 × 收到背景，使用桌面「須彌芥－關」退出。"
    view.status.set(msg)
    root.protocol("WM_DELETE_WINDOW", root.withdraw)
    stopping = False

    def dispatch():
        nonlocal stopping
        if pending(events["stop"]):
            stopping = True
            if view.busy:
                view.status.set("待本次操作完成後退出。")
        if pending(events["show"]):
            stopping = False
            root.deiconify()
            root.lift()
        if stopping and not view.busy:
            root.destroy()
            return
        root.after(200, dispatch)

    if setup:
        setup(root, view, events)
    checked(signal(events["ready"]))
    try:
        root.after(0, dispatch)
        root.mainloop()
    finally:
        clear(events["ready"])


def run(mode, prefix=PREFIX, path=None, setup=None):
    if mode not in ("background", "show", "stop", "status"):
        raise ValueError(mode)
    events = {}
    mutex = None
    try:
        for name in ("show", "stop", "ready"):
            events[name] = checked(create_event(None, name == "ready", False, prefix + name))
        if mode in ("status", "stop"):
            mutex = open_mutex(0x100000, False, prefix + "instance")
            if not mutex and ct.get_last_error() != 2:
                raise ct.WinError(ct.get_last_error())
            existing = bool(mutex)
        else:
            ct.set_last_error(0)
            mutex = checked(create_mutex(None, False, prefix + "instance"))
            existing = ct.get_last_error() == 183
        if mode == "status":
            return ("ready" if pending(events["ready"]) else "starting") if existing else "off"
        if mode == "stop":
            if existing:
                checked(clear(events["show"]))
                checked(signal(events["stop"]))
            return "stopping" if existing else "off"
        if mode == "show":
            checked(clear(events["stop"]))
            checked(signal(events["show"]))
        if not existing:
            resident(events, path, setup)
        return "ok"
    finally:
        for handle in events.values():
            close(handle)
        if mutex:
            close(mutex)


if __name__ == "__main__":
    try:
        result = run(sys.argv[1] if len(sys.argv) > 1 else "show")
        if sys.stdout:
            print(result)
    except Exception:
        if not os.access(HOME, os.W_OK):
            raise
        with (HOME / "desktop-error.log").open("a", encoding="utf8") as log:
            print(datetime.now().isoformat(), file=log)
            traceback.print_exc(file=log)
        raise
