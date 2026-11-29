import math
import os
import subprocess
import sys

import pytest

from v4ult_hub.embed import FastEmbedder, HashEmbedder


def cos(a, b):
    return sum(x * y for x, y in zip(a, b, strict=True))


def test_hash_deterministic_and_normalized():
    e = HashEmbedder()
    assert (e.name, e.dim) == ("hash-64", 64)
    [a, b] = e.embed(["Mom trip Japan", "Mom trip Japan"])
    assert a == b and len(a) == 64
    assert math.isclose(math.hypot(*a), 1.0)
    # Vectors are persisted, so they must not depend on the process hash seed.
    code = "from v4ult_hub.embed import HashEmbedder as H; print(H().embed(['Mom trip Japan'])[0])"
    for seed in ("1", "2"):
        out = subprocess.check_output(
            [sys.executable, "-c", code], env=os.environ | {"PYTHONHASHSEED": seed}
        )
        assert out.decode().strip() == str(a)


def test_hash_similarity_shared_tokens():
    q, near, far = HashEmbedder().embed(["mom trip japan", "japan trip", "ramen recipe"])
    assert cos(q, near) > cos(q, far)


def test_hash_empty_text_is_zero_vector():
    assert HashEmbedder().embed([""]) == [[0.0] * 64]
    assert HashEmbedder().embed([]) == []


@pytest.mark.slow
def test_fastembed_smoke():
    e = FastEmbedder("BAAI/bge-small-en-v1.5")
    assert e.name == "BAAI/bge-small-en-v1.5" and e.dim == 384
    [v] = e.embed(["hello"])
    assert len(v) == 384 and type(v[0]) is float
    assert e.embed([]) == []
