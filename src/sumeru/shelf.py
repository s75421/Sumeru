"""Search one vault at a time without merging names, user scopes or record numbers."""

from pathlib import Path

from .api import Memory
from .vault.integrity import require
from .vault.literal import exact


def across(paths, *, project, query, subject="預設", top=5, known=None):
    require(
        project
        and subject
        and query.strip()
        and len(query) <= 420
        and type(top) is int
        and top > 0,
        "請指定專案、對象、查詢片段及正整數筆數",
    )
    files = list(dict.fromkeys(Path(p).expanduser().resolve() for p in paths))
    require(files, "至少需要一個庫")
    volumes = []
    for i, path in enumerate(files, 1):
        try:
            if not path.is_file() or path.stat().st_size == 0:
                raise FileNotFoundError("缺少記憶庫")
            with Memory(path) as app, app.store.atomic(False):
                hits = exact(app.store, query, project, subject, known=known, top=top + 1)["hits"]
                volumes.append(
                    dict(volume=i, name=path.name, ok=True, more=len(hits) > top, hits=hits[:top])
                )
        except Exception as exc:
            volumes.append(dict(volume=i, name=path.name, ok=False, error=str(exc), hits=[]))
    return dict(ok=all(x["ok"] for x in volumes), volumes=volumes)


def corroborate(app, *, project, query, subject="預設", known=None):
    """Slow independent reference. Read originals, never the index, to find omissions."""
    from .vault.clock import point

    require(project and subject and query.strip() and len(query) <= 420, "請提供查詢範圍與原文片段")
    cutoff = point(known, 2**63 - 1, True)
    m = app.store
    from .vault.literal import original_ids

    with m.atomic(False):
        expected = original_ids(m, query, project, subject, cutoff)
        actual = {
            r["id"]
            for r in exact(m, query, project, subject, known=known, top=len(expected) + 1)["hits"]
        }
        return dict(
            ok=expected == actual,
            originals=len(expected),
            retrieved=len(actual),
            missing=sorted(expected - actual),
            unexpected=sorted(actual - expected),
        )
