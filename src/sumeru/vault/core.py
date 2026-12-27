"""Transactions, source lineage, classification revisions and bitemporal evidence."""

from __future__ import annotations

import contextlib
import json
import os
import re
import sqlite3
import uuid
import zlib
from pathlib import Path

from . import catalog, statements
from .chinese import canonical, extract, mode, norm, tags
from .clock import iso, midnight, now, point
from .integrity import FACT, SOURCE, dump, require, seal, sha
from .offsets import getcodec, parts


def field_is_multi(k):
    return k in ("要求", "限制", "偏好")


class Store:
    def __init__(self, path, *, upgrade=False):
        self.path = Path(path)
        self.path.parent.mkdir(exist_ok=True, parents=True)
        db = self.db = sqlite3.connect(self.path, timeout=60, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            v = self.one("pragma user_version")
            if v == 300 and not upgrade:
                raise ValueError("舊庫請用 migrate 複製至新的 4.0 檔案，原庫不會改寫。")
            require(v in (0, 300, 400), "非須彌芥記憶庫")
            db.execute("pragma busy_timeout=60000")
            db.execute("pragma synchronous=FULL")
            db.execute("pragma foreign_keys=ON")
            if v == 0:
                # Recheck under the writer lock. Publishing schema 300 between two commits
                # can make a second opener mistake a fresh database for a legacy vault.
                with self.atomic():
                    if self.one("pragma user_version") == 0:
                        require(not self.one("select 1 from sqlite_master"), "非須彌芥記憶庫")
                        statement = ""
                        for line in (
                            Path(__file__)
                            .with_name("schema.sql")
                            .read_text(encoding="utf8")
                            .splitlines(True)
                        ):
                            statement += line
                            if sqlite3.complete_statement(statement):
                                db.execute(statement)
                                statement = ""
                        require(not statement.strip(), "初始化結構不完整")
                        catalog.initialize(self)
                    require(self.one("pragma user_version") == 400, "資料庫版本不符")
            if upgrade and v == 300:
                catalog.rebuild(self, migrating=True)
            # Journal changes can briefly contend while the first several callers open.
            import time

            for attempt in range(25):
                try:
                    db.execute("pragma journal_mode=wal").fetchone()
                    break
                except sqlite3.OperationalError as exc:
                    if (
                        getattr(exc, "sqlite_errorcode", None) != sqlite3.SQLITE_BUSY
                        or attempt == 24
                    ):
                        raise
                    time.sleep(0.01 * (attempt + 1))
        except BaseException:
            db.close()
            raise

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.db.close()

    @contextlib.contextmanager
    def atomic(self, write=True):
        if self.db.in_transaction:
            yield
            return
        self.db.execute("begin immediate" if write else "begin")
        try:
            yield
            self.db.commit()
        except BaseException:
            self.db.rollback()
            raise

    def row(self, q, *args):
        return self.db.execute(q, args).fetchone()

    def one(self, q, *args):
        r = self.row(q, *args)
        return r[0] if r else None

    def tick(self):
        last = self.one("select body from config where name='tx'")
        t = max(now(), int(last or 0) + 1)
        self.db.execute("insert or replace into config values('tx',?)", (str(t),))
        return t

    def source(self, sid):
        r = self.row("select * from source where id=?", sid)
        require(r is not None, "找不到來源")
        require(r["seal"] == seal(r, SOURCE), "來源資訊校驗失敗")
        return r

    def decode(self, r):
        rec = self.row("select n,z from raw where sha=?", r["sha"])
        require(rec, "找不到原件")
        b = zlib.decompress(rec["z"])
        require(len(b) == rec["n"] and sha(b) == r["sha"], "原件驗證失敗")
        txt = b.decode(r["codec"]) if r["codec"] else zlib.decompress(r["decoded"]).decode("utf8")
        require(sha(txt.encode()) == r["text_sha"], "文字版本驗證失敗")
        return b, txt

    def labelset(self, sid, rev=None):
        v = self.one(
            "select max(rev) from assignment where sid=? and rev<=?",
            sid,
            rev if rev is not None else 2**63 - 1,
        )
        return [
            x[0]
            for x in self.db.execute(
                "select tag from labels where sid=? and rev=? order by tag", (sid, v)
            )
        ]

    def revision(self, t, action, details):
        return self.db.execute(
            "insert into revision(tx,action,detail) values(?,?,?)", (t, action, dump(details))
        ).lastrowid

    def assign(self, sid, rev, ls, method):
        self.db.execute("insert into assignment values(?,?)", (sid, rev))
        self.db.executemany(
            "insert into labels values(?,?,?,?)", [(sid, rev, x, method) for x in sorted(set(ls))]
        )

    def fact(self, fid):
        r = self.row("select * from fact where id=?", fid)
        require(r and r["seal"] == seal(r, FACT), "找不到事件或校驗失敗")
        return r

    def add(
        self,
        text=None,
        *,
        raw=None,
        uid=None,
        project="一般",
        subject="預設",
        actor="",
        kind="user",
        uri="",
        session="",
        family=None,
        parent=None,
        valid=None,
        until=None,
        claims=None,
        ref=None,
        op=None,
        links=(),
        extra_tags=(),
        meta=None,
        spans=None,
        active=True,
        observed=None,
        legacy=False,
    ):
        if raw is None:
            raw = text.encode("utf8")
        if text is None:
            text = raw.decode("utf-8-sig")
        require(isinstance(text, str) and isinstance(raw, bytes), "需要來源文字或檔案")
        require(
            all(isinstance(v, str) and v.strip() for v in (project, subject, kind)),
            "缺少專案、對象或來源",
        )
        require(
            isinstance(extra_tags, (list, tuple))
            and all(isinstance(x, str) and x for x in extra_tags),
            "標籤需為清單",
        )
        uid = uid or uuid.uuid4().hex
        h = sha(raw)
        ht = sha(text.encode())
        sig = sha(
            [
                h,
                ht,
                project,
                subject,
                actor,
                kind,
                uri,
                session,
                family,
                parent,
                valid,
                until,
                claims,
                ref,
                op,
                links,
                extra_tags,
                meta,
                observed,
            ]
        )
        with self.atomic():
            old = self.row("select id,request_sha from source where uid=?", uid)
            if old:
                require(old[1] == sig, "相同 uid 已有不同內容，請為新事件指定新識別")
                self.decode(self.source(old[0]))
                return dict(id=old[0], uid=uid, duplicate=True)
            t = self.tick()
            if parent is not None:
                p = self.source(parent)
                require(p["project"] == project, "衍生來源須屬同一專案")
                family = p["family"]
            codec = getcodec(raw, text)
            fresh = self.db.execute(
                "insert or ignore into raw values(?,?,?)", (h, len(raw), zlib.compress(raw))
            ).rowcount
            if not fresh:
                existing = self.row("select n,z from raw where sha=?", h)
                require(
                    existing[0] == len(raw) and zlib.decompress(existing[1]) == raw,
                    "既有原件校驗失敗",
                )
            family = family or (
                "uri:" + uri if uri else "actor:" + actor if actor else "content:" + h
            )
            args = [
                uid,
                sig,
                h,
                ht,
                codec,
                project,
                subject,
                actor,
                kind,
                uri,
                session,
                family,
                parent,
                t,
                observed,
                dump(meta or {}),
            ]
            sid = self.db.execute(
                "insert into source("
                + ",".join(SOURCE)
                + ",seal,decoded) values("
                + ",".join(["?"] * (len(args) + 2))
                + ")",
                args + [sha(args), None if codec else zlib.compress(text.encode())],
            ).lastrowid
            self.db.execute("insert into visibility values(?,?,?)", (sid, t, int(active)))
            if parent is not None:
                self.db.execute("insert into link values(?,?,'衍生')", (sid, parent))
            if kind == "document" and uri and not legacy:
                prior = self.db.execute(
                    """select s.id from source s where s.kind='document' and s.uri=? and s.project=? and s.subject=? and s.id<>?
                       and (select active from visibility where sid=s.id order by tx desc limit 1)=1""",
                    (uri, project, subject, sid),
                ).fetchall()
                for before in prior:
                    self.db.execute("insert into link values(?,?,'前版')", (sid, before[0]))
                    self.db.execute("insert into visibility values(?,?,0)", (before[0], t))
            for rel, target in links:
                require(self.source(target)["project"] == project, "關聯跨專案需另行確認身分")
                self.db.execute("insert into link values(?,?,?)", (sid, target, rel))
            pieces = list(parts(text) if spans is None else spans)
            if not pieces:
                pieces = [(0, len(text), text, None)]
            if spans is not None and not legacy:
                end_of_piece = 0
                for a, b, *_ in sorted(pieces, key=lambda x: x[0]):
                    require(not text[end_of_piece:a].strip(), "片段未涵蓋部分原文")
                    end_of_piece = max(end_of_piece, b)
                require(not text[end_of_piece:].strip(), "片段未涵蓋原文末尾")
            from .positions import align_json, json_match, mapper

            offsets, _ = mapper(raw, text, [(a, b) for a, b, *_ in pieces], codec)
            transformed = {}
            if not offsets and json_match(raw, text):
                spans2 = [(a, b) for a, b, *_ in pieces]
                transformed = dict(zip(spans2, align_json(raw, text, spans2)))
            ls = tags(text, project, kind, actor, subject) | set(extra_tags)
            if not legacy:
                ls.add("語氣/" + mode(text))
            for lo, hi, body, cid in pieces:
                require(0 <= lo <= hi <= len(text) and text[lo:hi] == body, "原文定位不一致")
                b0, b1 = transformed.get((lo, hi), (offsets.get(lo), offsets.get(hi)))
                pid = self.db.execute(
                    "insert into piece(sid,lo,hi,b0,b1,digest,brief,legacy) values(?,?,?,?,?,?,?,?)",
                    (
                        sid,
                        lo,
                        hi,
                        b0,
                        b1,
                        sha(body.encode()),
                        body[:128],
                        cid,
                    ),
                ).lastrowid
                catalog.write_piece(self.db, pid, body)
            automatic = claims is None or (meta or {}).get("origin") == "hermes-passive-3.6"
            origin = "explicit"
            if claims is None:
                claims = (
                    extract(text)
                    if kind
                    in (
                        "user",
                        "tool",
                        "assistant",
                        "summary",
                        "official",
                        "third_party",
                        "document",
                    )
                    and not (meta or {}).get("binary")
                    else []
                )
            if automatic and op is None and ref is None:
                if kind == "user":
                    claims, origin = statements.project(
                        self, text, claims, project, subject, actor, session, sid, t
                    )
                elif kind != "tool":
                    claims = []
                    origin = "original"
            if op is not None and not claims and ref is None:
                raise ValueError("未辨識欄位，請提供主張或前件")
            if ref is not None and len(claims) > 1:
                raise ValueError("多個欄位請分別指定前件")
            if not claims and ref is not None:
                claims = [dict(field=self.fact(ref)["field"], op=op or mode(text))]
            require(isinstance(claims, list), "主張需為清單")
            ids = []
            for c in claims:
                k = canonical(c["field"])
                v = c.get("value")
                action = c.get("op", "新增") if op is None else op
                require(
                    k
                    and action
                    in (
                        "新增",
                        "更正",
                        "補充",
                        "暫時",
                        "恢復",
                        "撤回",
                        "假設",
                        "建議",
                        "歷史",
                        "待確認",
                        "觀察",
                        "推論",
                        "要求",
                        "決定",
                        "偏好",
                        "衝突",
                    ),
                    "不明變化類型",
                )
                start = point(c.get("valid", valid), t)
                end = point(c.get("until", until))
                lo = c.get("lo", 0)
                hi = c.get("hi", len(text))
                target = c.get("ref", ref)
                require(0 <= lo < hi <= len(text), "引文超出範圍")
                quote = text[lo:hi]
                if action in ("撤回", "恢復"):
                    v = None
                else:
                    require(isinstance(v, str) and v.strip() and v in quote, "主張值需出現在原文")
                if action == "暫時" and end is None and re.search("今天|今日|今晚|當天", quote):
                    end = midnight(start)
                if end is not None:
                    require(end > start, "結束時間必須在生效後")
                if target is None and (
                    action in ("恢復", "撤回")
                    or action == "更正"
                    and re.search("更正|取代|正式改|改為|改用|改成|改回", quote)
                ):
                    candidates = [
                        z
                        for z in self.timeline(k, project, subject, start, t)["history"]
                        if z["state"] in ("有效", "衝突", "期限待確認")
                        and z["kind"] == kind
                        and z["actor"] == actor
                        and z["source"] != sid
                        and (action != "恢復" or z["op"] == "暫時")
                    ]
                    if len(candidates) == 1 and (
                        action != "更正"
                        or candidates[0]["valid"] == iso(start)
                        or field_is_multi(k)
                    ):
                        target = candidates[0]["id"]
                if target is not None:
                    old = self.fact(target)
                    base = self.source(old["sid"])
                    require(
                        (base["project"], base["subject"], old["field"]) == (project, subject, k),
                        "前件對象不符",
                    )
                    require(action in ("更正", "撤回", "恢復"), "前件需要更正、撤回或恢復")
                    require(
                        base["kind"] == kind and base["actor"] == actor,
                        "來源身分不同，請另記為獨立主張",
                    )
                    if action == "恢復":
                        require(old["op"] == "暫時", "恢復須指向暫用事件")
                elif action in ("撤回", "恢復"):
                    action = "待確認"
                args = [sid, k, v, action, start, end, target, lo, hi]
                ids.append(
                    self.db.execute(
                        "insert into fact(" + ",".join(FACT) + ",seal) values(?,?,?,?,?,?,?,?,?,?)",
                        args + [sha(args)],
                    ).lastrowid
                )
                ls.update(["欄位/" + k, "變化/" + action])
            rev = self.revision(t, "收錄", {"id": sid})
            for row in self.db.execute(
                "select action,detail from revision where action in ('詞彙','映射') order by id"
            ):
                rule = json.loads(row[1])
                if rule["project"] != project:
                    continue
                if row[0] == "詞彙" and norm(rule["term"]) in norm(text):
                    ls.add(rule["tag"])
                if row[0] == "映射":
                    ls = {v for k in ls for v in rule["mapping"].get(k, [k])}
            self.assign(sid, rev, ls, "auto-4.0")
            catalog.register(self, sid, origin)
            return dict(
                id=sid,
                uid=uid,
                sha256=h,
                recorded=iso(t),
                facts=ids,
                revision=rev,
                origin=origin,
                tags=sorted(ls),
                pieces=len(pieces),
            )

    def timeline(self, field, project="一般", subject="預設", valid=None, known=None):
        with self.atomic(False):
            tm = max(now(), int(self.one("select body from config where name='tx'") or 0))
            v = point(valid, tm, True)
            k = point(known, tm, True)
            field = canonical(field)
            rows = []
            disabled = set()
            for row in self.db.execute(
                """select f.id from fact f join source s on s.id=f.sid where s.project=? and s.subject=?
               and f.field=? and s.seen<=? order by s.seen desc,f.id desc""",
                (project, subject, field, k),
            ):
                f = self.fact(row[0])
                s = self.source(f["sid"])
                r = dict(
                    id=f["id"],
                    source=s["id"],
                    kind=s["kind"],
                    actor=s["actor"],
                    family=s["family"],
                    sha256=s["sha"],
                    value=f["value"],
                    op=f["op"],
                    valid=iso(f["v0"]),
                    until=iso(f["v1"]),
                    known=iso(s["seen"]),
                    ref=f["ref"],
                    range=[f["lo"], f["hi"]],
                    session=s["session"],
                    state="候選",
                )
                origin = self.one("select origin from manifest4 where sid=?", s["id"])
                r["origin"] = origin
                rows.append(r)
                if f["id"] in disabled:
                    r["state"] = "被取代或撤回"
                elif f["v0"] > v:
                    r["state"] = "未生效"
                elif f["v1"] is not None and v >= f["v1"]:
                    r["state"] = "已過期"
                elif not self.one(
                    "select active from visibility where sid=? and tx<=? order by tx desc limit 1",
                    s["id"],
                    k,
                ):
                    r["state"] = "舊文件"
                elif (
                    f["op"] in ("假設", "建議", "推論", "待確認", "歷史")
                    or s["kind"] in ("summary", "assistant")
                    or s["parent"] is not None
                ):
                    r["state"] = "旁證"
                elif origin == "legacy" and not statements.simple(self.decode(s)[1]):
                    r["state"] = "舊版原文待核"
                elif statements.affected(self, s["id"], v, k):
                    r["state"] = "有後續原話待核"
                elif s["codec"] is None and not self.trace(s["id"], fact=f["id"])["L5"]["verified"]:
                    r["state"] = "無法核對內文"
                elif f["op"] == "暫時" and f["v1"] is None:
                    r["state"] = "期限待確認"
                else:
                    if f["ref"] is not None:
                        disabled.add(f["ref"])
                    if f["op"] in ("撤回", "恢復"):
                        r["state"] = "操作"
            streams = {}
            for r in rows:
                if r["state"] != "候選":
                    continue
                a = (
                    r["kind"],
                    r["actor"]
                    or (
                        ""
                        if r["kind"] == "user" and r["family"].startswith("content:")
                        else r["family"]
                    ),
                )
                streams.setdefault(a, []).append(r)
            live = []
            for stream in streams.values():
                latest = max(x["valid"] for x in stream)
                latest_unresolved = max(
                    (
                        x["valid"]
                        for x in rows
                        if x["state"] == "有後續原話待核"
                        and x["actor"] == stream[0]["actor"]
                        and x["kind"] == stream[0]["kind"]
                    ),
                    default="",
                )
                for r in stream:
                    r["state"] = (
                        "有效"
                        if r["valid"] == latest or r["op"] == "衝突" or field_is_multi(field)
                        else "歷史"
                    )
                    if (
                        latest_unresolved
                        and r["valid"] <= latest_unresolved
                        and not field_is_multi(field)
                    ):
                        r["state"] = "歷史"
                    if r["state"] == "有效":
                        live.append(r)
            groups = self.groups([x["source"] for x in live], known=k)
            vals = {}
            for r in live:
                r["root_group"] = groups[r["source"]]
                vals.setdefault(r["value"], set()).add(r["root_group"])
            conflicts = len(vals) > 1 and field not in ("要求", "限制", "偏好")
            for r in live:
                if conflicts:
                    r["state"] = "衝突"
            return dict(
                project=project,
                subject=subject,
                field=field,
                valid_at=iso(v),
                known_at=iso(k),
                status="衝突" if conflicts else "有紀錄" if live else "未知",
                values=[dict(value=value, groups=len(g)) for value, g in vals.items()],
                family_count=len(set(groups.values())),
                truth="未經獨立查證",
                history=rows,
            )

    def groups(self, sids, known=None):
        from .literal import groups

        return groups(self, sids, known if known is not None else 2**63 - 1)

    def taxonomy(
        self,
        action="list",
        *,
        sid=None,
        project="一般",
        add=(),
        remove=(),
        term="",
        tag="",
        mapping=None,
        rev=None,
        base=None,
    ):
        with self.atomic(action != "list"):
            latest = self.one("select max(id) from revision") or 0
            if action == "list":
                if sid is not None:
                    self.source(sid)
                    return dict(
                        version=latest,
                        tags=self.labelset(sid, rev),
                        history=[
                            dict(x)
                            for x in self.db.execute(
                                "select r.id,r.tx,r.action from revision r join assignment a on r.id=a.rev where sid=? order by r.id",
                                (sid,),
                            )
                        ],
                    )
                return dict(
                    version=latest,
                    changes=[
                        dict(r)
                        for r in self.db.execute(
                            "select * from revision where action!='收錄' order by id"
                        )
                    ],
                )
            require(base is None or latest == base, "分類版本已變更，請重新讀取")
            require(action in ("edit", "rule", "map", "restore"), "未知分類操作")
            if action in ("edit", "restore"):
                sr = self.source(sid)
                project = sr["project"]
                ids = [sid]
            else:
                ids = [
                    r[0]
                    for r in self.db.execute("select id from source where project=?", (project,))
                ]
            if action == "rule":
                require(term.strip() and tag.strip(), "需要詞彙與標籤")
            if action == "map":
                require(
                    mapping and all(isinstance(v, list) for v in mapping.values()),
                    "分類映射應為舊標籤到新標籤清單",
                )
            if action == "restore":
                require(
                    rev is not None
                    and rev <= latest
                    and self.one(
                        "select count(*) from assignment where sid=? and rev<=?", sid, rev
                    ),
                    "沒有這個歷史版本",
                )
            require(not isinstance(add, str) and not isinstance(remove, str), "標籤應為清單")
            r = self.revision(
                self.tick(),
                {"edit": "修正", "rule": "詞彙", "map": "映射", "restore": "還原"}[action],
                dict(
                    project=project,
                    term=term,
                    tag=tag,
                    mapping=mapping,
                    sid=sid,
                    add=add,
                    remove=remove,
                    from_rev=rev,
                ),
            )
            n = 0
            for i in ids:
                before = set(self.labelset(i))
                after = before.copy()
                if action == "rule":
                    if norm(term) in norm(self.decode(self.source(i))[1]):
                        after.add(tag)
                elif action == "map":
                    after = {v for k in before for v in mapping.get(k, [k])}
                elif action == "restore":
                    after = set(self.labelset(i, rev))
                else:
                    after = (after - set(remove)) | set(add)
                require(all(isinstance(x, str) and x.strip() for x in after), "空標籤")
                if before != after:
                    self.assign(i, r, after, action)
                    n += 1
            return dict(version=r, changed=n)

    def trace(self, sid, *, piece=None, fact=None, rev=None, context=180, full=False, known=None):
        with self.atomic(False):
            s = self.source(sid)
            cutoff = point(known, 2**63 - 1, True)
            require(s["seen"] <= cutoff, "該已知時間尚無此原件")
            if known is not None:
                last_rev = self.one("select coalesce(max(id),0) from revision where tx<=?", cutoff)
                rev = min(last_rev, rev) if rev is not None else last_rev
            b, text = self.decode(s)
            lo = 0
            hi = len(text)
            brief = text[:128]
            if fact is not None:
                f = self.fact(fact)
                require(f["sid"] == sid, "跨來源事件")
                lo, hi = f["lo"], f["hi"]
                brief = text[lo : min(lo + 128, hi)]
            elif piece is not None:
                r = self.row("select * from piece where id=? and sid=?", piece, sid)
                require(r, "跨來源片段")
                lo, hi = r["lo"], r["hi"]
                brief = r["brief"]
                require(
                    sha(text[lo:hi].encode()) == r["digest"] and brief == text[lo:hi][:128],
                    "片段核對失敗",
                )
            from .positions import align_json, json_match, mapper

            offsets, mapping = mapper(b, text, [(lo, hi)], s["codec"])
            if offsets:
                original = b[offsets[lo] : offsets[hi]].decode()
                require(
                    (
                        original
                        if mapping == "direct"
                        else original.replace("\r\n", "\n").replace("\r", "\n")
                    )
                    == text[lo:hi],
                    "位元組定位不吻合",
                )
            facts = []
            for r in self.db.execute("select id from fact where sid=? order by id", (sid,)):
                f = dict(self.fact(r[0]))
                f["v0"] = iso(f["v0"])
                f["v1"] = iso(f["v1"])
                facts.append(f)
            left_index = 0 if full else max(0, lo - context)
            u = len(text) if full else min(len(text), hi + context)
            byte_range = [offsets[lo], offsets[hi]] if offsets else None
            if not offsets and json_match(b, text):
                mapping = "json_indent_2"
                a, z = next(align_json(b, text, [(lo, hi)]))
                if a is not None:
                    byte_range = [a, z]
            edges = [
                dict(x)
                for x in self.db.execute(
                    "select l.* from link l join source a1 on a1.id=l.a join source b1 on b1.id=l.b where (l.a=? or l.b=?) and a1.seen<=? and b1.seen<=?",
                    (sid, sid, cutoff, cutoff),
                )
            ]
            for f in facts:
                if f["ref"] is not None:
                    edges.append(
                        dict(
                            kind=f["op"],
                            event=f["id"],
                            previous=f["ref"],
                            other_source=self.fact(f["ref"])["sid"],
                        )
                    )
            for row in self.db.execute(
                "select f.id,f.op,f.ref,f.sid from fact f join fact old on f.ref=old.id join source s on s.id=f.sid where old.sid=? and s.seen<=?",
                (sid, cutoff),
            ):
                edges.append(dict(kind=row[1], event=row[0], previous=row[2], other_source=row[3]))
            for hit in re.finditer(
                r"因為([^，。！?\n]{1,180})，所以([^。！？\n]{1,180})", text[lo:hi]
            ):
                edges.append(
                    dict(
                        kind="原文陳述因果",
                        cause=hit[1],
                        effect=hit[2],
                        chars=[lo + hit.start(), lo + hit.end()],
                    )
                )
            return dict(
                id=sid,
                uid=s["uid"],
                project=s["project"],
                subject=s["subject"],
                actor=s["actor"],
                kind=s["kind"],
                uri=s["uri"],
                recorded=iso(s["seen"]),
                observed=iso(s["observed"]),
                family=s["family"],
                parent=s["parent"],
                session=s["session"],
                metadata=json.loads(s["meta"]),
                L0=self.labelset(sid, rev),
                L1=brief,
                L2=facts,
                L3=edges,
                L4=dict(context=text[left_index:u], start=left_index),
                L5=dict(
                    sha256=s["sha"],
                    bytes=len(b),
                    codec=s["codec"],
                    text_sha256=s["text_sha"],
                    chars=[lo, hi],
                    mapping=mapping,
                    raw_bytes=byte_range,
                    verified=byte_range is not None,
                    raw_integrity=True,
                ),
                quote=text[lo:hi],
            )

    def export(self, sid, path):
        b, _ = self.decode(self.source(sid))
        with open(path, "xb") as f:
            f.write(b)
            f.flush()
            os.fsync(f.fileno())
        require(sha(Path(path).read_bytes()) == sha(b), "匯出校驗不符")
        return dict(size=len(b), sha256=sha(b))

    def evidence(self, field, project="一般", subject="預設", known=None, valid=None):
        """Return traces of all claims, including non-voting summaries and tentative near duplicates."""
        with self.atomic(False):
            result = self.timeline(field, project, subject, valid, known)
            rows = result["history"]
            groups = self.groups([r["source"] for r in rows], point(known, 2**63 - 1, True))
            dup = {}
            quotes = {}
            families = {}
            near = []
            opposition = []
            live = []
            for r in rows:
                sid = r["source"]
                s = self.source(sid)
                f = self.fact(r["id"])
                text = self.decode(s)[1]
                quote = text[f["lo"] : f["hi"]]
                require(f["value"] is None or f["value"] in quote, "來源原文無此值")
                r.update(
                    quote=quote,
                    root_group=groups[sid],
                    parent=s["parent"],
                    uri=s["uri"],
                    verified=(
                        self.trace(sid, fact=r["id"])["L5"]["verified"]
                        if s["codec"] is None
                        else True
                    ),
                )
                families.setdefault(groups[sid], []).append(r["id"])
                normalized = re.sub(r"\s+|[。！？!?,，；;]", "", norm(quote))
                dup.setdefault(normalized, []).append(r["id"])
                if normalized not in quotes:
                    grams = {normalized[i : i + 2] for i in range(len(normalized) - 1)}
                    if len(grams) >= 5:
                        for old, g in quotes.values():
                            overlap = len(g & grams) / max(1, len(g | grams))
                            if overlap >= 0.72:
                                near.append([old, r["id"], round(overlap, 3)])
                    quotes[normalized] = (r["id"], grams)
                if r["state"] in ("有效", "衝突"):
                    if r["state"] == "衝突":
                        opposition.extend(
                            [[r["id"], prev["id"]] for prev in live if r["value"] != prev["value"]]
                        )
                    live.append(r)
            result.update(
                families=families,
                duplicates=[a for a in dup.values() if len(a) > 1],
                similar=near,
                conflict_pairs=opposition,
                independence="依上游、內容和來源分組，獨立性仍待核實。相似句只列候選。",
            )
            return result

    def versions(self, sid, known=None):
        with self.atomic(False):
            p = self.source(sid)
            at = point(known, 2**63 - 1, True)
            if p["kind"] == "library":
                items = self.db.execute(
                    "select * from source where kind=? and family=? and seen<=? order by observed,seen",
                    (p["kind"], p["family"], at),
                )
            elif p["kind"] == "document" and p["uri"]:
                items = self.db.execute(
                    "select * from source where kind=? and uri=? and project=? and subject=? and seen<=? order by seen",
                    (p["kind"], p["uri"], p["project"], p["subject"], at),
                )
            else:
                items = [p] if p["seen"] <= at else []
            out = []
            for r in items:
                require(seal(r, SOURCE) == r["seal"], "來源校驗錯誤")
                out.append(
                    dict(
                        id=r["id"],
                        sha256=r["sha"],
                        observed=iso(r["observed"]),
                        stored=iso(r["seen"]),
                        active=bool(
                            self.one(
                                "select active from visibility where sid=? and tx<=? order by tx desc limit 1",
                                r["id"],
                                at,
                            )
                        ),
                        changes=[
                            dict(recorded=iso(t), active=bool(a))
                            for t, a in self.db.execute(
                                "select tx,active from visibility where sid=? and tx<=? order by tx",
                                (r["id"], at),
                            )
                        ],
                        legacy_document=json.loads(r["meta"]).get("document"),
                    )
                )
            return out
