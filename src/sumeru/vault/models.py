"""Vector format identifiers are part of the existing on-disk format."""

from sumeru.config import model_dir

BGE_VERSION = "bge-small-zh-v1.5-75c43b06-q8-t2s-cls-256-s40-v1"
E5_VERSION = "e5-multilingual-small-761b726d-mean-252-s32-v1"


def configured(folder: str) -> bool:
    return (model_dir() / folder).is_dir()


def has_models() -> bool:
    return configured("weights") or configured("e5")
