"""Text embedders: a real ONNX model and a deterministic stand-in for tests."""

import hashlib
import math
import re
from typing import Protocol

from fastembed import TextEmbedding


class Embedder(Protocol):
    name: str
    dim: int

    def embed(self, texts: list[str]) -> list[list[float]]: ...


class HashEmbedder:
    """Bag of lowercase tokens hashed into buckets, L2-normalized."""

    name = "hash-64"
    dim = 64

    def embed(self, texts: list[str]) -> list[list[float]]:
        return [self._one(text) for text in texts]

    def _one(self, text: str) -> list[float]:
        vector = [0.0] * self.dim
        for token in re.findall(r"\w+", text.lower()):
            # Not hash(): it is salted per process and these vectors get stored.
            digest = hashlib.sha256(token.encode()).digest()
            vector[int.from_bytes(digest[:8], "big") % self.dim] += 1.0
        norm = math.hypot(*vector)
        return [v / norm for v in vector] if norm else vector


class FastEmbedder:
    def __init__(self, model_name: str) -> None:
        self.name = model_name
        self._model = TextEmbedding(model_name)
        # Probe once: the store needs dim before the first real embed.
        self.dim = len(self.embed(["dim probe"])[0])

    def embed(self, texts: list[str]) -> list[list[float]]:
        return [vector.tolist() for vector in self._model.embed(texts)]
