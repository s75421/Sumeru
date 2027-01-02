"""Local desktop client. Only runs when the user opens it."""

import json
import queue
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, ttk
from tkinter.scrolledtext import ScrolledText

from . import Memory
from .vault.integrity import require

KIND = {
    "使用者原話": "user",
    "本機文件": "document",
    "工具實測": "tool",
    "官方資料": "official",
    "第三方資料": "third_party",
    "AI 回覆": "assistant",
    "衍生摘要": "summary",
}


def showtags(tags):
    return "　".join(tags[:35]) + (" …" if len(tags) > 35 else "")


class View:
    def __init__(self, root, path):
        self.root = root
        self.path = path
        self.busy = False
        self.events = queue.Queue()
        root.title("須彌芥 5.1.0　｜　獨立外部記憶")
        root.geometry(
            f"{min(1100, root.winfo_screenwidth() - 30)}x{min(860, root.winfo_screenheight() - 85)}"
        )
        root.minsize(
            min(root.winfo_screenwidth() - 30, 900), min(root.winfo_screenheight() - 85, 660)
        )
        # Keep controls reachable on scaled displays and short laptop screens.
        scale = min(
            float(root.tk.call("tk", "scaling")),
            1.5,
            (root.winfo_screenheight() - 95) / 480,
            (root.winfo_screenwidth() - 40) / 700,
        )
        root.tk.call("tk", "scaling", max(1.0, scale))
        style = ttk.Style(root)
        style.theme_use("clam")
        root.option_add("*Font", "{Microsoft JhengHei UI} 10")
        style.configure(
            ".", font=("Microsoft JhengHei UI", 10), background="#f4f6f4", foreground="#163536"
        )
        style.configure("TButton", padding=(10, 5), background="#e1ebe6")
        style.configure("TNotebook.Tab", padding=(10, 8))
        style.map(
            "TNotebook.Tab",
            background=[("selected", "#145b50")],
            foreground=[("selected", "white")],
        )
        style.configure("Treeview", rowheight=30, fieldbackground="white")
        style.map(
            "Treeview", background=[("selected", "#237366")], foreground=[("selected", "white")]
        )
        self.vars = {}
        self.status = tk.StringVar(value="可直接搜尋，也可在「新增記憶」保存原話或檔案。")
        tk.Label(
            root,
            text="  須彌芥   /   5.1.0     獨立外部記憶",
            anchor="w",
            bg="#163f3c",
            fg="#f4fcf9",
            font=("Microsoft JhengHei UI", 16, "bold"),
            pady=12,
        ).pack(fill="x")
        ttk.Label(root, textvariable=self.status, padding=9, anchor="w").pack(
            side="bottom", fill="x"
        )
        self.memory_toolbar()
        self.book = ttk.Notebook(root)
        self.book.pack(fill="both", expand=True, padx=12, pady=9)
        search, new, hist, note, manage = [
            self.tab(x) for x in ("檢索", "新增記憶", "時間軸與衝突", "原文與分類", "資料維護")
        ]
        self.note = note
        self.new = new
        self.audit_tab = self.tab("驗收回執")
        self.label(
            self.audit_tab,
            "請先選擇個人庫。回執記錄當次實際檢查的項目，模型自行回報的完成度不列入判定。",
        )
        row = self.line(self.audit_tab)
        self.entry(row, "專案", "ap", 14, True)
        self.button(row, "讀取最近回執", self.load_receipts)
        self.button(row, "查看記憶取捨", self.load_choices)
        self.button(row, "核對手上的檔案", self.match_receipt)
        self.reports = []
        checks = self.tab("可靠性與效益")
        from sumeru.library.pane import pane

        from .workpane import pane as work_pane

        pane(self)
        work_pane(self)
        self.label(
            checks, "自測在隔離試驗庫執行。原件核對及使用結果採用上方選取的記憶庫，可選個人庫。"
        )
        bar = self.line(checks)
        self.entry(bar, "專案", "test_project", 14, True)
        for label, cmd in [
            ("驗收器自測", "selftest"),
            ("核對記憶原件", "witness"),
            ("查看使用結果", "performance"),
            ("模型能力紀錄", "limits"),
            ("壓縮接續", "continuity"),
        ]:
            self.button(
                bar,
                label,
                lambda x=cmd: self.submit(
                    x, lambda a: self.write(self.health_text, a), project=self.v("test_project")
                ),
            )
        self.health_text = self.box(checks, 16)
        self.write(
            self.health_text,
            "選擇要執行的檢查。原件核對列出最多 80 組欄位，會標記衝突、缺乏有效值及需要重新確認的原句。\n\n使用結果會按實際驗收回執整理，沒有獨立對照時不能推定哪條記憶造成改善。",
        )
        self.rt = ttk.Treeview(
            self.audit_tab,
            columns=("sid", "time", "project", "outcome", "reason"),
            show="headings",
            height=8,
        )
        for k, t, w in zip(
            self.rt["columns"],
            ("原件", "收錄時間", "專案", "獨立判定", "原因"),
            (60, 171, 96, 135, 260),
        ):
            self.rt.heading(k, text=t)
            self.rt.column(k, width=w, minwidth=38, stretch=k == "reason")
        self.rt.pack(fill="both", expand=True, pady=4)
        self.rt.bind("<<TreeviewSelect>>", lambda _: self.receipt_detail())
        self.audit_text = self.box(self.audit_tab, 10)
        line = self.line(search)
        self.entry(line, "問題或關鍵字", "q", 45, True).bind("<Return>", lambda _: self.find())
        self.button(line, "搜尋", self.find)
        self.button(line, "逐份查漏", self.compare_raw)
        self.explore = tk.BooleanVar()
        ttk.Checkbutton(line, text="展開相似候選", variable=self.explore).pack(side="left")
        line = self.line(search)
        for k, n in [("p", "專案"), ("s", "對象"), ("tag", "標籤"), ("rev", "分類版本")]:
            self.entry(line, n, k, 10, True)
        line = self.line(search)
        self.all = tk.BooleanVar()
        ttk.Checkbutton(line, text="含舊文件版本", variable=self.all).pack(side="left")
        self.fast = tk.BooleanVar()
        ttk.Checkbutton(line, text="只用字詞與分類", variable=self.fast).pack(side="left")
        self.button(line, "開啟選取原文", self.open_hit)
        self.button(line, "最近紀錄", self.recent)
        self.tree = ttk.Treeview(
            search,
            columns=("id", "project", "subject", "source", "text"),
            show="headings",
            height=7,
        )
        for c, n, w in zip(
            self.tree["columns"], ("編號", "專案", "對象", "來源", "引文"), (55, 100, 85, 110, 510)
        ):
            self.tree.heading(c, text=n)
            self.tree.column(c, width=w, minwidth=40, stretch=c == "text")
        self.tree.pack(fill="both", expand=True, pady=6)
        self.tree.bind("<Double-1>", lambda _: self.open_hit())
        self.tree.bind("<<TreeviewSelect>>", lambda _: self.preview())
        self.previewbox = self.box(search, 7)
        self.hits = []
        self.label(
            new,
            "先保存原文，再自動分類與索引。明確寫出欄位較容易還原狀態，例如「引擎改為 Basalt」。",
        )
        line = self.line(new)
        self.entry(line, "專案", "np", 14, True)
        self.entry(line, "對象", "ns", 14, True)
        self.entry(line, "發言者", "actor", 12, True)
        line = self.line(new)
        self.label(line, "來源", False)
        self.kind = ttk.Combobox(line, values=list(KIND), state="readonly", width=13)
        self.kind.current(0)
        self.kind.pack(side="left")
        self.entry(line, "會話", "session", 10, True)
        self.entry(line, "來源家族", "family", 12, True)
        self.entry(line, "衍生自原件編號", "parent", 6)
        line = self.line(new)
        self.entry(line, "生效", "valid", 18, True)
        self.entry(line, "結束（不含）", "until", 18, True)
        self.entry(line, "更正或撤回事件編號", "ref", 6)
        self.label(
            new,
            "時間可留空或填 YYYY-MM-DD、含時間的 ISO 格式。未寫時區採 UTC+8。「今天暫時」只到當日結束。",
        )
        self.input = self.box(new, 6)
        line = self.line(new)
        self.button(line, "保存文字", self.record)
        self.button(line, "從檔案保存原件", self.import_file)
        self.label(
            new,
            "檔案按本機文件收錄，保留原始位元組。非 UTF-8 檔案僅索引檔名。以下顯示編號、事件與自動分類。",
        )
        self.receipt = self.box(new, 5)
        self.label(
            hist,
            "輸入要查的欄位。生效時間決定要看哪個時點，已知時間決定只使用當時已收錄的證據。日期代表當日結束。",
        )
        line = self.line(hist)
        self.entry(line, "專案", "hp", 14, True)
        self.entry(line, "對象", "hs", 14, True)
        self.entry(line, "欄位", "field", 14, True)
        line = self.line(hist)
        self.entry(line, "生效時間", "hv", 18, True)
        self.entry(line, "已知時間", "hk", 18, True)
        self.button(line, "還原與比對", self.timeline)
        self.button(line, "連前後文查看", self.view_bundle)
        self.hout = self.box(hist, 21)
        line = self.line(note)
        self.entry(line, "原件編號", "id", 7)
        self.entry(line, "分類版本", "nr", 8)
        self.button(line, "讀取", self.trace)
        self.button(line, "匯出原件", self.export)
        self.button(line, "分類歷程", self.versions)
        self.button(
            line,
            "文件版本",
            lambda: self.submit("versions", lambda r: self.write(self.out, r), sid=self.num("id")),
        )
        self.label(note, "多個標籤用逗號分隔。修正會留存舊版，例如「專案/展覽」。")
        line = self.line(note)
        self.entry(line, "增加", "plus", 25, True)
        self.entry(line, "移除", "minus", 25, True)
        self.button(line, "儲存新版本", self.edit)
        self.out = self.box(note, 22)
        self.label(
            manage,
            "各項操作只作用於 本機獨立記憶庫。同步會從須彌芥舊文件庫複製新資料，保留舊版本。",
        )
        line = self.line(manage)
        for name, cmd in [
            ("資料統計", "status"),
            ("完整驗證", "check"),
            ("核對摘要", "checkpoint"),
            ("重建文字索引", "rebuild"),
            ("同步舊文件庫", "sync"),
            ("補建向量", "index"),
            ("建立備份", "backup"),
        ]:
            self.button(line, name, lambda key=cmd: self.admin(key))
        self.label(manage, "新增詞彙規則時會一併標記同專案的既有資料和今後新資料。原件不受影響。")
        line = self.line(manage)
        self.entry(line, "專案", "rp", 10, True)
        self.entry(line, "包含詞彙", "term", 15, True)
        self.entry(line, "加上標籤", "rt", 15, True)
        self.button(line, "新增規則", self.rule)
        line = self.line(manage)
        self.button(line, "查看分層與整理結果", lambda: self.maintenance(False))
        self.button(line, "立即整理全部庫", lambda: self.maintenance(True))
        self.aout = self.box(manage, 15)
        for k in ("np", "hp", "rp"):
            self.vars[k].set("一般")
        for k in ("ns", "hs"):
            self.vars[k].set("預設")
        self.vars["field"].set("引擎")
        self.root.report_callback_exception = lambda exc, val, tb: self.status.set(
            "請檢查輸入　" + str(val)
        )
        from .config import data_home
        from .start import Start

        self.start = Start(self)
        if self.path is None:
            data_home().mkdir(parents=True, exist_ok=True)
            (data_home() / "desktop-started").touch()
        self.root.after(110, self.poll)

    def memory_toolbar(self):
        from .config import data_home, vault_path

        self.main_file = Path(self.path) if self.path else vault_path(data_home())
        self.marker = self.main_file.parent / "passive-paused"
        line = self.line(self.root)
        self.label(line, "記憶庫", False)
        self.banks = ttk.Combobox(line, width=19, state="readonly", postcommand=self.refresh_banks)
        self.banks.pack(side="left", padx=5)
        self.refresh_banks()
        self.banks.current(0)
        self.banks.bind("<<ComboboxSelected>>", lambda e: self.switch_bank())
        self.button(line, "重新整理", self.refresh_banks)
        self.context_marker = self.main_file.parent / "context-paused"
        self.context_button = ttk.Button(line, command=self.toggle_context)
        self.context_button.pack(side="left", padx=2)
        self.passive = ttk.Button(line, command=self.toggle_passive)
        self.passive.pack(side="left", padx=4)
        self.button(line, "Hermes", lambda: self.book.select(self.start.tab))
        self.refresh_marker()

    def load_choices(self):
        from sumeru.context.review import explain

        def fill(data):
            self.rt.delete(*self.rt.get_children())
            self.reports = []
            self.write(self.audit_text, explain(data))

        self.submit("choices", fill, project=self.v("ap"))

    def load_receipts(self):
        def fill(items):
            self.rt.delete(*self.rt.get_children())
            self.reports = items
            for i, r in enumerate(items):
                self.rt.insert(
                    "", "end", iid=str(i), values=[r.get(k, "") for k in self.rt["columns"]]
                )
            if items:
                self.rt.selection_set("0")
                self.receipt_detail()
            else:
                self.write(
                    self.audit_text,
                    "本庫沒有符合條件的回執。請在上方切換至個人庫，或清空專案欄後再查。",
                )

        self.submit("receipts", fill, project=self.v("ap"))

    def receipt_detail(self):
        sel = self.rt.selection()
        if not sel or not self.reports:
            return
        r = self.reports[int(sel[0])]
        self.write(
            self.audit_text,
            "\n".join(
                [
                    r["outcome"] + "　" + r["reason"],
                    "判定範圍　" + str(r.get("scope") or "依舊版回執"),
                    "交叉核對　" + "、".join(r.get("checks") or ["本次未記錄"]),
                    "檢查項目　" + "、".join(r.get("metrics") or []),
                    "規格原件　"
                    + "、".join(
                        "本輪" if n == 0 else "#" + str(n) for n in r.get("evidence") or []
                    ),
                    "工作識別　" + str(r.get("sample") or "無"),
                    "輸入指紋　" + str(r.get("source_sha") or "無"),
                    "規格指紋　" + str(r.get("spec_sha") or "無"),
                    "成品指紋　" + str(r.get("artifact_sha256") or "無"),
                ]
            ),
        )
        return r

    def match_receipt(self):
        from sumeru.conversation.objective import match_file

        r = self.receipt_detail()
        if not r:
            self.status.set("請先讀取並選擇一筆驗收回執。")
            return
        file = filedialog.askopenfilename(title="選擇本機成品核對指紋")
        if file:
            result = match_file(r, file)
            self.status.set(result)
            self.audit_text.insert("1.0", result + "\n\n")

    def toggle_context(self):
        if self.context_marker.exists():
            self.context_marker.unlink()
        else:
            self.context_marker.parent.mkdir(exist_ok=True, parents=True)
            self.context_marker.touch()
        self.refresh_marker()
        self.status.set(
            "自動附證已暫停，仍可手動查詢。"
            if self.context_marker.exists()
            else "被動收錄開啟時，符合條件的新工作可自動附上驗收原件編號。"
        )

    def refresh_marker(self):
        self.context_button.configure(
            text="繼續自動附證" if self.context_marker.exists() else "暫停自動附證"
        )
        self.passive.configure(text="繼續被動收錄" if self.marker.exists() else "暫停被動收錄")

    def toggle_passive(self):
        if self.marker.exists():
            self.marker.unlink()
        else:
            self.marker.parent.mkdir(exist_ok=True, parents=True)
            self.marker.touch()
        self.refresh_marker()
        self.status.set(
            "已暫停新收錄，仍可查詢。"
            if self.marker.exists()
            else "新回合將自動收錄可辨識的決定與工作觀測。"
        )

    def refresh_banks(self):
        current = self.banks.get()
        self.files = {"主庫": self.main_file}
        for file in sorted(
            (self.main_file.parent / "passive").glob("*.sqlite3"),
            key=lambda f: f.stat().st_mtime_ns,
            reverse=True,
        ):
            self.files[file.stem] = file
        self.banks.configure(values=list(self.files))
        if current in self.files:
            self.banks.set(current)

    def switch_bank(self):
        sel = self.banks.get()
        if self.busy or self.input.get("1.0", "end").strip():
            self.banks.set(next((k for k, v in self.files.items() if v == self.path), "主庫"))
            self.status.set("待操作完成並處理完新增文字後再切換。")
            return
        self.path = self.files[sel]
        self.reports = []
        self.write(self.health_text, "已切換記憶庫，請重新查詢。")
        self.rt.delete(*self.rt.get_children())
        self.write(self.audit_text, "")
        for k in self.vars:
            self.vars[k].set("")
        for k in ("np", "hp", "rp"):
            self.vars[k].set("一般")
        for k in ("ns", "hs"):
            self.vars[k].set("預設")
        self.vars["field"].set("引擎")
        self.hits = []
        self.tree.delete(*self.tree.get_children())
        for box in (self.hout, self.out, self.receipt, self.aout, self.previewbox):
            self.write(box, "")
        self.book.select(0)
        self.explore.set(False)
        self.fast.set(True)
        self.recent()

    def tab(self, name):
        t = ttk.Frame(self.book, padding=10)
        self.book.add(t, text=name)
        return t

    def line(self, p):
        f = ttk.Frame(p)
        f.pack(fill="x", pady=4)
        return f

    def entry(self, p, txt, key, width, grow=False):
        self.label(p, txt, False)
        var = self.vars[key] = tk.StringVar()
        e = ttk.Entry(p, textvariable=var, width=width)
        e.pack(side="left", fill="x", expand=grow, padx=4)
        return e

    def button(self, p, t, fun):
        ttk.Button(p, text=t, command=fun).pack(side="left", padx=3)

    def label(self, p, t, full=True):
        a = ttk.Label(p, text=t, padding=4, wraplength=740)
        if full:
            a.pack(fill="x", pady=2)
        else:
            a.pack(side="left")

    def box(self, p, n):
        b = ScrolledText(
            p, height=n, wrap="word", relief="flat", padx=10, pady=10, spacing3=4, fg="#173b3b"
        )
        b.pack(fill="both", expand=True, pady=4)
        return b

    def write(self, w, s):
        w.delete("1.0", "end")
        w.insert("end", s if isinstance(s, str) else json.dumps(s, ensure_ascii=False, indent=2))

    def v(self, k):
        return self.vars[k].get().strip()

    def num(self, k):
        return int(self.v(k)) if self.v(k) else None

    def submit(self, cmd, cb, **kw):
        if self.busy:
            self.status.set("前一項操作仍在執行，請稍候。")
            return
        self.busy = True
        self.status.set("處理中…　" + cmd)

        def worker():
            try:
                with Memory(self.path) as app:
                    r = app.call(cmd, **kw)
                self.events.put((cb, r, None))
            except Exception as e:
                self.events.put((cb, None, str(e)))

        threading.Thread(target=worker, daemon=False).start()

    def poll(self):
        self.root.after(110, self.poll)
        try:
            cb, res, err = self.events.get_nowait()
        except queue.Empty:
            return
        self.busy = False
        if err is not None:
            self.status.set("未完成　" + err)
            return
        self.status.set("完成")
        cb(res)

    def recent(self):
        for k in ("q", "p", "s", "tag", "rev"):
            self.vars[k].set("")
        self.find()

    def compare_raw(self):
        if not self.v("p") or not self.v("q"):
            self.status.set("逐份查漏需要指定專案及原文片段。未指定對象時查「預設」。")
            return

        def show(r):
            self.write(self.previewbox, r)
            self.status.set(
                f"現行版本逐份查漏　原件命中 {r['originals']}，索引找回 {r['retrieved']}，遺漏 {len(r['missing'])}，多列 {len(r['unexpected'])}"
            )

        self.submit(
            "corroborate",
            show,
            project=self.v("p"),
            subject=self.v("s") or "預設",
            query=self.v("q"),
        )

    def find(self):
        def result(r):
            self.hits = r["hits"] + (r.get("suggestions", []) if self.explore.get() else [])
            self.tree.delete(*self.tree.get_children())
            self.write(self.previewbox, "")
            for i, h in enumerate(self.hits):
                self.tree.insert(
                    "",
                    tk.END,
                    iid=str(i),
                    values=(
                        h["id"],
                        h["project"],
                        h["subject"],
                        "相似候選" if h.get("anchor") is False else h["kind"],
                        " ".join(h["excerpt"].split())[:120],
                    ),
                )
            if self.hits:
                self.tree.selection_set("0")
            self.status.set(
                f"找到 {len(r['hits'])} 份原文候選　另有 {len(r.get('suggestions', []))} 份未確認相似項　"
                + " ".join(r["warnings"])
            )

        self.submit(
            "search",
            result,
            query=self.v("q"),
            project=self.v("p"),
            subject=self.v("s"),
            tag=self.v("tag"),
            rev=self.num("rev"),
            history=self.all.get(),
            semantic=not self.fast.get(),
            top=50,
        )

    def selected(self):
        a = self.tree.selection()
        return self.hits[int(a[0])] if a else None

    def preview(self):
        h = self.selected()
        if h:
            self.write(
                self.previewbox,
                h["excerpt"]
                + "\n\n"
                + h["uri"]
                + "\n字元區間 "
                + str(h["chars"])
                + "　原件位元組 "
                + str(h["raw_bytes"])
                + "　命中 "
                + ", ".join(h["channels"])
                + "\n"
                + showtags(h["tags"]),
            )

    def open_hit(self):
        h = self.selected()
        if h:
            self.vars["id"].set(str(h["id"]))
            self.vars["nr"].set(self.v("rev"))
            self.book.select(self.note)
            self.trace(h["piece"])

    def options(self):
        return dict(
            project=self.v("np") or "一般",
            subject=self.v("ns") or "預設",
            actor=self.v("actor"),
            session=self.v("session"),
            valid=self.v("valid") or None,
            until=self.v("until") or None,
            family=self.v("family") or None,
            parent=self.num("parent"),
            ref=self.num("ref"),
        )

    def saved(self, r):
        self.vars["id"].set(str(r["id"]))
        self.vars["nr"].set("")
        self.status.set(
            "已收錄原件 #"
            + str(r["id"])
            + ("　有索引警告，請查看回執" if r.get("index", {}).get("warnings") else "")
        )
        self.write(self.receipt, r)

    def record(self):
        text = self.input.get("1.0", "end-1c")
        require(text.strip(), "請輸入原話")
        self.submit("record", self.saved, text=text, kind=KIND[self.kind.get()], **self.options())

    def import_file(self):
        path = filedialog.askopenfilename()
        if path:
            self.submit("import", self.saved, path=path, **self.options())

    def view_bundle(self):
        def show(r):
            lines = [r["status"], r["context"]]
            if not r["complete"]:
                lines.append("未縮減原話。請展開時間軸逐筆核對。")
            for card in r["evidence"]:
                lines.append(
                    f"#{card['sid']}　{card['recorded']}　字元 {card['chars']}　位元組 {card['raw_bytes']}"
                )
            self.write(self.hout, "\n".join(lines))

        self.submit(
            "bundle",
            show,
            project=self.v("hp") or "一般",
            subject=self.v("hs") or "預設",
            field=self.v("field"),
            valid=self.v("hv") or None,
            known=self.v("hk") or None,
        )

    def timeline(self):
        def show(r):
            lines = [
                r["status"] + "　" + "、".join(str(x["value"]) for x in r["values"]),
                r["truth"] + "　來源家族 " + str(r["family_count"]),
                r["independence"],
                "",
            ]
            for x in r["history"]:
                lines.append(
                    f"事件 #{x['id']}　原件 #{x['source']}　{x['state']}　{x['op']}　{x['kind']} {x['actor']}　家族 {x['root_group']}\n生效 {x['valid']}　結束 {x['until'] or '未指定'}\n收錄 {x['known']}\n{x['quote']}\n"
                )
            lines += [
                "衝突事件 " + str(r["conflict_pairs"]),
                "重複引文 " + str(r["duplicates"]),
                "相似候選 " + str(r["similar"]),
            ]
            self.write(self.hout, "\n".join(lines))

        self.submit(
            "evidence",
            show,
            field=self.v("field"),
            project=self.v("hp") or "一般",
            subject=self.v("hs") or "預設",
            valid=self.v("hv"),
            known=self.v("hk"),
        )

    def trace(self, pc=None):
        def show(r):
            text = r.pop("quote")
            r.pop("L4")
            self.write(
                self.out,
                text[:20000]
                + ("\n（顯示前兩萬字，完整內容可匯出原件。）" if len(text) > 20000 else "")
                + "\n\n"
                + json.dumps(r, ensure_ascii=False, indent=2),
            )

        self.submit("trace", show, sid=self.num("id"), piece=pc, rev=self.num("nr"))

    def export(self):
        path = filedialog.asksaveasfilename(title="請選擇新檔名")
        if path:
            self.submit("export", lambda r: self.write(self.out, r), sid=self.num("id"), path=path)

    def versions(self):
        self.submit("taxonomy", lambda r: self.write(self.out, r), sid=self.num("id"))

    def edit(self):
        def split(k):
            return [x.strip() for x in self.v(k).replace("，", ",").split(",") if x.strip()]

        self.submit(
            "taxonomy",
            lambda r: self.write(self.out, r),
            operation="edit",
            sid=self.num("id"),
            add=split("plus"),
            remove=split("minus"),
        )

    def rule(self):
        self.submit(
            "taxonomy",
            lambda r: self.write(self.aout, r),
            operation="rule",
            project=self.v("rp"),
            term=self.v("term"),
            tag=self.v("rt"),
        )

    def maintenance(self, run):
        if self.busy:
            self.status.set("前一項操作仍在執行，請稍候。")
            return
        self.busy = True
        self.status.set("正在整理…" if run else "正在讀取分層…")
        bank = Path(self.path or self.main_file)
        data = self.main_file.parent

        def worker():
            try:
                from .organize import report, watch

                status = watch(data) if run else None
                output = report(data, bank)
                if status:
                    output = {"本次操作": status["狀態"], **output}

                def show(r):
                    self.write(self.aout, r)
                    if status:
                        self.status.set("整理　" + status["狀態"])

                self.events.put((show, output, None))
            except Exception as e:
                self.events.put((None, None, str(e)))

        threading.Thread(target=worker, daemon=False).start()

    def admin(self, k):
        def cb(r):
            return self.write(self.aout, r)

        if k == "check":
            self.submit("audit", cb)
        else:
            self.submit(k, cb)


def run(path=None):
    root = tk.Tk()
    View(root, path)
    root.mainloop()
