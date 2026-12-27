from pathlib import Path

from .catalog import archive_path, prepare, query
from .tree import Tree


def pane(view):
    from tkinter import ttk

    tab = view.tab("研究原文")
    view.label(
        tab,
        "獨立研究庫　｜　只索引指定研究資料夾內的文字和 Markdown 檔。標題只幫你找文件，請以原文為準。",
    )
    row = view.line(tab)
    field = view.entry(row, "想找什麼", "r38", 32, True)
    grid = ttk.Treeview(tab, columns=("kind", "name", "version"), show="headings", height=6)
    for k, title, width in zip(
        grid["columns"],
        ("怎麼找到", "原始檔案", "原文字元位置（起點含，終點不含）"),
        (130, 400, 245),
    ):
        grid.heading(k, text=title)
        grid.column(k, width=width, stretch=k == "name")
    grid.pack(fill="x", pady=5)
    tools = view.line(tab)
    details = view.box(tab, 9)
    results = []

    def pick():
        return results[int(grid.selection()[0])] if grid.selection() else None

    def show(wide=False):
        x = pick()
        if not x:
            return
        try:
            with Tree(archive_path()) as t:
                y = t.expand(x["ref"], before=1100, after=1100) if wide else t.read(x["ref"])
            view.write(
                details,
                f"原件　{y['source']}\n第 {y['start'] + 1} 至 {y['end']} 個字　／　UTF-8 位元組 [{y['byte_start']}, {y['byte_end']})\n\n"
                + y["quote"]
                + "\n\nSHA-256　"
                + y["sha256"],
            )
        except Exception:
            view.write(details, "來源已變更、遺失或無法核對。請先確認檔案，再更新研究索引。")

    def find(*_):
        results.clear()
        grid.delete(*grid.get_children())
        try:
            packet = query(view.v("r38"))
            results.extend(packet["hits"])
            for i, r in enumerate(results):
                p = Path(r["source"])
                grid.insert(
                    "",
                    "end",
                    iid=str(i),
                    values=(
                        {
                            "literal": "原文相符",
                            "title_only": "中文目錄",
                            "related": "可能相關",
                            "words": "詞語相符",
                        }.get(r["match"], "線索"),
                        p.parent.name + " / " + p.name,
                        f"[{r['start']}, {r['end']})",
                    ),
                )
            view.status.set(
                f"研究庫共列出 {len(results)} 筆。"
                + ("部分原件無法核對。" if packet["warnings"] else "")
            )
            if results:
                grid.selection_set("0")
                show()
            else:
                view.write(details, "沒有找到可核對的原件。可以換一個較短的詞。")
        except Exception as exc:
            view.write(details, "本次沒有查完。" + str(exc))

    def refresh():
        try:
            res = prepare()
            if not res["audit"]["ok"]:
                raise ValueError("原件核對失敗")
            find()
            view.status.set(f"研究庫已核對 {res['stats']['documents']} 份文件。")
        except Exception as exc:
            view.status.set("更新研究庫失敗。" + str(exc))

    view.button(row, "查原文", find)
    field.bind("<Return>", find)
    view.button(row, "更新研究索引", refresh)
    view.button(tools, "多看前後文", lambda: show(True))
    view.button(tools, "回到摘錄", show)
    grid.bind("<<TreeviewSelect>>", lambda _: show())
    view.write(
        details,
        "先更新研究索引，再輸入文件內的詞句。\n\n檢索只提供線索，沒有找到不代表從未發生。位置從 0 算起。",
    )
    view.search38 = find
    view.rows38 = results
    view.text38 = details
