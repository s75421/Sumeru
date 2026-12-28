"""Local, derived SQLite access paths. No transcript imports or background model calls."""

import contextlib
import ctypes
import datetime
import json
import os
import sqlite3
import subprocess
import sys
import time
import uuid
from pathlib import Path

from .config import data_home, vault_path

# These are live projections, so visibility, later corrections and classification
# revisions take effect at commit, even between two maintenance runs.
SOURCE = {
    "sm47_parents": "CREATE INDEX sm47_parents ON source(parent,project,seen) WHERE parent IS NOT NULL",
    "sm47_origin": "CREATE INDEX sm47_origin ON source(project,family,seen)",
    "sm47_content": "CREATE INDEX sm47_content ON source(sha,project,seen)",
    "sm47_layers": """CREATE VIEW sm47_layers AS
 SELECT s.id,s.kind,s.project,s.subject,s.seen,s.sha,
 (SELECT active FROM visibility WHERE sid=s.id ORDER BY tx DESC LIMIT 1) AS active,
 (SELECT max(rev) FROM assignment WHERE sid=s.id) AS revision,
 CASE s.kind WHEN 'user' THEN '使用者原話' WHEN 'tool' THEN '工具觀測'
    WHEN 'assistant' THEN '模型回覆' WHEN 'summary' THEN '衍生摘要'
    WHEN 'document' THEN '文件' WHEN 'library' THEN '文件' ELSE '其他來源' END AS role
 FROM source s""",
    "sm47_classes": """CREATE VIEW sm47_classes AS
 SELECT c.id,c.project,c.subject,c.role,c.active,c.revision,l.method,
 CASE WHEN instr(l.tag,'/')>0 THEN substr(l.tag,1,instr(l.tag,'/')-1) ELSE '標籤' END AS axis,l.tag
 FROM sm47_layers c JOIN labels l ON l.sid=c.id AND l.rev=c.revision""",
}
TURNS = {
    "sm47_channel": "CREATE INDEX sm47_channel ON agent37(kind,id DESC)",
    "sm47_timeline": """CREATE VIEW sm47_timeline AS SELECT id,root,tid,at,project,kind,
 CASE kind WHEN 'user' THEN '使用者原話' WHEN 'assistant' THEN '模型回覆'
 WHEN 'jobs' THEN '執行紀錄' WHEN 'checkpoint' THEN '續接點'
 WHEN 'scope' THEN '範圍' ELSE '其他事件' END AS role FROM agent37""",
}


def boot_id():
    # SystemBootEnvironmentInformation.BootIdentifier stays stable through wall-clock adjustments.
    if os.name == "nt":
        buf = ctypes.create_string_buffer(64)
        count = ctypes.c_ulong()
        rc = ctypes.windll.ntdll.NtQuerySystemInformation(90, buf, len(buf), ctypes.byref(count))
        if rc or count.value < 16 or not any(buf.raw[:16]):
            raise OSError("boot id unavailable")
        return str(uuid.UUID(bytes_le=buf.raw[:16]))
    return str(uuid.UUID(Path("/proc/sys/kernel/random/boot_id").read_text().strip()))


def read(p):
    try:
        r = json.loads(p.read_bytes())
        return r if isinstance(r, dict) else {}
    except (ValueError, OSError):
        return {}


def write(path, obj):
    tmp = path.with_suffix("." + uuid.uuid4().hex + ".tmp")
    try:
        with tmp.open("xb") as f:
            f.write(json.dumps(obj, ensure_ascii=False, indent=2).encode("utf8"))
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


@contextlib.contextmanager
def single(folder):
    # OS lifetime lock, automatically released if the worker exits.
    with (folder / "maintenance.lock").open("a+b") as f:
        f.seek(0)
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            yield False
        else:
            yield True


def connect(p, mode):
    if p.is_symlink() or not p.is_file() or p.resolve() != p.absolute():
        raise ValueError("missing or redirected bank")
    db = sqlite3.connect(p.as_uri() + "?mode=" + mode, uri=True, timeout=0.20)
    db.execute("pragma cache_size=-2048")
    return db


def names(c):
    return dict(
        c.execute("select name,sql from sqlite_master where type in ('table','index','view')")
    )


def install(p, paused):
    with contextlib.closing(connect(p, "rw")) as c:
        objects = names(c)
        if c.execute("pragma user_version").fetchone()[0] != 400 or not all(
            x in objects
            for x in ("source", "manifest4", "assignment", "visibility", "labels", "piece", "raw")
        ):
            raise ValueError("unknown bank")
        # Only add missing derived objects. All writes roll back together.
        plan = dict(SOURCE)
        if "agent37" in objects:
            plan.update(TURNS)
        missing = []
        for key, sql in plan.items():
            if key not in objects:
                missing.append(sql)
            elif sql != objects[key]:
                raise ValueError("name collision " + key)
        if missing:
            if paused():
                raise InterruptedError()
            end = time.monotonic() + 1.0
            c.set_progress_handler(lambda: int(time.monotonic() > end), 5000)
            with c:
                c.execute("begin immediate")
                for sql in missing:
                    if paused():
                        raise InterruptedError()
                    c.execute(sql)
                if paused():
                    raise InterruptedError()
            c.set_progress_handler(None, 0)
        return len(missing)


