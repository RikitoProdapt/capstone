"""文を数の並び(ベクトル)にする口。渡してよいのはマスク済みの文だけ。"""
from __future__ import annotations

import hashlib
import math
import os
import re
from typing import Protocol, Sequence


class Embedder(Protocol):
    name: str
    dim: int

    def embed(self, texts: Sequence[str]) -> list[list[float]]: ...


class HashingEmbedder:
    """語と語の並び(2語)をハッシュで決まった次元に落とす。乱数を使わず、いつも同じ結果になる。

    テストと、fastembed を入れていない環境のための代役。意味の近さは語の重なりでしか測れない。
    """

    def __init__(self, dim: int = 256):
        self.dim = dim
        self.name = f"hashing-{dim}"

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        return [self._one(t) for t in texts]

    def _one(self, text: str) -> list[float]:
        words = re.findall(r"[a-z0-9_]+", text.lower())
        vec = [0.0] * self.dim
        for feature in words + [a + " " + b for a, b in zip(words, words[1:])]:
            digest = hashlib.blake2b(feature.encode("utf-8"), digest_size=8).digest()
            index = int.from_bytes(digest[:4], "big") % self.dim
            vec[index] += 1.0 if digest[4] & 1 else -1.0
        norm = math.sqrt(sum(v * v for v in vec))
        if norm == 0:
            vec[0] = 1.0
            return vec
        return [v / norm for v in vec]


class FastEmbedEmbedder:
    """fastembed(ONNX。外部の API を呼ばない)。【未検証】この PC では入れておらず、動かしていない。"""

    def __init__(self, model: str = "BAAI/bge-small-en-v1.5"):
        from fastembed import TextEmbedding

        self._model = TextEmbedding(model_name=model)
        self.name = f"fastembed-{model}"
        self.dim = len(next(iter(self._model.embed(["dimension probe"]))))

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        return [[float(x) for x in v] for v in self._model.embed(list(texts))]


def default_embedder() -> Embedder:
    """`EMBEDDER=fastembed|hashing`。指定が無ければ、fastembed があれば使い、無ければハッシュの代役。"""
    choice = (os.environ.get("EMBEDDER") or "").lower()
    if choice == "hashing":
        return HashingEmbedder()
    try:
        return FastEmbedEmbedder()
    except ImportError:
        if choice == "fastembed":
            raise
        return HashingEmbedder()
