"""Tests for the API. Importing this package keeps a local `.env` out of the tests."""

import os

# A developer's apps/api/.env (model provider, keys) must not change test behaviour.
os.environ["DRC_DOTENV"] = "0"
# Most tests call endpoints without a session, as before accounts existed. The
# account tests (tests/test_auth_*.py) turn this back on for themselves.
os.environ["AUTH_REQUIRED"] = "0"
# A fixed secret, so tests never write apps/api/.data/secret_key.
os.environ["SECRET_KEY"] = "test-only-secret-key-0123456789-abcdefghijklmnop"
os.environ["APP_ENV"] = "development"
# Knowledge indexing runs on every ingest; tests use keyless word-hash embeddings
# so no model is downloaded (set EMBEDDING_PROVIDER=local to try the real one).
os.environ.setdefault("EMBEDDING_PROVIDER", "hash")
