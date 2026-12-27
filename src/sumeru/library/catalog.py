"""Local research library. Titles locate documents, never supply the quote."""

from pathlib import Path

from sumeru.config import data_home, library_dir

from .tree import Tree


def archive_path():
    return data_home() / "standalone/research38/archive.db"


def documents(directory=None):
    folder = Path(directory) if directory is not None else library_dir()
    return sorted(
        p for p in folder.rglob("*") if p.suffix.lower() in (".md", ".txt") and p.is_file()
    )


def prepare(path=None, *, directory=None):
    files = documents(directory)
    if not files:
        raise FileNotFoundError("請先在研究資料夾放入 Markdown 或文字檔")
    path = Path(path) if path is not None else archive_path()
    path.parent.mkdir(exist_ok=True, parents=True)
    with Tree(path) as t:
        t.add_files(files)
        return dict(stats=t.stats(), audit=t.audit(), titles=len(files))


def query(text, path=None, limit=6, *, directory=None):
    path = Path(path) if path is not None else archive_path()
    if not path.is_file():
        raise ValueError("尚未建立研究索引")
    if not text.strip():
        return dict(hits=[], warnings=["請填要找的原話或關鍵字"])
    labels = {str(p.resolve()): p.stem for p in documents(directory)}
    with Tree(path) as t:
        byname = t.browse(text, labels, limit=limit, chars=550)
        issues = list(t.warnings)
        found = t.search(text, limit=limit, chars=550)
        issues.extend(t.warnings)
        hits = []
        used = set()
        for n in range(limit):
            for group in (found, byname):
                if n >= len(group) or group[n]["source"] in used:
                    continue
                hit = group[n]
                if t.read(hit["ref"])["quote"] != hit["quote"]:
                    raise ValueError("原文不一致")
                used.add(hit["source"])
                hits.append(hit)
        return dict(hits=hits[:limit], warnings=issues)
