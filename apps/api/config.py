"""Settings for the API, read once from environment variables.

Every setting has a default that works on a laptop with no accounts: SQLite
in `apps/api/.data/`, files on local disk, and no model key (offline mode).
Production sets the variables listed in `spec/tech.md` section 7.

Values can also live in `apps/api/.env` (git-ignored, one `NAME=value` per
line). The file is read on the first `get_settings()` call; a variable that
is already set in the environment wins over the file. Set `DRC_DOTENV=0` to
skip the file (the test suite does, so a local key never reaches tests).

Use `get_settings()` anywhere; it returns the same object every time.

Importing this module also turns off Pydantic AI's start-up banner and its
daily update check over the network (`PYDANTIC_AI_NO_BANNER`,
`PYDANTIC_AI_NO_VERSION_CHECK`), unless the environment already sets them.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

# The agents run on Pydantic AI, which would otherwise print a banner and ask
# the network for a newer version on its first run. Set before it is imported.
os.environ.setdefault("PYDANTIC_AI_NO_BANNER", "1")
os.environ.setdefault("PYDANTIC_AI_NO_VERSION_CHECK", "1")

API_DIR = Path(__file__).resolve().parent
REPO_ROOT = API_DIR.parent.parent


def _env(name: str, default: str) -> str:
    value = os.environ.get(name)
    return value if value not in (None, "") else default


@dataclass(frozen=True)
class Settings:
    """Settings the API reads at start-up.

    Attributes:
        database_url: SQLAlchemy URL, e.g. "sqlite:///.data/drc.db" or a Postgres URL.
        storage_dir: Folder for uploaded files when no blob store is configured.
        public_api_url: Address the browser uses to reach this API, for file links.
        llm_provider: "openai" (any OpenAI-compatible endpoint, Fireworks Nexus by
            default) or "anthropic" (the Claude API through the Anthropic SDK).
        llm_base_url: OpenAI-compatible endpoint; the Nexus Auto endpoint by default.
            Not used by the "anthropic" provider.
        llm_api_key: Key for the endpoint. Empty means offline mode, except that
            the "anthropic" provider also accepts ANTHROPIC_API_KEY from the
            environment.
        llm_model: Model id sent with each request, e.g. "auto" for Nexus or
            "claude-haiku-5-5" for the "anthropic" provider.
        llm_max_concurrency: Most model requests in flight at once, e.g. 8.
        embedding_provider: Where embeddings come from: "local" (a small model
            run in this process, no key), "fireworks" (the OpenAI-compatible
            embeddings endpoint at `llm_base_url`, needs `embedding_api_key`),
            or "hash" (a keyless word-hash vector, for tests and as a fallback).
        embedding_model: The model for that provider, e.g. "BAAI/bge-small-en-v1.5".
        embedding_api_key: Key for the "fireworks" provider; empty otherwise.
        storage_backend: "local" (files under `storage_dir`) or "s3" (any
            S3-compatible bucket, set with the `S3_*` variables).
        public_web_url: Address of the web app, for links in notices.
        s3_bucket: Bucket that holds uploaded files when `storage_backend` is
            "s3", e.g. "drc-files". Not used by the "local" backend.
        s3_endpoint_url: Address of an S3-compatible service other than AWS,
            e.g. "https://<account>.r2.cloudflarestorage.com"; empty for AWS.
        s3_region: Bucket region, e.g. "ap-southeast-2"; empty for the default.
        s3_access_key_id: Access key; empty lets boto3 find credentials itself
            (environment, shared config file or an instance role).
        s3_secret_access_key: Secret for `s3_access_key_id`. Never logged.
        s3_url_expires_s: How long a file link given to the browser works, in
            seconds, e.g. 3600.
        run_rate_limit_per_hour: Most review runs one visitor may start per hour.
        cors_origins: Browser origins allowed to call the API.
        repo_root: The repository root, for rules/ and samples/.
        app_env: "development" (default) or "production". Production refuses
            to start without `secret_key` and with `auth_required` off.
        auth_required: True (default): every endpoint except the public ones
            needs a session, and a person sees only the workspaces they belong
            to. False is the open mode the tests use: no session needed, ids
            are the only key, and file links are not signed.
        secret_key: Server secret that signs file links. Empty in development
            means a random one is kept in `apps/api/.data/secret_key`. Never logged.
        file_url_expires_s: How long a signed link to a local file works, in
            seconds, e.g. 3600.
        vision_reading: True (default): a page with no text layer (scanned or
            flattened) is sent to the vision model in tiles, which reads its
            title block, gridlines, callouts, tags, drawing lists and
            schedules, when a model key is set and the workspace allows it.
            False turns it off for the whole server; such pages are then read
            by OCR only.
        vision_model: Model id for those requests, e.g. "claude-haiku-5-5";
            empty uses `llm_model`.
    """

    database_url: str
    storage_dir: Path
    public_api_url: str
    llm_base_url: str
    llm_api_key: str
    llm_model: str
    llm_max_concurrency: int
    run_rate_limit_per_hour: int
    cors_origins: list[str] = field(default_factory=list)
    repo_root: Path = REPO_ROOT
    llm_provider: str = "openai"
    embedding_provider: str = "local"
    embedding_model: str = "BAAI/bge-small-en-v1.5"
    embedding_api_key: str = ""
    storage_backend: str = "local"
    public_web_url: str = "http://localhost:3000"
    s3_bucket: str = ""
    s3_endpoint_url: str = ""
    s3_region: str = ""
    s3_access_key_id: str = ""
    s3_secret_access_key: str = ""
    s3_url_expires_s: int = 3600
    app_env: str = "development"
    auth_required: bool = True
    secret_key: str = field(default="", repr=False)
    file_url_expires_s: int = 3600
    vision_reading: bool = True
    vision_model: str = ""

    @property
    def is_production(self) -> bool:
        """Whether `APP_ENV` is "production"."""
        return self.app_env == "production"

    @property
    def llm_enabled(self) -> bool:
        """Whether a model key is set; False means the API runs in offline mode."""
        if self.llm_provider == "anthropic":
            return bool(
                self.llm_api_key
                or os.environ.get("ANTHROPIC_API_KEY")
                or os.environ.get("ANTHROPIC_AUTH_TOKEN")
            )
        return bool(self.llm_api_key)

    @property
    def rules_dir(self) -> Path:
        """Folder holding the built-in rule lists."""
        return self.repo_root / "rules"

    @property
    def samples_dir(self) -> Path:
        """Folder holding the made-up sample drawing sets."""
        return self.repo_root / "samples"


def load_env_file(path: Path) -> list[str]:
    """Copy `NAME=value` lines from a .env file into the environment.

    Blank lines and `#` comments are skipped, an `export ` prefix and matching
    quotes around a value are removed, and variables already set in the
    environment are left alone. Nothing is logged (the file holds secrets).

    Args:
        path: The file to read, e.g. `apps/api/.env`.

    Returns:
        The names of the variables it set, in file order. Empty when the file
        does not exist or sets nothing new.
    """
    if not path.is_file():
        return []
    loaded = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, value = line.removeprefix("export ").split("=", 1)
        name, value = name.strip(), value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if name and name not in os.environ:
            os.environ[name] = value
            loaded.append(name)
    return loaded


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the settings, reading `.env` and the environment on the first call only."""
    if os.environ.get("DRC_DOTENV", "1") != "0":
        load_env_file(API_DIR / ".env")
    data_dir = API_DIR / ".data"
    return Settings(
        database_url=_env("DATABASE_URL", f"sqlite:///{data_dir / 'drc.db'}"),
        storage_dir=Path(_env("STORAGE_DIR", str(data_dir / "files"))),
        public_api_url=_env("PUBLIC_API_URL", "http://localhost:8000"),
        llm_base_url=_env("LLM_BASE_URL", "https://api.fireworks.ai/inference/v1"),
        llm_api_key=_env("LLM_API_KEY", ""),
        llm_model=_env("LLM_MODEL", "auto"),
        llm_max_concurrency=int(_env("LLM_MAX_CONCURRENCY", "8")),
        run_rate_limit_per_hour=int(_env("RUN_RATE_LIMIT_PER_HOUR", "20")),
        cors_origins=_env("CORS_ORIGINS", "http://localhost:3000,http://127.0.0.1:3000").split(","),
        llm_provider=_provider(_env("LLM_PROVIDER", "openai")),
        embedding_provider=_env("EMBEDDING_PROVIDER", "local").strip().lower(),
        embedding_model=_env("EMBEDDING_MODEL", "BAAI/bge-small-en-v1.5"),
        embedding_api_key=_env("EMBEDDING_API_KEY", ""),
        storage_backend=_env("STORAGE_BACKEND", "local").strip().lower(),
        public_web_url=_env("PUBLIC_WEB_URL", "http://localhost:3000").rstrip("/"),
        s3_bucket=_env("S3_BUCKET", "").strip(),
        s3_endpoint_url=_env("S3_ENDPOINT_URL", "").strip(),
        s3_region=_env("S3_REGION", "").strip(),
        s3_access_key_id=_env("S3_ACCESS_KEY_ID", "").strip(),
        s3_secret_access_key=_env("S3_SECRET_ACCESS_KEY", "").strip(),
        s3_url_expires_s=int(_env("S3_URL_EXPIRES_S", "3600")),
        app_env=_env("APP_ENV", "development").strip().lower(),
        auth_required=_flag(_env("AUTH_REQUIRED", "1")),
        secret_key=_env("SECRET_KEY", "").strip(),
        file_url_expires_s=max(1, int(_env("FILE_URL_EXPIRES_S", "3600"))),
        vision_reading=_flag(_env("VISION_READING", "1")),
        vision_model=_env("VISION_MODEL", "").strip(),
    )


def _flag(value: str) -> bool:
    # "0", "false", "no" and "off" turn a setting off; anything else leaves it on.
    return value.strip().lower() not in ("0", "false", "no", "off")


def _provider(value: str) -> str:
    provider = value.strip().lower()
    if provider not in ("openai", "anthropic"):
        raise ValueError(f'LLM_PROVIDER must be "openai" or "anthropic", not {value!r}.')
    return provider
