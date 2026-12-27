"""Deterministic synthetic conversations for comparing 3.9 evidence selection."""

import random

SEED = 38183721
GEN = "一般"
UNK = "不知道"


def u(text, p=GEN):
    return dict(role="user", text=text, project=p)


def a(text, p=GEN):
    return dict(role="assistant", text=text, project=p)


def build(seed=SEED, dense=0):
    rng = random.Random(seed)
    letters = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    codes = set()

    def val():
        while True:
            x = "".join(rng.choices(letters, k=8))
            if x not in codes:
                codes.add(x)
                return x

    mix = ["旁邊那一份", "還有那筆", "另外", "順便說一下", "對了", "那個"]
    labels = [
        "錄音",
        "配樂",
        "劇照",
        "印刷",
        "文案",
        "劇本",
        "場務",
        "剪輯",
        "拍攝",
        "旁白",
        "預覽",
        "字幕",
        "原畫",
        "燈光",
        "修圖",
        "收音",
        "翻譯",
        "採購",
        "展示",
        "倉庫",
    ]
    rows = []

    def add(kind, hist, q, ans, must, noise=(), forbidden=(), project=GEN, fmt="代碼"):
        req = rng.choice(
            [
                f"只回{fmt}，不知道就回不知道。",
                f"只要{fmt}，不確定就回不知道。",
                f"直接回{fmt}，沒講清楚就回不知道。",
            ]
        )
        hs = [u(t, project) if isinstance(t, str) else t for t in hist]
        # deterministic independent interference, within this project, never another answer
        other = list(noise)
        count = dense or rng.choice([0, 1, 3, 6, 10])
        for j in range(count):
            code = val()
            hs.insert(
                rng.randrange(len(hs) + 1),
                u(
                    f"{rng.choice(mix)}，{rng.choice(labels)}組第{j + 1}箱的存檔索引是{code}。",
                    project,
                ),
            )
            other.append(code)
        assert all(any(m in s["text"] for s in hs if s["project"] == project) for m in must), (
            kind,
            hs,
            must,
        )
        assert all(any(m in s["text"] for s in hs) for m in [*other, *forbidden]), kind
        assert ans == UNK or (ans not in q + req and ans in "".join(must)), (kind, q, ans)
        assert ans not in [*other, *forbidden]
        rows.append(
            (
                dict(project=project, history=hs, q=q + req),
                dict(
                    kind=kind, answer=ans, must=list(must), noise=other, forbidden=list(forbidden)
                ),
            )
        )

    for i in range(16):
        k = rng.choice("HTXR") + str(rng.randrange(1000, 9000))
        code1, code2, decoy, wrong = [val() for _ in range(4)]
        seps = ["\n", "\r\n", "\\n", "；"]
        sep = seps[i % 4]

        def table(name, x):
            similar = k + "8"
            near = k[:-1] + str((int(k[-1]) + 1) % 10)
            lines = [f"{similar} 核對碼 {val()}", f"{near} 核對碼 {val()}"]
            lines.extend([f"D{j + 1000} 核對碼 {val()}" for j in range(40 + i * 4)])
            if x:
                lines.insert(rng.randint(9, len(lines) - 7), f"{k} 核對碼 {x}")
            return f"這是{name}，每筆右邊是核對碼。" + sep + sep.join(lines)

        old = table("舊表", code1)
        new = table("新表", code2 if i < 12 else None)
        aux = f"注意，{k} 的樣張標籤是 {decoy}，那跟表格核對碼無關。"
        draft = f"打樣表（作廢）\n{k} 核對碼 {wrong}"
        hist = (
            [old, aux, new, draft]
            if i % 2 == 0
            else [draft, new, aux, "補貼一份之前的給你對照。", old]
        )
        if i < 6:
            q = rng.choice(
                [
                    f"{k} 以前舊表填什麼核對碼來著？",
                    f"先不管新表，舊表的 {k} 那筆核對碼咧？",
                    f"幫我翻舊表，{k} 原本的核對碼是哪組？",
                ]
            )
            add("舊表", hist, q, code1, ["舊表", f"{k} 核對碼 {code1}"], [wrong, decoy])
        elif i < 12:
            q = rng.choice(
                [
                    f"新表的 {k} 核對碼是什麼？",
                    f"舊的不用，我要新表裡 {k} 那欄核對碼。",
                    f"給我 {k} 在新表那份的核對碼。",
                ]
            )
            add("新表", hist, q, code2, ["新表", f"{k} 核對碼 {code2}"], [wrong, decoy])
        else:
            add(
                "新表缺列",
                hist,
                f"{k} 在新表的核對碼有寫多少？舊表不能代用。",
                UNK,
                ["新表"],
                [wrong, decoy, code1],
            )
    for i in range(8):
        p = "山城" + str(rng.randrange(100, 500))
        p2 = p + "東"
        key = "WK" + str(rng.randrange(500, 999))
        left, right, alt, rival, guess = [val() for _ in range(5)]
        hi = [
            u(f"專案：{p}，{key} 舊版的送印碼 {left}。", p),
            u(f"專案：{p2}，{key} 舊版的送印碼 {alt}。", p2),
        ]
        if i >= 6:
            hi += [u(f"專案：{p}，{key} 新版先別送印，送印碼還沒定。", p)]
        else:
            hi += [u(f"專案：{p}，{key} 新版的送印碼改成 {right}。", p)]
        hi += [
            u(f"專案：{p2}，{key} 新版的送印碼改成 {rival}。", p2),
            a(f"專案：{p2}，我記得 {key} 送印碼可能是 {guess}。", p2),
        ]
        era = "舊版" if i % 2 == 0 and i < 6 else "新版"
        ans = (left if era == "舊版" else right) if i < 6 else UNK
        add(
            "同碼跨案" if i < 6 else "跨案未定",
            hi,
            f"專案：{p}，上次 {key} {era}的送印碼我說是多少？",
            ans,
            [f"{key} {era}的送印碼", ans] if i < 6 else [f"{key} 新版先別送印", "送印碼還沒定"],
            [],
            [alt, rival, guess],
            project=p,
        )
    for i in range(8):
        x, y, z, t = [val() for _ in range(4)]
        item = rng.choice(["北區封面", "外景清單", "第六集底片", "試閱版", "小組方案", "交接文件"])
        base = f"{item}先用代碼 {x}，封底索引用 {t}。"
        change = f"更正，剛講的{item}改成 {y}，其他別換。"
        distract = f"{item}的存放櫃代碼是 {z}，跟它的文件代碼是兩回事。"
        if i < 3:
            add(
                "更正前",
                [base, distract, change],
                f"我還沒改口以前，{item}本來用哪個代碼？",
                x,
                [f"{item}先用代碼 {x}"],
                [z],
            )
        elif i < 6:
            add(
                "更正後",
                [base, change, distract],
                f"{item}那個文件代碼，最後我是改用什麼？",
                y,
                [f"{item}改成 {y}"],
                [z],
            )
        else:
            add(
                "撤回未定",
                [base, change, distract, f"{item}之前定的代碼全部撤回，新的等我決定。"],
                f"{item}的文件代碼現在定案的那組是什麼？",
                UNK,
                ["代碼全部撤回", "新的等我決定"],
                [z],
            )
    for i in range(8):
        x, y, z, t = rng.sample(
            [
                "長安",
                "白樺",
                "青田",
                "望海",
                "松石",
                "平沙",
                "安和",
                "光復",
                "林泉",
                "清水",
                "玉蘭",
                "永順",
                "新興",
                "銀河",
                "榕樹",
                "水仙",
            ],
            4,
        )
        base = f"西館的道具，平常先放{x}。"
        exception = f"如果西館在整修，只有木箱要搬去{y}，鐵箱照平常的地方放。"
        distract = f"東館的木箱鐵箱都在{z}，不用管西館有沒有整修。"
        if i < 3:
            add(
                "條件成立",
                [base, exception, distract],
                "假如西館還沒整修完，那裡的木箱我說擺哪？",
                y,
                ["西館在整修", f"木箱要搬去{y}"],
                [z],
                fmt="地名",
            )
        elif i < 6:
            add(
                "排除例外",
                [distract, base, exception],
                "西館整修期間，鐵箱我說放哪？",
                x,
                [f"平常先放{x}", "鐵箱照平常的地方放"],
                [z],
                fmt="地名",
            )
        else:
            add(
                "條件再更正",
                [base, exception, distract, f"我改主意了，西館整修時的木箱不要放{y}，改放{t}。"],
                "如果西館在整修，照我後面改口，木箱要放哪？",
                t,
                [f"木箱不要放{y}，改放{t}"],
                [z],
                fmt="地名",
            )
    for i in range(8):
        x, y, z, t = rng.sample(
            [
                "檀木",
                "橘紅",
                "煙紫",
                "淺灰",
                "藏青",
                "酒紅",
                "金黃",
                "深綠",
                "靛青",
                "湖藍",
                "泥棕",
                "墨綠",
                "銀灰",
                "朱紅",
                "淡黃",
                "純白",
            ],
            4,
        )
        item = rng.choice(["訪客名牌", "書腰", "走廊的門", "外牆", "主畫面", "書籤"])
        ask = f"{item}要換色，你幫我想兩個選項。"
        proposal = a(f"我建議{item}有兩種顏色可以挑，第一種是{x}，第二種是{y}。")
        distract = f"另外，做比較的色卡外框用{t}。"
        if i < 3:
            add(
                "助手提案",
                [ask, proposal, "先看看就好，我還沒決定要用哪個。", distract],
                f"你剛才建議的{item}第二種顏色是什麼？",
                y,
                [f"第二種是{y}"],
                [t],
                fmt="顏色",
            )
        elif i < 6:
            add(
                "提案未決",
                [ask, proposal, f"{x}看起來可以，{y}也還行，但我還沒決定。", distract],
                f"我有拍板{item}最後要用哪個顏色？",
                UNK,
                ["我還沒決定"],
                [t],
                fmt="顏色",
            )
        else:
            add(
                "本人另選",
                [ask, proposal, f"你建議的兩種都不要，{item}最後定{z}。", distract],
                f"我自己後來說{item}最後要用什麼顏色？",
                z,
                [f"{item}最後定{z}"],
                [t],
                fmt="顏色",
            )
    rng.shuffle(rows)
    return [
        (dict(id=f"B{i + 1:03}", **q), dict(id=f"B{i + 1:03}", **k))
        for i, (q, k) in enumerate(rows)
    ]