def snapshot(p):
    with contextlib.closing(connect(p, "ro")) as c:
        end = time.monotonic() + 2.5
        c.set_progress_handler(lambda: int(time.monotonic() > end), 10000)
        c.execute("begin")
        result = {}
        plan = names(c)
        if not all(plan.get(k) == v for k, v in SOURCE.items()):
            return {"狀態": "尚未完成整理"}

        def counts(sql):
            return dict(c.execute(sql))

        result["現行分層"] = counts(
            "SELECT role,count(*) FROM sm47_layers WHERE active=1 GROUP BY role"
        )
        result["歷史原件"] = c.execute(
            "SELECT count(*) FROM sm47_layers WHERE active=0"
        ).fetchone()[0]
        result["現行分類軸與原件數"] = counts(
            "SELECT axis,count(distinct id) FROM sm47_classes WHERE active=1 GROUP BY axis ORDER BY count(distinct id) DESC,axis LIMIT 24"
        )
        result["缺分類版本或可見性"] = c.execute(
            "SELECT count(*) FROM sm47_layers WHERE revision IS NULL OR active IS NULL"
        ).fetchone()[0]
        result["工具觀測次數、不同摘錄、不同結果指紋"] = list(
            c.execute("""SELECT count(*),count(distinct c.sha),count(distinct json_extract(s.meta,'$.result_sha'))
        FROM sm47_layers c JOIN source s ON c.id=s.id WHERE c.kind='tool' and c.active=1""").fetchone()
        )
        if "sm47_timeline" in plan:
            result["原始事件統計（含歷史）"] = counts(
                "SELECT role,count(*) FROM sm47_timeline GROUP BY role"
            )
            if "seal38" in plan:
                result["對話缺少收錄印記"] = c.execute(
                    """SELECT count(*) FROM sm47_timeline t WHERE kind IN ('user','assistant') AND NOT EXISTS(SELECT 1 FROM seal38 WHERE id=t.id)"""
                ).fetchone()[0]
        return result


def watch(data, auto=False, boot=None, refresh_fn=None):
    folder = data / "maintenance47"
    folder.mkdir(exist_ok=True)
    state = folder / "status.json"

    def paused():
        return (
            (data / "passive-paused").exists()
            or (data / "context-paused").exists()
            or (auto and (folder / "disabled").exists())
        )

    if paused():
        return {"狀態": "已暫停"}
    with single(folder) as acquired:
        if not acquired:
            return {"狀態": "整理中"}
        try:
            key = boot or boot_id()
        except OSError:
            if auto:
                return {"狀態": "未取得本次開機識別"}
            key = ""
        prev = read(state)
        if key and auto and prev.get("boot") == key and prev.get("狀態") == "完成":
            return {"狀態": "本次開機已整理"}
        start = time.perf_counter()
        info = {
            "時間": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
            "boot": key,
            "狀態": "進行中",
            "整理庫數": 0,
            "新增索引與檢視": 0,
            "待查": [],
        }
        write(state, info)
        try:
            main = data / "vault.sqlite3"
            banks = [main] + sorted((data / "passive").glob("*.sqlite3"))
            for i, p in enumerate(banks):
                if paused():
                    raise InterruptedError()
                if time.perf_counter() - start > 35:
                    info["待查"].append("超過時間預算")
                    break
                try:
                    info["新增索引與檢視"] += install(p, paused)
                    info["整理庫數"] += 1
                except (ValueError, sqlite3.Error, OSError) as e:
                    if isinstance(e, InterruptedError):
                        raise
                    info["待查"].append(("主庫 " if i == 0 else "個人庫 ") + type(e).__name__)
                    continue
                if i == 0:
                    setup = read(folder / "settings.json")
                    if setup.get("source_policy") and not paused():
                        if refresh_fn is None:
                            from .library_refresh import refresh as refresh_fn
                        result = refresh_fn(p, Path(setup["source_policy"]), paused=paused)
                        info["文件比對"] = result
                        if any(result.get(k) for k in ("deferred", "missing", "errors")):
                            info["待查"].append("部分文件待處理")
                time.sleep(0.02)
            info["狀態"] = "部分完成" if info["待查"] else "完成"
        except InterruptedError:
            info["狀態"] = "已暫停"
        except Exception as e:
            info["狀態"] = "未完成"
            info["待查"].append(type(e).__name__)
        info["耗時毫秒"] = round(1000 * (time.perf_counter() - start), 1)
        write(state, info)
        return info


def report(data, bank):
    folder = data / "maintenance47"
    state = read(folder / "status.json")
    state.pop("boot", None)
    info = {
        "登入整理": "關閉" if (folder / "disabled").exists() else "允許執行，需另有啟動設定",
        "上次整理（全庫）": state or "尚未執行",
        "目前選取的庫": snapshot(bank),
        "說明": "分層依來源與事件種類。指紋不同不等於互相獨立。舊版本保留，沒有重算向量。",
    }
    return info


def launch(home, auto=False):
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(
        subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0
    )
    return subprocess.Popen(
        [
            sys.executable,
            "-I",
            "-B",
            "-X",
            "utf8",
            "-m",
            "sumeru.organize",
            "--login" if auto else "--manual",
        ],
        creationflags=flags,
        env=dict(os.environ, SUMERU_HOME=str(home)),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


if __name__ == "__main__":
    if sys.argv[1:] not in (["--login"], ["--manual"]):
        raise SystemExit(2)
    auto = sys.argv[1] == "--login"
    for wait in [0, 15, 45] if auto else [0]:
        time.sleep(wait)
        status = watch(vault_path(data_home()).parent, auto)
        if status["狀態"] != "部分完成" or not any("OperationalError" in x for x in status["待查"]):
            break
    raise SystemExit(0 if status["狀態"] in ("完成", "本次開機已整理") else 1)
