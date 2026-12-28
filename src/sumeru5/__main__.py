"""Standalone evidence commands, without implicit enrollment in a host application."""

from sumeru.config import data_home

from .cli import run

if __name__ == "__main__":
    directory = data_home() / "evidence"
    directory.mkdir(parents=True, exist_ok=True)
    run(directory / "cli.py")
