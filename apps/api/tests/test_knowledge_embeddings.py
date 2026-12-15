"""Embedding providers: always 384 numbers of unit length, with an honest fallback."""

import json
import math

import httpx
import pytest

import config
from index.models import EMBEDDING_DIM
from knowledge import embeddings
from knowledge.embeddings import (
    HASH_MODEL,
    embed,
    embed_query,
    embed_with_model,
    embedding_status,
    hash_vector,
    normalise,
    reset_embeddings,
    set_embedding_provider,
)

TEXTS = [
    "A-501 window schedule, row W3: width 1200 mm, height 1500 mm, type SLIDING.",
    "S-501 lintel notes: ALL LINTELS HOT-DIP GALVANISED.",
    "",
]


@pytest.fixture(autouse=True)
def _fresh_provider():
    yield
    set_embedding_provider(None)  # back to the settings (hash in tests)
    embeddings._remote_transport = None


def _length(vector: list[float]) -> float:
    return math.sqrt(sum(x * x for x in vector))


def _cosine(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b, strict=True))


def test_hash_vectors_have_384_numbers_and_unit_length():
    set_embedding_provider("hash")
    vectors, model = embed_with_model(TEXTS)
    assert model == HASH_MODEL and len(vectors) == len(TEXTS)
    for vector in vectors:
        assert len(vector) == EMBEDDING_DIM == 384
        assert _length(vector) == pytest.approx(1.0, abs=1e-6)
    # The same text always gives the same vector; an empty one a fixed vector.
    assert embed([TEXTS[0]])[0] == vectors[0]
    assert vectors[0] == pytest.approx(hash_vector(TEXTS[0]))
    assert vectors[2] == [1.0] + [0.0] * 383
    assert embed([]) == []
    status = embedding_status()
    assert (status.configured, status.provider, status.fallback) == ("hash", "hash", False)


def test_hash_vectors_put_texts_that_share_words_closer():
    set_embedding_provider("hash")
    question, _model = embed_query("are the lintels galvanised")
    row, lintels, _empty = embed(TEXTS)
    assert _cosine(question, lintels) > _cosine(question, row) + 0.1
    # Stemming: "lintels" and "lintel" count as the same word.
    assert _cosine(hash_vector("lintels"), hash_vector("lintel")) == pytest.approx(1.0)


def test_normalise_always_returns_unit_length():
    assert _length(normalise([3.0, 4.0])) == pytest.approx(1.0)
    assert normalise([0.0, 0.0, 0.0]) == [1.0, 0.0, 0.0]
    assert normalise([float("nan"), 1.0]) == [1.0, 0.0]


def test_local_model_vectors_have_384_numbers_and_unit_length():
    set_embedding_provider("local")
    vectors, model = embed_with_model(TEXTS[:2])
    if embedding_status().fallback:
        pytest.skip(f"the local model cannot be loaded here: {embedding_status().reason}")
    assert model != HASH_MODEL
    for vector in vectors:
        assert len(vector) == EMBEDDING_DIM
        assert _length(vector) == pytest.approx(1.0, abs=1e-4)
    # It knows meaning, not only words: "glazing" is nearer the window row.
    question, _model = embed_query("size of the glazing")
    assert _cosine(question, vectors[0]) > _cosine(question, vectors[1])


def test_a_provider_that_cannot_start_falls_back_to_hash_and_says_so(monkeypatch):
    def broken(_model_name):
        raise OSError("no network")

    monkeypatch.setattr(embeddings, "_LocalProvider", broken)
    set_embedding_provider("local")
    before = embedding_status()
    assert (before.provider, before.fallback, before.loaded) == ("local", False, False)
    vectors, model = embed_with_model(TEXTS[:1])
    assert model == HASH_MODEL and vectors[0] == pytest.approx(hash_vector(TEXTS[0]))
    status = embedding_status()
    assert (status.configured, status.provider, status.model) == ("local", "hash", HASH_MODEL)
    assert status.fallback is True and "OSError" in status.reason and status.loaded is True
    # An unknown provider name falls back the same way, naming the choices.
    set_embedding_provider("word2vec")
    assert embed_with_model(["x"])[1] == HASH_MODEL
    assert "local, fireworks, hash" in embedding_status().reason


def test_fireworks_provider_asks_for_384_dimensions_and_normalises(monkeypatch):
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen["url"], seen["body"] = str(request.url), body
        seen["auth"] = request.headers["authorization"]
        rows = [
            {"index": i, "embedding": [2.0] + [0.0] * (EMBEDDING_DIM - 1)}
            for i in range(len(body["input"]))
        ]
        return httpx.Response(200, json={"data": list(reversed(rows))})

    monkeypatch.setenv("EMBEDDING_API_KEY", "test-key")
    monkeypatch.setenv("LLM_BASE_URL", "https://example.test/v1")
    config.get_settings.cache_clear()
    try:
        embeddings._remote_transport = httpx.MockTransport(handler)
        set_embedding_provider("fireworks", "some/embedding-model")
        vectors, model = embed_with_model(["one", "two"])
        assert model == "some/embedding-model"
        assert seen["url"] == "https://example.test/v1/embeddings"
        assert seen["body"]["dimensions"] == EMBEDDING_DIM and seen["body"]["input"] == [
            "one",
            "two",
        ]
        assert seen["auth"] == "Bearer test-key"
        assert all(v[0] == pytest.approx(1.0) and _length(v) == pytest.approx(1.0) for v in vectors)

        # A failing endpoint never raises: hash vectors are used and the status says why.
        embeddings._remote_transport = httpx.MockTransport(lambda _r: httpx.Response(503))
        reset_embeddings()
        vectors, model = embed_with_model(["one"])
        assert model == HASH_MODEL and vectors[0] == pytest.approx(hash_vector("one"))
        assert embedding_status().fallback and "503" in embedding_status().reason
    finally:
        monkeypatch.undo()
        config.get_settings.cache_clear()
