"""A local, optional independent preflight. Numeric row positions only; never echo archived outputs."""

import csv
import io
import re


def plan(v):
    data = v["data"]
    if len(data) > 32000:
        return
    rows = list(csv.reader(io.StringIO(data, newline=""), strict=True))
    if not 2 <= len(rows) <= 65 or any(len(row) != 3 for row in rows):
        return
    if len(rows) != len(data.splitlines()) or any(
        "\n" in x or "\r" in x for row in rows for x in row
    ):
        return
    h, *body = rows
    c = v["context"]
    fields = {
        z["檢查項目"].replace("納入範圍", "範圍"): z["驗收標準"].removeprefix("匯入規約，")
        for z in c["驗收標準"]
    }
    if h == ["題號", "毫秒", "工具次數"] and set(fields) == {"欄名", "範圍", "排序"}:
        if not all(re.fullmatch("[0-9]{1,24}", x) for row in body for x in row):
            return
        scope = {
            "範圍為所有列。": None,
            "範圍為只留呼叫數大於零的列。": True,
            "範圍為只留呼叫數為零的列。": False,
        }[fields["範圍"]]
        idx, desc = {
            "排序為輸入順序。": (None, False),
            "排序為題號由小到大。": (0, False),
            "排序為耗時由短到長。": (1, False),
            "排序為耗時由長到短。": (1, True),
        }[fields["排序"]]
        order = [i for i, row in enumerate(body, 2) if scope is None or bool(int(row[2])) == scope]
        if idx is not None:
            order.sort(key=lambda i: int(body[i - 2][idx]), reverse=desc)
    elif h == ["file", "old", "new"] and set(fields) == {"狀態", "範圍"}:
        if not all(
            a.strip() and re.fullmatch(r"[a-f0-9]{12}|-", b) and re.fullmatch(r"[a-f0-9]{12}", c)
            for a, b, c in body
        ):
            return
        scope = {
            "只交付新增和修改，略過相同。": (0, 1),
            "只交付修改，略過新增和相同。": (1,),
            "只交付相同，略過新增和修改。": (2,),
            "只交付新增，略過相同和修改。": (0,),
        }[fields["範圍"]]
        order = [
            i
            for i, (a, b, c) in enumerate(body, 2)
            if (0 if b == "-" else 1 if b != c else 2) in scope
        ]
    else:
        return
    result = {
        "本批應交資料筆數": len(order),
        "依規約取用左側行號（首列是標題，行號不寫入成品）": order,
    }
    if h[0] == "file":
        tags = re.fullmatch("狀態依序以 (.+) 代表新增、修改、相同。", fields["狀態"])[1].split("、")
        if (
            any(not re.fullmatch(r"[\w.-]{1,28}", x) for x in tags)
            or len(tags) != 3
            or len(set(tags)) != 3
        ):
            return
        result["status 依序照填"] = [
            tags[0 if body[i - 2][1] == "-" else 2 if body[i - 2][1] == body[i - 2][2] else 1]
            for i in order
        ]
    else:
        result["題號依序"] = [int(body[i - 2][0]) for i in order]
    return result
