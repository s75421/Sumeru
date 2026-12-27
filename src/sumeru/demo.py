"""A reproducible round trip with no persistent user files."""

from pathlib import Path
from tempfile import TemporaryDirectory

from .api import Memory


def run_demo() -> dict:
    with TemporaryDirectory() as tmp, Memory(root=Path(tmp)) as memory:
        project = "展覽"
        text = "臨時通行證交給小禾保管，閉館再收回。"
        saved = memory.call("record", text=text, project=project, index=False)
        result = memory.call("search", query="通行證", project=project, semantic=False)
        hit = result["hits"][0]
        lo, hi = hit["chars"]
        if not hit["verified"] or text[lo:hi] != hit["excerpt"]:
            raise RuntimeError("Source verification failed")
        return {
            "project": project,
            "source": saved["id"],
            "quote": hit["excerpt"],
            "characters": [lo, hi],
            "verified": True,
        }
