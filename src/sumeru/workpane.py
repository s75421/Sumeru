"""Desktop bridge for explicit, bounded local spreadsheet savepoints."""

import csv
import hashlib
import io
import json
import os
import threading
from dataclasses import dataclass
from pathlib import Path

from .config import data_home
from .workspace import Workspace

MAX_BYTES = 2 * 1024 * 1024
MAX_ROWS = 2500
MAX_CELLS = 60000


def _json(x):
    return json.dumps(x, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _digest(text):
    return hashlib.sha256(text.encode("utf8")).hexdigest()


@dataclass
class Sheet:
    path: Path
    headers: tuple
    rows: list
    digest: str

    def index(self, column):
        if column not in self.headers:
            raise ValueError("找不到原本的識別欄，請確認表頭。")
        rows = {}
        for row in self.rows:
            key = row[column]
            if not key.strip() or len(key.encode()) > 512:
                raise ValueError("識別欄有空值或超過 512 位元組。請另選一欄。")
            if key in rows:
                raise ValueError("識別欄有重複值，請改用每筆都不同的固定編號。")
            rows[key] = row
        return rows


def read_sheet(path):
    """Parse a small UTF-8 snapshot. Opening a file does not publish any events."""
    path = Path(path).resolve(strict=True)
    if not path.is_file():
        raise ValueError("請選擇一般 CSV 檔案。")
    with path.open("rb") as f:
        blob = f.read(MAX_BYTES + 1)
    if len(blob) > MAX_BYTES:
        raise ValueError("檔案超過 2 MiB。這個視窗適合小型清單。")
    try:
        text = blob.decode("utf-8-sig")
    except UnicodeError as exc:
        raise ValueError("請另存為 UTF-8 CSV 再開啟。") from exc
    if "\0" in text:
        raise ValueError("CSV 含有無法顯示的空字元。")
    reader = csv.reader(io.StringIO(text, newline=""), strict=True)
    rows = []
    try:
        headers = tuple(next(reader, []))
        if not 2 <= len(headers) <= 48 or any(
            not h.strip() or len(h.encode()) > 512 for h in headers
        ):
            raise ValueError("表頭需有 2 至 48 欄，每欄具名且不超過 512 位元組。")
        if len(set(headers)) != len(headers):
            raise ValueError("表頭有重複欄名，請先確認。")
        for row in reader:
            if not row:
                continue
            if len(row) != len(headers):
                raise ValueError(f"第 {reader.line_num} 行的欄數與表頭不同。")
            if len(rows) >= MAX_ROWS or (len(rows) + 1) * len(headers) > MAX_CELLS:
                raise ValueError("這個視窗一次最多 2,500 筆、60,000 個資料格。")
            rows.append(dict(zip(headers, row)))
    except csv.Error as exc:
        raise ValueError(f"無法讀取 CSV，請檢查第 {reader.line_num} 行附近。") from exc
    return Sheet(path, headers, rows, hashlib.sha256(blob).hexdigest())


def _scope(sheet, column):
    return "sheet:" + _digest(_json([os.path.normcase(str(sheet.path)), column]))


def save_or_restore(sheet, column, field, *, selected=None):
    """Reopen the original. selected=None restores, an explicit list saves."""
    fresh = read_sheet(sheet.path)
    if selected is not None and fresh.digest != sheet.digest:
        raise ValueError("檔案在選取後已變動。請重新開啟，確認內容再存。")
    by_id = fresh.index(column)
    if field not in fresh.headers:
        raise ValueError("找不到原本的核對欄，請重新開啟檔案。")
    if selected is not None:
        if not 1 <= len(selected) <= 32 or len(set(selected)) != len(selected):
            raise ValueError("請選取 1 至 32 筆不同的資料。")
        if any(key not in by_id for key in selected):
            raise ValueError("選取的編號已不存在。")
    scope = _scope(fresh, column)
    db = data_home() / "standalone" / "workmarks.sqlite3"
    with Workspace(db, actor="desktop-csv", workspace=scope) as book, book.batch():
        keys = selected
        if keys is None:
            keys = [c["id"] for c in book.resolve()["candidates"]]
        for key in keys:
            if key not in by_id:
                book.delete(key, version="absent", source=scope)
                continue
            row = by_id[key]
            encoded = _json(row)
            if len(encoded.encode()) > 16384:
                raise ValueError("所選資料中有一筆編碼後超過 16 KiB，未保存本次變動。")
            book.put(key, version=_digest(encoded), fields=row, source=scope)
        if selected is not None:
            book.select(list(selected), source=scope)
        result = book.resolve(field)
        if selected is None and result["selection"]:
            # Compare against the user's saved choice, not the preceding read.
            # No second database, watchers or new copies of cell contents.
            pinned = book.resolve(field, at=result["selection"])
            result["changes"] = compare_selection(pinned, result, by_id)
    return fresh, result


_STATES = {
    "empty": "此檔案和識別欄尚無存檔。",
    "selected": "選取仍有效。",
    "common": "各筆此欄相同，仍有多個物件。",
    "alternatives": "欄值不同或資料不足，請分別核對。",
    "stale": "原選取已變更或缺少物件，請重新核對。",
}
_ITEM = {
    "current": "符合",
    "deleted": "已不在表內",
    "stale": "版次或身分已變",
    "unknown": "欄值空白",
    "missing": "無原件",
}


def compare_selection(pinned, current, by_id):
    if pinned["selection"] != current["selection"] or pinned["field"] != current["field"]:
        raise ValueError("需要相同的選取版本及核對欄位。")
    prior = {v["id"]: v for v in pinned["candidates"]}
    changes = {}
    for row in current["candidates"]:
        key = row["id"]
        original = prior[key]
        if original["state"] != "current":
            continue
        # Same ID does not prove the object is still the same. The live cell
        # is compared for diagnostics only, never substituted into resolve().
        cell = by_id.get(key, {}).get(current["field"])
        if original["value"] != cell:
            changes[key] = dict(
                saved=original["value"],
                now=cell,
                state="unknown" if cell is not None and not cell.strip() else row["state"],
                source=original["event"],
                observed=row["event"],
            )
    return changes


def handover(sheet, column, result):
    """A small source-labelled excerpt; a partial value must not look complete."""

    def brief(value):
        s = _json(value)
        return s if len(s) <= 120 else "（過長，請查原表）"

    lines = [
        f"工作存檔　{brief(sheet.path.name)}　識別欄 {brief(column)}　核對欄 {brief(result['field'])}",
        _STATES[result["state"]],
    ]
    if result["state"] in ("common", "selected"):
        lines.append("核對值　" + brief(result["value"]))
    for i, row in enumerate(result["candidates"]):
        key = brief(row["id"])
        desc = _ITEM[row["state"]]
        version = (row["selected_version"] or "")[:12]
        line = f"{key}　{desc}　存檔版 {version}"
        if row["state"] == "current":
            line += "　" + brief(row["value"])
        change = result.get("changes", {}).get(row["id"])
        if change:
            line += f"　與存檔不同（事件 {change['source']} → {change['observed']}），請核對"
        if len("\n".join(lines)) + len(line) > 1600:
            lines.append(f"另有 {len(result['candidates']) - i} 筆未列出，請回原表核對。")
            break
        lines.append(line)
    return "\n".join(lines)


def _short(s, size):
    return (s[:size] + ("…" if len(s) > size else "")).replace("\n", " ").replace("\r", " ")


def pane(view):
    """Add a self-contained desktop tab. No timers or file watchers."""
    from tkinter import filedialog, ttk

    tab = view.tab("工作存檔")
    view.label(tab, "CSV 工作存檔獨立於上方記憶庫。只儲存選取列與其變更，原檔維持原樣。")
    first = view.line(tab)
    file_label = ttk.Label(first, text="UTF-8 CSV　最多 2 MiB、2,500 筆", width=25)
    file_label.pack(side="right", fill="x", expand=True, padx=6)
    second = view.line(tab)
    view.label(second, "固定編號欄", False)
    key = ttk.Combobox(second, state="readonly", width=18)
    key.pack(side="left", padx=4)
    view.label(second, "核對欄位", False)
    field = ttk.Combobox(second, state="readonly", width=18)
    field.pack(side="left", padx=4)
    ttk.Label(second, text="Ctrl / Shift 可複選，最多 32 筆").pack(side="left", padx=6)
    frame = ttk.Frame(tab)
    frame.pack(fill="both", expand=True)
    grid = ttk.Treeview(
        frame, columns=("key", "field", "row"), show="headings", height=4, selectmode="extended"
    )
    scroll = ttk.Scrollbar(frame, command=grid.yview, orient="vertical")
    scroll.pack(side="right", fill="y")
    grid.configure(yscrollcommand=scroll.set)
    grid.pack(fill="both", expand=True, side="left")
    for name, title, width in (
        ("key", "編號", 160),
        ("field", "核對值", 180),
        ("row", "其他欄位摘錄", 300),
    ):
        grid.heading(name, text=title)
        grid.column(name, width=width, minwidth=65, stretch=name == "row")
    bar = view.line(tab)
    details = view.box(tab, 5)
    view.write(
        details,
        "先開啟清單，選擇每一筆都有的固定編號，再選一列或多列存檔。\n下次開啟同一路徑和編號欄，按「還原並核對」。需要交給 Hermes 時，請核對下方文字再複製。",
    )
    sheet = None

    def draw(picks=()):
        grid.delete(*grid.get_children())
        if not sheet:
            return
        k, v = key.get(), field.get()
        others = [h for h in sheet.headers if h not in (k, v)][:3]
        selected = []
        for i, row in enumerate(sheet.rows):
            line = "　".join(f"{_short(h, 12)} {_short(row[h], 26)}" for h in others)
            grid.insert(
                "", "end", iid=str(i), values=(_short(row[k], 75), _short(row[v], 96), line)
            )
            if row[k] in picks:
                selected.append(str(i))
        if selected:
            grid.selection_set(selected)
            grid.see(selected[0])
        file_label.configure(
            text=f"{len(sheet.rows)} 筆　{_short(sheet.path.name, 48)}　{_short(str(sheet.path.parent), 70)}"
        )

    def changed(event):
        if not sheet:
            return
        indices = grid.selection() if event.widget is field else ()
        draw()
        if indices:
            grid.selection_set(indices)
        view.write(details, "已變更欄位。請重新存檔或還原核對。")

    key.bind("<<ComboboxSelected>>", changed)
    field.bind("<<ComboboxSelected>>", changed)

    def submit(job, done):
        if view.busy:
            view.status.set("上一項操作進行中，請稍候。")
            return
        view.busy = True
        view.status.set("正在讀取工作清單…")
        view.write(details, "")

        def worker():
            try:
                view.events.put((done, job(), None))
            except Exception as exc:
                view.events.put((done, None, str(exc)))

        threading.Thread(target=worker, daemon=False).start()

    def opened(new):
        nonlocal sheet
        sheet = new
        for selector, default in ((key, 0), (field, 1)):
            previous = selector.get()
            selector.configure(values=sheet.headers)
            selector.current(
                sheet.headers.index(previous) if previous in sheet.headers else default
            )
        draw()
        view.write(details, "請核對識別欄與核對欄位。還原會重新讀檔，沿用上次主動保存的選取。")

    def choose():
        filename = filedialog.askopenfilename(
            parent=view.root,
            title="開啟 UTF-8 清單",
            filetypes=[("CSV", "*.csv"), ("所有檔案", "*")],
        )
        if filename:
            submit(lambda: read_sheet(filename), opened)

    def act(save):
        if not sheet:
            view.status.set("請先開啟 CSV 清單。")
            return
        snapshot = sheet
        k, v = key.get(), field.get()
        ids = [snapshot.rows[int(i)][k] for i in grid.selection()] if save else None

        def display(pair):
            nonlocal sheet
            sheet, res = pair
            for widget, col in ((key, k), (field, v)):
                widget.configure(values=sheet.headers)
                widget.set(col)
            fresh = {c["id"] for c in res["candidates"] if c["state"] in ("current", "unknown")}
            draw(fresh if res["state"] != "stale" else ())
            view.write(details, handover(sheet, k, res))
            msg = ("已存檔　" if save else "核對完成　") + _STATES[res["state"]]
            if res.get("changes"):
                msg += f"　有 {len(res['changes'])} 筆核對欄位與選取當時不同或已缺漏"
            view.status.set(msg)

        submit(lambda: save_or_restore(snapshot, k, v, selected=ids), display)

    def copy():
        text = details.get("1.0", "end-1c")
        if not text.strip():
            return
        view.root.clipboard_clear()
        view.root.clipboard_append(text)
        view.status.set("下方文字已複製，尚未送出。")

    view.button(first, "開啟 CSV", choose)
    view.button(bar, "保存選取", lambda: act(True))
    view.button(bar, "還原並核對", lambda: act(False))
    view.button(bar, "複製下方交接文字", copy)
    return tab
