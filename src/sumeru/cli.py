import argparse
import json
import sys
from pathlib import Path

from . import Memory, __version__


def _unique_keys(items):
    result = dict(items)
    if len(result) != len(items):
        raise ValueError("duplicate JSON key")
    return result


def main():
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    try:
        execute()
    except Exception as exc:
        print(
            json.dumps(
                dict(ok=False, error=type(exc).__name__, reason=str(exc)), ensure_ascii=False
            ),
            file=sys.stderr,
        )
        raise SystemExit(1)


def execute():
    ap = argparse.ArgumentParser(description="須彌芥 4.0 獨立外部記憶")
    ap.add_argument("--version", action="version", version="Sumeru " + __version__)
    ap.add_argument("--db", type=Path, help="記憶庫檔案路徑")
    cmd = ap.add_subparsers(dest="cmd")
    for name, description in {
        "rebuild": "從核對過的原件重建兩種文字索引",
        "checkpoint": "建立外部核對摘要",
        "demo": "用臨時資料庫驗證一次寫入與引用",
        "selftest": "在隔離的資料庫執行驗收題庫與關係檢查",
        "gui": "開啟桌面操作介面",
        "status": "檢查資料庫狀態",
        "check": "逐筆核對原件與索引",
        "backup": "備份目前記憶庫",
        "sync": "從舊版文件庫匯入資料",
        "index": "用已提供的本機模型補建向量",
    }.items():
        cmd.add_parser(name, help=description)
    for action in ("across", "corroborate"):
        c = cmd.add_parser(
            action, help="逐庫找原文" if action == "across" else "逐份解開原件，另查漏檢"
        )
        c.add_argument("--project", required=True)
        c.add_argument("--subject", default="預設")
        c.add_argument("--query", required=True)
        c.add_argument("--known")
        if action == "across":
            c.add_argument("--top", type=int, default=5)
            c.add_argument("paths", type=Path, nargs="+")
    c = cmd.add_parser("migrate", help="複製 3.x 記憶庫至新的 4.0 檔案")
    c.add_argument("source", type=Path)
    c.add_argument("destination", type=Path)
    c = cmd.add_parser("audit", help="核對原件、索引及外部摘要")
    c.add_argument("--against", type=Path)
    c = cmd.add_parser("bundle", help="產生不依賴模型的原文摘錄及核對資料")
    c.add_argument("--project", required=True)
    f = c.add_mutually_exclusive_group(required=True)
    f.add_argument("--field")
    f.add_argument("--query")
    c.add_argument("--subject", default="預設")
    c.add_argument("--known")
    c.add_argument("--valid")
    c.add_argument("--budget", type=int, default=900)
    c.add_argument("--limit", type=int, default=8)
    c = cmd.add_parser("json", help="執行檔案或標準輸入中的 JSON 請求")
    c.add_argument("file", nargs="?", default="-")
    for name, args in [
        ("search", ["query"]),
        ("record", ["text"]),
        ("import", ["path"]),
        ("timeline", ["field"]),
        ("evidence", ["field"]),
        ("trace", []),
        ("export", ["path"]),
    ]:
        p = cmd.add_parser(
            name,
            help={
                "record": "保存原話",
                "import": "保存檔案",
                "search": "檢索原文",
                "trace": "回查指定原件",
                "timeline": "查詢欄位歷史",
                "evidence": "檢視支持與衝突證據",
                "export": "匯出原始檔案",
            }[name],
        )
        if name in ("trace", "export"):
            p.add_argument("sid", type=int)
        for arg in args:
            p.add_argument(arg)
        if name in ("search", "timeline", "evidence", "record", "import"):
            for k in ("project", "subject", "valid"):
                p.add_argument("--" + k)
        if name in ("search", "timeline", "evidence"):
            p.add_argument("--known")
        if name in ("record", "import"):
            for k in ("actor", "kind", "session", "family", "uid", "until", "op", "uri"):
                p.add_argument("--" + k)
            for k in ("ref", "parent"):
                p.add_argument("--" + k, type=int)
        if name == "search":
            p.add_argument("--tag")
            p.add_argument("--top", type=int)
            p.add_argument("--explore", action="store_true", help="列出尚未核對關聯的相似候選")
            p.add_argument("--history", action="store_true")
            p.add_argument("--lexical", dest="semantic", action="store_false")
        if name in ("search", "trace"):
            p.add_argument("--rev", type=int)
        if name == "trace":
            p.add_argument("--piece", type=int)
            p.add_argument("--fact", type=int)
            p.add_argument("--known")
            p.add_argument("--full", action="store_true")
    rpc = cmd.add_parser("work", help="輸入工作歷程或配對試驗 JSON，以本機的獨立資料庫記錄或追查")
    rpc.add_argument("request", type=Path, help="JSON 請求檔")
    focus = cmd.add_parser("work-context", help="依原件、物件版本與缺少的欄位查回原話")
    focus.add_argument("request", nargs="?", default="-", help="JSON 請求檔，預設讀取標準輸入")
    args = vars(ap.parse_args())
    db = args.pop("db")
    name = args.pop("cmd")
    if name == "work-context":
        from .workcontext import execute_context

        path = args["request"]
        raw = (
            getattr(sys.stdin, "buffer", sys.stdin).read()
            if path == "-"
            else Path(path).read_bytes()
        )
        payload = json.loads(raw, object_pairs_hook=_unique_keys)
        print(json.dumps(execute_context(db, payload), ensure_ascii=False, allow_nan=False))
        return
    if name == "work":
        from .work import execute_request

        if not db:
            raise ValueError("請用 --db 指定工作歷程資料庫")
        payload = json.loads(args["request"].read_text("utf-8-sig"))
        print(json.dumps(execute_request(db, payload), ensure_ascii=False, allow_nan=False))
        return
    if name == "demo":
        from .demo import run_demo

        print(json.dumps(run_demo(), ensure_ascii=False, indent=2))
        return
    if name == "selftest":
        from .conversation.assurance import run_checks

        ok, message = run_checks()
        print(message)
        if not ok:
            raise SystemExit(1)
        return
    if name is None:
        ap.print_help()
        return
    if name == "gui":
        from .gui import run

        return run(db)
    if name == "across":
        from .shelf import across

        result = across(**args)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        if not result["ok"]:
            raise SystemExit(1)
        return
    if name == "migrate":
        from .vault.catalog import migrate

        print(json.dumps(migrate(**args), ensure_ascii=False, indent=2))
        return
    from .config import data_home, vault_path

    dest = db or vault_path(data_home())
    if name == "json":
        f = args["file"]
        request = json.loads(
            sys.stdin.buffer.read().decode("utf-8-sig")
            if f == "-"
            else Path(f).read_text(encoding="utf-8-sig")
        )
        batch = request if isinstance(request, list) else [request]
        if not all(isinstance(x, dict) and isinstance(x.get("action"), str) for x in batch):
            raise ValueError("請提供含 action 的 JSON 請求")
        creates = any(x["action"] in ("record", "learn", "import", "sync") for x in batch)
    else:
        creates = name in ("record", "import", "sync")
    if not creates and (not dest.is_file() or dest.stat().st_size == 0):
        raise FileNotFoundError("找不到既有記憶庫，未建立空庫")
    with Memory(db) as app:
        if name == "json":
            if isinstance(request, list):
                if any(x["action"] in ("backup", "export") for x in batch):
                    raise ValueError("備份與匯出會另寫檔案，請各自單獨呼叫。")
                with app.store.atomic():
                    result = [app.call(**x) for x in batch]
                    json.dumps(result, ensure_ascii=False)
            else:
                result = app.call(**request)
        elif name == "check":
            result = app.call("status", deep=True)
        elif name == "audit":
            path = args.get("against")
            expected = json.loads(path.read_text("utf-8-sig")) if path else None
            result = app.call("audit", expected=expected)
        else:
            result = app.call(name, **{k: v for k, v in args.items() if v is not None})
        print(json.dumps(result, ensure_ascii=False, indent=2))
        if name in ("check", "status", "audit", "corroborate") and not result["ok"]:
            raise SystemExit(1)
