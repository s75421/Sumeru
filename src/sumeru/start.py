"""A small, isolated first-run example and optional Hermes setup."""

import os
import tempfile
import threading
from pathlib import Path
from tkinter import StringVar, filedialog, messagebox, ttk
from tkinter.scrolledtext import ScrolledText

from . import Memory
from . import connect as link
from .config import data_home

LANGS = ("繁體中文", "简体中文", "English")
COPY = [
    ("開始使用", "开始使用", "Start here"),
    ("先試查一筆記憶", "先试查一笔记忆", "Try a lookup"),
    (
        "不用帳號或模型。這個範例只寫入暫存庫，結束即清除。",
        "无需账号或模型。示例只写入临时库，结束即清除。",
        "No model or account needed. This example uses a temporary vault.",
    ),
    ("試查 A-484", "试查 A-484", "Find A-484"),
    (
        "舊表寫的是 1200 件，新表改成 1234 件，後來呢？",
        "旧表写的是 1200 件，新表改成 1234 件，后来呢？",
        "The old sheet said 1,200. A revision said 1,234. What happened next?",
    ),
    ("接入 Hermes（可選）", "接入 Hermes（可选）", "Connect Hermes (optional)"),
    ("設定檔", "配置目录", "Profile"),
    ("選資料夾", "选文件夹", "Choose folder"),
    ("選 Python", "选 Python", "Select Python"),
    ("接入 Hermes", "接入 Hermes", "Connect Hermes"),
    ("檢查連線", "检查连接", "Verify"),
    ("解除接入", "解除接入", "Disconnect"),
    (
        "找不到設定檔。可選取含 config.yaml 的 Hermes 資料夾，或繼續單獨使用。",
        "未找到配置。可选择含 config.yaml 的 Hermes 文件夹，也可继续单独使用。",
        "No profile found. Select a folder containing config.yaml or use Sumeru on its own.",
    ),
    (
        "外掛會在本機保存新對話、回覆和部分工具結果。解除接入會保留記憶。\n查到的片段會交給你使用的模型。",
        "插件会在本机保存新对话、回复和部分工具结果。解除接入会保留记忆。\n检索到的片段会交给你使用的模型。",
        "Installs a plugin for this profile. New messages, replies and some tool results can be saved locally. Retrieved text can reach your model provider. Disconnect keeps records.",
    ),
    (
        "已找到 Hermes，確認設定檔後即可接入。",
        "已找到 Hermes，确认配置后即可接入。",
        "Hermes detected. Confirm the profile and connect.",
    ),
    (
        "請選擇 Hermes 環境中的 Python。",
        "请选择 Hermes 环境中的 Python。",
        "Select Python from your Hermes environment.",
    ),
    (
        "設定檔與 Python 如下。請只使用你信任的安裝。確認繼續？",
        "配置目录和 Python 如下。请仅使用信任的安装。确认继续？",
        "Review this profile and interpreter. Only use a trusted installation. Continue?",
    ),
    (
        "偵測到舊外掛。會先備份，再替換。",
        "发现旧插件。将先备份，再替换。",
        "Existing plugin found. Back it up and replace it?",
    ),
    (
        "正在驗證，可能需要一兩分鐘，請稍候。",
        "正在验证，可能需要一两分钟，请稍候。",
        "Verifying. This may take a minute or two.",
    ),
    (
        "驗證成功。新程序已載入工具，排序結果 A → T 正確。請自行重啟已開啟的 Hermes。",
        "验证成功。新进程已载入工具，排序结果 A → T 正确。请自行重启正在运行的 Hermes。",
        "Verified in a new process. The tool loaded and returned A → T. Restart any running Hermes session.",
    ),
    (
        "已解除。請重新開啟 Hermes，記憶仍在本機。",
        "已解除。请重新打开 Hermes，记忆仍在本机。",
        "Disconnected. Restart Hermes. Your records are still here.",
    ),
    ("未完成", "未完成", "Not completed"),
    ("已驗證原文", "已核对原文", "Verified source"),
    (
        "新表已作廢，原話沒說恢復舊表。出貨前要再問。",
        "新表已作废，原话没说恢复旧表。发货前要再问。",
        "The revision was cancelled. Nothing reinstated the original. Ask before shipping.",
    ),
    ("示例解讀", "示例解读", "Example interpretation"),
    (
        "本機有接入紀錄，可檢查或解除。移除程式前請先解除。",
        "本机有接入记录，可检查或解除。卸载前请先解除。",
        "A link is on file. Verify or disconnect it here. Disconnect before uninstalling.",
    ),
    (
        "未找到此程式建立的接入。",
        "未找到此程序建立的连接。",
        "This installation has no link to that profile.",
    ),
    (
        "沒接入也能用「新增記憶」和「檢索」。",
        "未连接也可使用「新增记忆」和「检索」。",
        "The main desktop is in Traditional Chinese. Use 新增記憶 to save or 檢索 to search.",
    ),
]
QUOTES = (
    ("A-484 舊表是 1200 件。", "A-484 新表改成 1234 件。", "A-484 新表作廢，先不要出貨。"),
    ("A-484 旧表是 1200 件。", "A-484 新表改成 1234 件。", "A-484 新表作废，先不要发货。"),
    (
        "A-484 original order: 1,200 pieces.",
        "A-484 revision: 1,234 pieces.",
        "A-484 revision cancelled. Do not ship yet.",
    ),
)


def demo(lang):
    with tempfile.TemporaryDirectory(prefix="sumeru-demo-") as folder:
        with Memory(Path(folder) / "example.sqlite3") as app:
            for text in QUOTES[lang]:
                app.call("record", project="A-484", text=text)
            hits = app.call("search", project="A-484", query="A-484")["hits"]
            if len(hits) != 3 or not all(h["verified"] for h in hits):
                raise RuntimeError("Cannot verify all three sources.")
            return sorted(hits, key=lambda h: h["id"])


