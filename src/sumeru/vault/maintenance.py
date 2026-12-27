import contextlib
import datetime
import hashlib
import sqlite3
import uuid
from pathlib import Path

from sumeru._version import __version__

from .integrity import FACT, SOURCE, require, seal, sha


def check(m, deep=False):
    with m.atomic(bool(deep)):
        tables = {
            t: m.one("select count(*) from " + t)
            for t in (
                "source",
                "raw",
                "piece",
                "vector",
                "labels",
                "assignment",
                "revision",
                "fact",
                "link",
            )
        }
        tables["active"] = m.one(
            "select count(*) from source s where (select active from visibility where sid=s.id order by tx desc limit 1)=1"
        )
        result = dict(
            version=__version__,
            schema=m.one("pragma user_version"),
            counts=tables,
            db=m.one("pragma quick_check"),
            foreign_keys=len(m.db.execute("pragma foreign_key_check").fetchall()),
        )
        if deep:
            from .catalog import checkpoint, verify_indexes, verify_sources

            verify_sources(m)
            verify_indexes(m)
            result.update(indexes_verified=["literal4", "lex"], checkpoint=checkpoint(m))
            checked = located = direct = verified = 0
            from .positions import align_json, json_match, mapper

            for r in m.db.execute("select * from source"):
                require(seal(r, SOURCE) == r["seal"], "來源異常 " + str(r["id"]))
                b, txt = m.decode(r)
                rows = m.db.execute("select * from piece where sid=?", (r["id"],)).fetchall()
                mapped_json = False
                coords, mode = mapper(b, txt, [(p["lo"], p["hi"]) for p in rows], r["codec"])
                if coords:
                    located += 1
                elif json_match(b, txt):
                    mapped_json = True
                    located += 1
                    for p, (lo, hi) in zip(
                        rows, align_json(b, txt, [(p["lo"], p["hi"]) for p in rows])
                    ):
                        require((lo, hi) == (p["b0"], p["b1"]), "JSON位移不符")
                        if lo is not None:
                            verified += 1
                if coords:
                    require(
                        all((coords[p["lo"]], coords[p["hi"]]) == (p["b0"], p["b1"]) for p in rows),
                        "原始位元組定位不符",
                    )
                if mode == "direct":
                    direct += 1
                if not coords and not mapped_json:
                    require(
                        all(p["b0"] is None and p["b1"] is None for p in rows),
                        "無映射卻標示原始位置",
                    )
                for p in rows:
                    lo, hi = p["lo"], p["hi"]
                    body = txt[lo:hi]
                    require(
                        sha(body.encode()) == p["digest"] and p["brief"] == body[:128],
                        "切片異常 " + str(p["id"]),
                    )
                    if coords:
                        raw = b[coords[lo] : coords[hi]].decode()
                        require(
                            (
                                raw
                                if mode == "direct"
                                else raw.replace("\r\n", "\n").replace("\r", "\n")
                            )
                            == body,
                            "座標錯誤",
                        )
                        verified += 1
                    checked += 1
            for r in m.db.execute("select * from fact"):
                require(seal(r, FACT) == r["seal"], "事件完整性失敗")
            for i, v, b, h in m.db.execute("select piece,model,data,digest from vector"):
                require(sha(str(i).encode() + v.encode() + b) == h, "向量驗證失敗")
            result.update(
                unlocated_pieces=checked - verified,
                pieces_verified=checked,
                direct_docs=direct,
                raw_located_docs=located,
                byte_located_pieces=verified,
            )
        if deep:
            from .audit import inspect_extras

            result.update(inspect_extras(m))
        result["ok"] = result["db"] == "ok" and result["foreign_keys"] == 0
        return result


def backup(m, folder=None):
    folder = Path(folder) if folder else m.path.parent / "backups"
    folder.mkdir(parents=True, exist_ok=True)
    name = (
        "vault-"
        + datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
        + "-"
        + uuid.uuid4().hex[:8]
        + ".sqlite3"
    )
    path = folder / name
    temp = folder / (name + ".tmp")
    with contextlib.closing(sqlite3.connect(temp)) as db:
        m.db.backup(db)
        db.execute("pragma journal_mode=delete")
        require(
            db.execute("pragma integrity_check").fetchone()[0] == "ok"
            and not db.execute("pragma foreign_key_check").fetchone(),
            "備份未通過驗證",
        )
    with temp.open("rb") as fp:
        hashsum = hashlib.file_digest(fp, "sha256").hexdigest()
    temp.replace(path)
    checksum = folder / (name + ".sha256")
    checksum.write_text(hashsum + "  " + name + "\n", encoding="utf8")
    return dict(path=str(path), sha256=hashsum, size=path.stat().st_size)
