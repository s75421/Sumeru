"""Resolve storage independently from the installation and working directory."""

import os
from pathlib import Path


def data_home() -> Path:
    return Path(os.environ.get("SUMERU_HOME") or Path.home() / ".sumeru").expanduser().resolve()


def vault_path(home: Path) -> Path:
    return home / "standalone" / "memory3" / "vault.sqlite3"


def model_dir() -> Path:
    return (
        Path(os.environ.get("SUMERU_MODELS") or data_home() / "standalone" / "models")
        .expanduser()
        .resolve()
    )


def library_dir() -> Path:
    return Path(os.environ.get("SUMERU_LIBRARY") or data_home() / "library").expanduser().resolve()
