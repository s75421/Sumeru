"""Chinese retrieval on CPU. No hub, downloads, model server or custom ops."""

import hashlib
import threading
from pathlib import Path

import numpy as np

from sumeru.config import model_dir

from .models import BGE_VERSION, E5_VERSION


def file_digest(p):
    with p.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


FILES = {
    "tokenizer.json": "48cea5d44424912a6fd1ea647bf4fe50b55ab8b1e5879c3275f80e339e8fae26",
    "model_quantized.onnx": "15b717c382bcb518ba457b93ea6850ede7f4f1cd8937454aa06972366cd19bcc",
}


GRAPHS = {
    "weights": "e251727c5bc5c8a013266b1c1b4b0f3c22181f01d652b2941435b936c7240896",
    "e5": "275164e58164bbe63b4242eda276af0d43d33f9be0d8d89d669ac190401b8190",
}


class Encoder:
    version = BGE_VERSION
    files = FILES
    folder = "weights"

    def __init__(self, path=None):
        import onnxruntime as ort
        from opencc import OpenCC
        from tokenizers import Tokenizer

        path = Path(path or model_dir() / self.folder)
        for n, h in self.files.items():
            if file_digest(path / n) != h:
                raise ValueError("weight integrity: " + n)
        o = ort.SessionOptions()
        o.enable_cpu_mem_arena = False
        o.enable_mem_pattern = False
        o.add_session_config_entry("session.disable_prepacking", "1")
        o.intra_op_num_threads = o.inter_op_num_threads = 1
        o.add_session_config_entry("session.intra_op.allow_spinning", "0")
        o.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
        graph = path / "external15.onnx"
        if not graph.exists() or file_digest(graph) != GRAPHS.get(self.folder):
            graph = path / "model_quantized.onnx"
        self.model = ort.InferenceSession(
            str(graph), sess_options=o, providers=["CPUExecutionProvider"]
        )
        self.model.disable_fallback()
        if self.model.get_providers() != ["CPUExecutionProvider"]:
            raise RuntimeError("CPU session required")
        self.tok = Tokenizer.from_file(str(path / "tokenizer.json"))
        self.tok.enable_truncation(max_length=256, stride=40)
        self.norm = OpenCC("t2s") if self.folder == "weights" else None
        self.lock = threading.Lock()

    def windows(self, text):
        with self.lock:
            t = self.tok.encode(self.norm.convert(text))
        return [t] + list(t.overflowing)

    def run(self, items):
        n = max(len(i.ids) for i in items)
        x = np.zeros((len(items), n), dtype=np.int64)
        mask = np.zeros_like(x)
        for i, a in enumerate(items):
            x[i, : len(a.ids)] = a.ids
            mask[i, : len(a.ids)] = 1
        feed = {"input_ids": x, "token_type_ids": np.zeros_like(x), "attention_mask": mask}
        h = self.model.run(None, {v.name: feed[v.name] for v in self.model.get_inputs()})[0]
        z = self.pool(h, mask)
        sizes = np.linalg.norm(z, axis=1, keepdims=True)
        if not np.isfinite(sizes).all() or np.any(sizes < 1e-8):
            raise ValueError("bad tensor")
        return z / sizes

    def pool(self, h, mask):
        return h[:, 0, :].copy()

    def vectors(self, text):
        parts = self.windows(text)
        return np.vstack([self.run(parts[i : i + 4]) for i in range(0, len(parts), 4)])

    def query(self, text):
        if len(text) > 4096:
            raise ValueError("query too long")
        vec = self.vectors(text).mean(axis=0)
        return vec / np.linalg.norm(vec)


class E5(Encoder):
    version = E5_VERSION
    folder = "e5"
    files = {
        "model_quantized.onnx": "f80102d3f2a1229f387d3c81909990d8945513e347b0eab049f7de3c6f98c193",
        "tokenizer.json": "0b44a9d7b51c3c62626640cda0e2c2f70fdacdc25bbbd68038369d14ebdf4c39",
    }

    def __init__(self, path=None):
        super().__init__(path)
        self.tok.no_truncation()

    def pool(self, h, mask):
        return (h * mask[:, :, None].astype(np.float32)).sum(axis=1) / mask.sum(
            axis=1, keepdims=True
        ).astype(np.float32)

    def parts(self, text, prefix):
        from types import SimpleNamespace

        head = self.tok.encode(prefix, add_special_tokens=False).ids
        ids = self.tok.encode(text, add_special_tokens=False).ids
        bos = self.tok.token_to_id("<s>")
        eos = self.tok.token_to_id("</s>")
        for i in range(0, max(1, len(ids)), 220):
            yield SimpleNamespace(ids=[bos] + head + ids[i : i + 252] + [eos])
            if i + 252 >= len(ids):
                break

    def windows(self, text):
        return list(self.parts(text, "passage: "))

    def query(self, text):
        if len(text) > 4096:
            raise ValueError("query too long")
        v = self.run(list(self.parts(text, "query: "))[:4]).mean(axis=0)
        return v / np.linalg.norm(v)
