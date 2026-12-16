"""FastAPI application for Crosspin AI.

Start it from `apps/api` with:

    uv run uvicorn main:app --reload --port 8000

On start-up it validates every agent configuration file (and refuses to start
if one is invalid, R13.2), checks the storage and account settings (in
production it refuses to start without `SECRET_KEY`), brings the database up
to date, and starts the worker that processes company documents
(`company.worker`); it stops the worker on shutdown.

Every endpoint except a few public ones (`auth.access.PUBLIC_ENDPOINTS`)
needs a session; see the `auth` package.
"""

from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

import apidocs
import storage
from agents.config import load_agent_configs
from auth import signing
from company.worker import worker
from config import get_settings
from db import init_db
from knowledge.embeddings import embedding_status, warm_up
from routers import (
    agents,
    alignments,
    auth,
    company,
    company_graph,
    company_reviews,
    dashboard,
    demo,
    documents,
    files,
    findings,
    inspectors,
    knowledge,
    lessons,
    measurements,
    meta,
    notices,
    projects,
    rules,
    runs,
    sheets,
    workspaces,
)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Check the agent definitions and settings, and update the database, before serving."""
    load_agent_configs()  # raises AgentConfigError naming the agent and the problem
    storage.backend()  # raises ValueError naming the storage variable to fix
    signing.check_configuration()  # raises ValueError naming the account variable to fix
    init_db()
    # Load the embedding model in the background so the first upload or search
    # does not wait for it; tests use the keyless "hash" provider and skip this.
    if get_settings().embedding_provider != "hash":
        warm_up(background=True)
    # Company documents are processed in the background, two at a time; any a
    # restart interrupted are marked failed ("Try again") and waiting ones re-queued.
    await worker.start()
    try:
        yield
    finally:
        await worker.stop()


app = FastAPI(
    title="Crosspin AI API",
    version="0.1.0",
    lifespan=lifespan,
    description=meta.API_DESCRIPTION,
    openapi_tags=meta.API_TAGS,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=get_settings().cors_origins,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],  # Starlette lists the asked-for headers, Authorization included
    # Readable by the web app: the CSV's file name, and how long to wait after a 429.
    expose_headers=["Content-Disposition", "Retry-After"],
)

# `demo` comes before `projects` so POST /projects/demo is not read as a project id.
for module in (
    auth,
    demo,
    projects,
    files,
    documents,
    sheets,
    alignments,
    measurements,
    findings,
    rules,
    company,
    company_graph,
    company_reviews,
    inspectors,
    agents,
    runs,
    notices,
    workspaces,
    dashboard,
    knowledge,
    lessons,
    meta,
):
    app.include_router(module.router)

# /docs and /openapi.json take summaries and descriptions from the docstrings.
apidocs.install(app)

# Uvicorn's access log prints full addresses; file links carry a signature.
signing.hide_signatures_in_logs()


@app.get("/health", tags=["meta"])
def health() -> dict:
    """Report that the API is up and what it runs on: model, database, files, embeddings."""
    settings = get_settings()
    embeddings = embedding_status()
    return {
        "status": "ok",
        "llm": "configured" if settings.llm_enabled else "offline",
        "provider": settings.llm_provider,
        "model": settings.llm_model,
        "database": "postgresql" if settings.database_url.startswith("postgresql") else "sqlite",
        "storage": settings.storage_backend,
        # `fallback` is true when the configured embedding provider could not
        # load and keyless word-hash vectors are used instead.
        "embeddings": {
            "provider": embeddings.provider,
            "model": embeddings.model,
            "fallback": embeddings.fallback,
        },
    }
