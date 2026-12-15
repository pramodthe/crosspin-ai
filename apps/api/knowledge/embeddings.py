"""Turn text into vectors for the knowledge base: always 384 numbers, unit length.

An embedding is a list of numbers that places a text in a space where texts
with a similar meaning sit close together. The search compares the vector of
a question with the vectors of the stored chunks.

One interface, three providers, chosen by `EMBEDDING_PROVIDER`:

    local      A small model run in this process (fastembed,
               "BAAI/bge-small-en-v1.5"), loaded once on first use. No key.
    fireworks  The OpenAI-compatible `/embeddings` endpoint at `LLM_BASE_URL`
               with `EMBEDDING_API_KEY`, asked for 384 dimensions.
    hash       Word-hash vectors made with no model: texts that share words
               get close vectors. For tests, and as the fallback.

Usage:

    vectors = embed(["A-501 window schedule, row W3: width 1200 mm."])
    vector, model = embed_query("how wide is W3")
    embedding_status()   # which provider is really in use, and why

Fallback: when the configured provider cannot work (the local model cannot be
downloaded on a first run without network, the key is missing, the remote
call fails), `hash` is used instead and `embedding_status()` says so; `/health`
and the knowledge stats show it. Vectors from different models cannot be
compared, so every stored chunk records the model that made its vector.

Limits: the local model reads about the first 512 word pieces of a text and
is English only. Text sent to the `fireworks` provider leaves this machine.
Nothing here logs text, only counts and timings.
"""

from __future__ import annotations

import hashlib
import logging
import math
import threading
import time
from dataclasses import dataclass

from config import get_settings
from index.models import EMBEDDING_DIM
from knowledge.text import words

log = logging.getLogger("drc.knowledge.embeddings")

# The version changes whenever `knowledge.text.words` or the hashing does, so
# chunks embedded the old way are embedded again instead of being compared.
HASH_MODEL = "hash-384-v2"
PROVIDERS = ("local", "fireworks", "hash")
BATCH_SIZE = 64  # texts per model call or HTTP request
REMOTE_TIMEOUT_S = 30.0


class EmbeddingError(Exception):
    """A provider could not produce vectors; the message says why (no text in it)."""


@dataclass(frozen=True)
class EmbeddingStatus:
    """Which embedding provider is in use.

    Attributes:
        configured: The provider asked for by `EMBEDDING_PROVIDER`, e.g. "local".
        provider: The provider that made the latest vectors: the configured
            one, or "hash" after a fallback.
        model: The model that goes with `provider`, e.g. "BAAI/bge-small-en-v1.5".
        fallback: True when the configured provider could not be used and
            "hash" took its place.
        reason: Why it fell back, e.g. "model could not be loaded (OSError)";
            None when there was no fallback.
        loaded: True once the provider has produced at least one vector (or
            failed trying), so `fallback` reflects a real attempt.
    """

    configured: str
    provider: str
    model: str
    fallback: bool
    reason: str | None
    loaded: bool


# ---------------------------------------------------------------------------
# Vectors
# ---------------------------------------------------------------------------


def normalise(vector: list[float]) -> list[float]:
    """Return a vector scaled to length 1.

    Args:
        vector: Any list of numbers.

    Returns:
        The same direction with length 1. A vector of zeros (or with a value
        that is not a number) becomes [1, 0, 0, ...] so the result is always
        unit length.
    """
    total = math.sqrt(sum(x * x for x in vector))
    if not total or not math.isfinite(total):
        return [1.0] + [0.0] * (len(vector) - 1)
    return [float(x / total) for x in vector]


def _bucket(feature: str) -> tuple[int, float]:
    digest = hashlib.blake2b(feature.encode("utf-8"), digest_size=8).digest()
    number = int.from_bytes(digest, "big")
    return number % EMBEDDING_DIM, 1.0 if (number >> 40) & 1 else -1.0


def hash_vector(text: str) -> list[float]:
    """Return the word-hash vector of a text: 384 numbers, unit length, no model.

    Texts that share words (after stemming) get close vectors; word order
    matters a little through word pairs. It knows nothing about meaning:
    "window" and "glazing" are unrelated to it.

    Args:
        text: Any text, e.g. "ALL LINTELS HOT-DIP GALVANISED."

    Returns:
        The vector. The same text always gives the same vector; an empty
        text gives [1, 0, 0, ...].
    """
    tokens = words(text)
    counts: dict[str, float] = {}
    for token in tokens:
        # Tags and numbers ("w3", "1200") identify things; weigh them up.
        weight = 2.0 if any(ch.isdigit() for ch in token) else 1.0
        counts[token] = counts.get(token, 0.0) + weight
    for a, b in zip(tokens, tokens[1:], strict=False):
        pair = f"{a} {b}"
        counts[pair] = counts.get(pair, 0.0) + 0.5
    vector = [0.0] * EMBEDDING_DIM
    for feature, count in counts.items():
        index, sign = _bucket(feature)
        vector[index] += sign * (1.0 + math.log(count)) if count >= 1 else sign * count
    return normalise(vector)