class Start:
    def __init__(self, view):
        self.view = view
        self.tab = view.tab("入門 · Hermes")
        self.lang = 0
        self.paths = link.candidates()
        self.py = None
        self.message = StringVar()
        self.render()
        if not (data_home() / "desktop-started").exists():
            view.book.select(self.tab)

    def text(self, n):
        return COPY[n][self.lang]

    def language(self, event):
        self.lang = event.widget.current()
        self.render()

    def render(self):
        for w in self.tab.winfo_children():
            w.destroy()
        t = self.text

        def heading(i):
            row = self.view.line(self.tab)
            ttk.Label(
                row, text=t(i), foreground="#125b51", font=("Microsoft JhengHei UI", 15, "bold")
            ).pack(side="left")
            return row

        def button(row, i, cmd):
            b = ttk.Button(row, text=t(i), command=cmd)
            b.pack(side="left", padx=(0, 6))
            return b

        row = heading(1)
        self.languages = ttk.Combobox(row, values=LANGS, state="readonly", width=13)
        self.languages.current(self.lang)
        self.languages.pack(side="right")
        self.languages.bind("<<ComboboxSelected>>", self.language)
        row = self.view.line(self.tab)
        self.try_button = button(row, 3, self.show_demo)
        ttk.Label(row, text=t(2)).pack(side="left")
        self.box = ScrolledText(
            self.tab,
            height=5,
            relief="flat",
            wrap="word",
            padx=12,
            pady=8,
            bg="#e3efeb",
            fg="#143c37",
            font=("Microsoft JhengHei UI", 10),
        )
        self.box.pack(fill="x", pady=(3, 6))
        self.write(t(4) + "\n\n" + t(27))
        heading(5)
        row = self.view.line(self.tab)
        ttk.Label(row, text=t(6) + "   ").pack(side="left")
        self.select = ttk.Combobox(
            row, values=[p.name for p in self.paths], width=20, state="readonly"
        )
        self.select.pack(side="left", padx=(0, 8))
        self.select.bind("<<ComboboxSelected>>", self.changed)
        button(row, 7, self.choose)
        button(row, 8, self.choose_python)
        ttk.Label(self.tab, text=t(13), wraplength=805, justify="left").pack(anchor="w", pady=3)
        row = self.view.line(self.tab)
        self.buttons = [button(row, i, lambda n=i: self.action(n)) for i in (9, 10, 11)]
        ttk.Label(
            self.tab,
            textvariable=self.message,
            foreground="#0d584a",
            wraplength=805,
            justify="left",
        ).pack(anchor="w", pady=4)
        if self.paths:
            self.select.current(0)
        self.changed()

    def write(self, text):
        self.box.delete("1.0", "end")
        self.box.insert("end", text)

    def show_demo(self):
        try:
            out = [f"{self.text(22)}  #{h['id']}    {h['excerpt']}" for h in demo(self.lang)]
            self.write("\n".join(out) + "\n\n" + self.text(24) + "  ·  " + self.text(23))
        except Exception as exc:
            self.write(self.text(21) + "  " + str(exc))

    def choose(self):
        path = filedialog.askdirectory(mustexist=True)
        if path:
            item = Path(path).resolve()
            if item not in self.paths:
                self.paths.append(item)
            self.select.configure(values=[p.name for p in self.paths])
            self.select.current(self.paths.index(item))
            self.changed()

    def choose_python(self):
        path = filedialog.askopenfilename(
            filetypes=[("Python", "python.exe" if os.name == "nt" else "*")]
        )
        if path:
            self.py = Path(path)
            self.message.set(str(path))

    def changed(self, event=None):
        if self.paths:
            home = self.paths[self.select.current()]
            self.py = link.interpreter(home)
            self.message.set(
                self.text(25 if link.statefile(home).exists() else 14 if self.py else 15)
            )
        else:
            self.message.set(self.text(12))

    def action(self, n):
        if self.view.busy:
            return
        if not self.paths:
            self.choose()
            if not self.paths:
                return
        home = self.paths[self.select.current()]
        if n in (9, 10) and not self.py:
            self.choose_python()
            if not self.py:
                return
        py = self.py
        if n == 11 and not link.statefile(home).exists():
            self.message.set(self.text(26))
            return
        msg = f"{self.text(16)}\n\n{home}\n{py or ''}"
        replace = (home / "plugins" / link.NAME).exists() and not link.statefile(home).exists()
        if n == 9:
            warning = (
                "排序驗證只確認工具可用。這次壓縮後寫檔測試，接入組錯得更多。請先用測試設定檔，交付前核對實際檔案。",
                "排序验证只确认工具可用。本次压缩后写文件测试，接入组错误更多。请先用测试配置，交付前核对实际文件。",
                "A sorting check confirms tool access. File accuracy fell after compaction in our trial. Try a test profile first and inspect actual outputs.",
            )
            msg += "\n\n" + warning[self.lang]
        if replace and n == 9:
            msg += "\n\n" + self.text(17)
        if not messagebox.askyesno(self.text(n), msg, parent=self.view.root):
            return
        self.message.set(self.text(18))
        self.view.busy = True
        self.view.status.set(self.text(18))

        def finish(message):
            self.message.set(message)

        def worker():
            try:
                if n == 9:
                    link.connect(home, py, replace=replace)
                elif n == 10:
                    link.verify(home, py)
                else:
                    link.disconnect(home)
                text = self.text(20 if n == 11 else 19)
            except Exception as e:
                text = self.text(21) + "  " + str(e)
            self.view.events.put((finish, text, None))

        threading.Thread(target=worker, daemon=False).start()
