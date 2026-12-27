"""Known good examples and deliberately damaged copies, never a user's database."""

from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

from sumeru.api import Memory
from sumeru.vault.integrity import sha

FAULTS = {
    "原件": "update raw set z=X'01'",
    "作者": "update source set actor='乙' where id=1",
    "位移": "update piece set b0=b0+1 where id=1",
    "缺片": "delete from piece where id=1",
    "摘要": "update piece set brief='改' where id=1",
    "欄位": "update fact set value='阿蘭' where id=1",
    "缺欄": "delete from fact where id=1",
    "漏標": "delete from labels where sid=1",
    "可見性": "update visibility set active=0 where sid=1",
    "關聯": "insert into link values(1,2,'轉述')",
    "流水帳": "delete from manifest4 where sid=2",
    "鏈尾": "update config set body='壞' where name='s4_head'",
    "索引文字": "delete from literal4 where rowid=1",
    "詞表": "update terms4 set terms='' where id=1",
    "詞索引": "insert into lex(lex) values('delete-all')",
    "索引結構": "drop table literal4",
}


def calibrate():
    failures = []
    trials = 0

    def check(name, condition):
        nonlocal trials
        trials += 1
        if not condition:
            failures.append(name)

    with TemporaryDirectory() as folder:

        def sample(path):
            app = Memory(Path(folder) / path, root=folder)
            for text in ("負責人是小竹。", "後來換成小禾。"):
                app.call("record", project="北", text=text, index=False, actor="甲", session="甲一")
            app.call("record", project="南", text="負責人是小竹。", index=False)
            return app

        with sample("positive.db") as app:
            expected = app.call("checkpoint")
            check("完整庫", app.call("audit", expected=expected)["ok"])
            p = app.call("bundle", project="北", field="負責人")
            check(
                "前後文",
                [(x["sid"], x["quote"]) for x in p["evidence"]]
                == [(1, "負責人是小竹。"), (2, "後來換成小禾。")],
            )
            check("核對正本", app.call("verify_packet", packet=p)["ok"])
            for name in ("文字", "出處", "範圍", "漏句", "次序", "時點", "多句", "位置", "摘要"):
                x = deepcopy(p)
                rows = x["evidence"]
                if name == "文字":
                    rows[0]["quote"] = "負責人是阿東。"
                if name == "出處":
                    rows[0]["sid"] = 3
                if name == "範圍":
                    x["request"]["project"] = "南"
                if name == "漏句":
                    rows.pop()
                if name == "次序":
                    rows.reverse()
                if name == "時點":
                    rows[0]["recorded"] = "2000-01-01"
                if name == "多句":
                    rows.append(deepcopy(rows[0]))
                if name == "位置":
                    rows[0]["raw_bytes"][0] += 1
                if name == "摘要":
                    x["context"] = "其他"
                x["digest"] = sha({k: v for k, v in x.items() if k != "digest"})
                check(name, not app.call("verify_packet", packet=x)["ok"])
            cut = app.call("bundle", project="北", field="負責人", limit=1)
            check(
                "截斷",
                not cut["complete"]
                and not cut["context"]
                and not app.call("verify_packet", packet=cut)["ok"],
            )
            app.call("rebuild")
            check("重建正本", app.call("audit", expected=expected)["ok"])
        for i, (name, sql) in enumerate(FAULTS.items()):
            with sample(str(i) + ".db") as app:
                expected = app.call("checkpoint")
                check("對照" + name, app.call("audit", expected=expected)["ok"])
                cur = app.store.db.execute(sql)
                check(
                    "破壞" + name,
                    cur.rowcount != 0 and not app.call("audit", expected=expected)["ok"],
                )
                if name in ("索引文字", "詞表", "詞索引", "索引結構"):
                    app.call("rebuild")
                    check(
                        "修復" + name,
                        app.call("audit", expected=expected)["ok"]
                        and len(app.call("search", query="小竹")["hits"]) == 2,
                    )
    return dict(count=trials, errors=failures)