# ---------------------------------------------------------------------------
# Providers
# ---------------------------------------------------------------------------


class _HashProvider:
    name = "hash"
    model = HASH_MODEL

    def embed(self, texts: list[str], query: bool = False) -> list[list[float]]:
        return [hash_vector(t) for t in texts]


class _LocalProvider:
    name = "local"

    def __init__(self, model_name: str):
        from fastembed import TextEmbedding

        self.model = model_name
        self._engine = TextEmbedding(model_name)

    def embed(self, texts: list[str], query: bool = False) -> list[list[float]]:
        if query:
            rows = self._engine.query_embed(texts)
        else:
            rows = self._engine.embed(texts, batch_size=BATCH_SIZE)
        return [[float(x) for x in row] for row in rows]


class _FireworksProvider:
    name = "fireworks"

    def __init__(self, base_url: str, api_key: str, model_name: str):
        if not api_key:
            raise EmbeddingError("EMBEDDING_API_KEY is not set")
        self.model = model_name
        self._url = base_url.rstrip("/") + "/embeddings"
        self._headers = {"Authorization": f"Bearer {api_key}"}

    def embed(self, texts: list[str], query: bool = False) -> list[list[float]]:
        import httpx

        out: list[list[float]] = []
        with httpx.Client(timeout=REMOTE_TIMEOUT_S, transport=_remote_transport) as client:
            for start in range(0, len(texts), BATCH_SIZE):
                batch = texts[start : start + BATCH_SIZE]
                response = client.post(
                    self._url,
                    headers=self._headers,
                    json={"model": self.model, "input": batch, "dimensions": EMBEDDING_DIM},
                )
                if response.status_code >= 400:
                    raise EmbeddingError(f"embeddings endpoint answered {response.status_code}")
                rows = sorted(response.json().get("data") or [], key=lambda r: r.get("index", 0))
                if len(rows) != len(batch):
                    raise EmbeddingError("embeddings endpoint returned the wrong number of rows")
                out += [list(r.get("embedding") or []) for r in rows]
        return out


_lock = threading.RLock()  # guards the small state below
_load_lock = threading.Lock()  # held while a provider is being built
_provider: object | None = None
_override: tuple[str, str | None] | None = None
_fallback_reason: str | None = None
_loaded = False
_remote_transport = None  # tests put an httpx.MockTransport here


def _configured() -> tuple[str, str]:
    settings = get_settings()
    if _override is not None:
        name, model = _override
        return name, model or settings.embedding_model
    return settings.embedding_provider, settings.embedding_model


def _build(name: str, model: str) -> object:
    if name == "hash":
        return _HashProvider()
    if name == "local":
        return _LocalProvider(model)
    if name == "fireworks":
        settings = get_settings()
        return _FireworksProvider(settings.llm_base_url, settings.embedding_api_key, model)
    raise EmbeddingError(f'EMBEDDING_PROVIDER must be one of {", ".join(PROVIDERS)}, not "{name}"')


def _fall_back(reason: str) -> _HashProvider:
    global _provider, _fallback_reason
    with _lock:
        if _fallback_reason != reason:
            log.warning("embeddings fall back to hash: %s", reason)
        _fallback_reason = reason
        _provider = _HashProvider()
        return _provider


def _active() -> object:
    # Build the provider once; a provider that cannot start is replaced by
    # the hash provider for the rest of the process (see `reset_embeddings`).
    # Loading holds only `_load_lock`, so `embedding_status()` never waits
    # for a model download.
    global _provider, _loaded
    provider = _provider
    if provider is not None:
        return provider
    with _load_lock:
        if _provider is not None:
            return _provider
        name, model = _configured()
        started = time.perf_counter()
        try:
            built = _build(name, model)
        except EmbeddingError as exc:
            built = _fall_back(str(exc))
        except Exception as exc:  # noqa: BLE001 - no network, bad model name, missing files
            built = _fall_back(f"{name} model could not be loaded ({type(exc).__name__})")
        else:
            log.info(
                "embedding provider ready provider=%s in %.2fs", name, time.perf_counter() - started
            )
        with _lock:
            _provider = built
            _loaded = True
        return built


def _checked(vectors: list[list[float]], count: int) -> list[list[float]]:
    if len(vectors) != count:
        raise EmbeddingError("provider returned the wrong number of vectors")
    if any(len(v) != EMBEDDING_DIM for v in vectors):
        raise EmbeddingError(f"provider did not return {EMBEDDING_DIM} dimensions")
    return [normalise(v) for v in vectors]


