"""Standalone local evidence memory. No services, prompts or agents are registered."""

from pathlib import Path

from .config import data_home, vault_path
from .vault.core import Store
from .vault.ingest import import_file
from .vault.legacy import sync
from .vault.maintenance import backup, check
from .vault.search import Search


class Memory:
    """A single local vault connection. Use a context manager for deterministic cleanup."""

    def __init__(self, path=None, root=None):
        self.root = Path(root).expanduser().resolve() if root is not None else data_home()
        self.store = Store(path or vault_path(self.root))
        self.search = Search(self.store)

    def __enter__(self):
        return self

    def close(self):
        self.store.db.close()

    def __exit__(self, *args):
        self.close()

    def call(self, action, **options):
        m = self.store
        if action == "corroborate":
            from .shelf import corroborate

            return corroborate(self, **options)
        if action == "bundle":
            from .vault.packet import bundle

            return bundle(self, **options)
        if action == "verify_packet":
            from .vault.packet import verify_packet

            return verify_packet(self, **options)
        if action == "rebuild":
            from .vault.catalog import rebuild

            return rebuild(m)
        if action == "checkpoint":
            from .vault.catalog import checkpoint

            return checkpoint(m)
        if action == "audit":
            from .vault.audit import audit

            return audit(m, **options)
        if action in ("record", "import"):
            index = options.pop("index", True)
            result = import_file(m, **options) if action == "import" else m.add(**options)
            if index:
                result["index"] = self.search.index(result["id"])
            return result
        if action == "continuity":
            from sumeru.conversation.continuity import overview

            return overview(m, options.get("project", ""))
        if action == "limits":
            from sumeru.conversation.focus import overview

            return overview(self, options.get("project", ""))
        if action in ("witness", "performance", "selftest"):
            from sumeru.conversation.assurance import performance, selftest
            from sumeru.conversation.witness import summary

            if action == "selftest":
                return selftest()
            return (summary if action == "witness" else performance)(
                self, options.get("project", "")
            )
        if action == "choices":
            from .context.review import recent

            return recent(m, **options)
        if action == "receipts":
            from sumeru.conversation.objective import recent

            return recent(self, **options)
        if action == "verify":
            from sumeru.conversation.objective import verify

            return verify(self, options["job"])
        if action == "learn":
            from sumeru.conversation.capture import learn

            return learn(self, options["event"])
        if action == "recall":
            from sumeru.conversation.recall import recall

            return recall(self, options)
        if action == "search":
            return self.search.find(**options)
        if action == "timeline":
            return m.timeline(**options)
        if action == "evidence":
            return m.evidence(**options)
        if action == "trace":
            return m.trace(**options)
        if action == "export":
            return m.export(**options)
        if action == "taxonomy":
            return m.taxonomy(options.pop("operation", "list"), **options)
        if action == "versions":
            return m.versions(**options)
        if action == "backup":
            return backup(m, **options)
        if action == "status":
            return check(m, **options)
        if action == "index":
            return self.search.index(**options)
        if action == "sync":
            return sync(m, self.root)
        raise ValueError("未知操作 " + action)