def embed_with_model(texts: list[str], query: bool = False) -> tuple[list[list[float]], str]:
    """Embed texts and say which model made the vectors.

    Use this when the vectors are stored or compared with stored ones: only
    vectors from the same model can be compared.

    Args:
        texts: The texts, e.g. ["A-501 window schedule, row W3: ..."].
        query: True when the texts are questions (some models embed a
            question differently from a passage).

    Returns:
        (vectors, model): one unit-length vector of 384 numbers per text, in
        order, and the model name, e.g. "BAAI/bge-small-en-v1.5" or
        "hash-384-v2" after a fallback. ([], model) for no texts.
    """
    global _provider
    provider = _active()
    if not texts:
        return [], provider.model  # type: ignore[attr-defined]
    cleaned = [t if (t or "").strip() else " " for t in texts]
    started = time.perf_counter()
    try:
        vectors = _checked(provider.embed(cleaned, query=query), len(cleaned))  # type: ignore[attr-defined]
    except Exception as exc:  # noqa: BLE001 - any provider failure falls back, never raises
        if isinstance(provider, _HashProvider):
            raise
        reason = str(exc) if isinstance(exc, EmbeddingError) else type(exc).__name__
        fallback = _fall_back(f"{provider.name} embedding failed ({reason})")  # type: ignore[attr-defined]
        if provider.name == "fireworks":  # type: ignore[attr-defined]
            # A remote failure may pass; try the endpoint again on the next call.
            with _lock:
                _provider = provider
        return [hash_vector(t) for t in cleaned], fallback.model
    if not isinstance(provider, _HashProvider):
        _note_success(provider)
    log.debug(
        "embedded count=%d provider=%s in %.3fs",
        len(cleaned),
        provider.name,  # type: ignore[attr-defined]
        time.perf_counter() - started,
    )
    return vectors, provider.model  # type: ignore[attr-defined]


def _note_success(provider: object) -> None:
    global _fallback_reason
    if _fallback_reason is not None and provider.name == "fireworks":  # type: ignore[attr-defined]
        _fallback_reason = None


def embed(texts: list[str]) -> list[list[float]]:
    """Return one vector per text: 384 numbers each, unit length.

    Args:
        texts: The passages to embed, e.g. ["Every sheet shall show the date."].

    Returns:
        The vectors, in the order of `texts`. Empty for no texts. Never
        raises for a provider problem: it falls back to hash vectors (see
        `embedding_status`).
    """
    return embed_with_model(texts)[0]


def embed_query(text: str) -> tuple[list[float], str]:
    """Embed one question for searching.

    Args:
        text: The question, e.g. "lintel over the kitchen window".

    Returns:
        (vector, model): the question's unit-length vector and the model that
        made it; compare it only with chunks embedded by the same model.
    """
    vectors, model = embed_with_model([text], query=True)
    return vectors[0], model


def active_model() -> str:
    """Return the model whose vectors are being stored now, e.g. "hash-384-v2".

    The first call may load the local model (a second or two, longer on the
    very first run while it downloads).
    """
    return _active().model  # type: ignore[attr-defined]


def embedding_status() -> EmbeddingStatus:
    """Report which provider is in use, without loading anything.

    Returns:
        The status. Before the first embedding `loaded` is False and
        `provider` is the configured one; after a failed load `provider` is
        "hash", `fallback` is True and `reason` says why.
    """
    name, model = _configured()
    with _lock:
        fell_back = _fallback_reason is not None and name != "hash"
        return EmbeddingStatus(
            configured=name,
            provider="hash" if fell_back else name,
            model=HASH_MODEL if fell_back or name == "hash" else model,
            fallback=fell_back,
            reason=_fallback_reason if fell_back else None,
            loaded=_loaded,
        )


def warm_up(background: bool = True) -> None:
    """Load the embedding provider ahead of the first request.

    The local model takes a moment to load (and downloads once); doing it at
    start-up keeps that wait out of the first upload or search.

    Args:
        background: True loads in a daemon thread and returns at once; False
            loads before returning.
    """
    if background:
        threading.Thread(target=_active, name="embedding-warm-up", daemon=True).start()
    else:
        _active()


def set_embedding_provider(provider: str | None, model: str | None = None) -> None:
    """Use another provider from now on, for tests and the retrieval evaluation.

    Args:
        provider: "local", "fireworks" or "hash"; None returns to the settings.
        model: The model for it; None keeps `EMBEDDING_MODEL`.
    """
    global _override
    with _lock:
        _override = (provider.strip().lower(), model) if provider else None
    reset_embeddings()


def reset_embeddings() -> None:
    """Forget the loaded provider and any fallback, so the next call starts fresh."""
    global _provider, _fallback_reason, _loaded
    with _lock:
        _provider = None
        _fallback_reason = None
        _loaded = False
