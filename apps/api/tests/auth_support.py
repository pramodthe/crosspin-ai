"""Test support for accounts: turn `AUTH_REQUIRED` back on, sign people up, walk routes.

`tests/__init__.py` turns accounts off for the rest of the suite; the
fixtures here turn them on for one test and off again afterwards.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

import config

PASSWORD = "correct horse battery"


@pytest.fixture
def auth_on(monkeypatch) -> Iterator[None]:
    """Run one test with `AUTH_REQUIRED=1`."""
    monkeypatch.setenv("AUTH_REQUIRED", "1")
    config.get_settings.cache_clear()
    yield
    monkeypatch.undo()
    config.get_settings.cache_clear()


@pytest.fixture
def client(engine, auth_on) -> Iterator[TestClient]:
    """A TestClient on the test database, with accounts on."""
    from main import app

    with TestClient(app) as c:
        yield c


def bearer(token: str) -> dict[str, str]:
    """Return the header that carries a session token."""
    return {"Authorization": f"Bearer {token}"}


def signup(client: TestClient, email: str, name: str = "Sam Drafter") -> dict:
    """Sign up and return the response body: token, user and workspace."""
    response = client.post(
        "/auth/signup", json={"email": email, "password": PASSWORD, "name": name}
    )
    assert response.status_code == 200, response.text
    return response.json()


def api_routes(routes: list) -> Iterator[APIRoute]:
    """Yield every endpoint of the app, looking inside included routers."""
    for route in routes:
        included = getattr(route, "original_router", None)  # FastAPI keeps an included router whole
        if included is not None:
            yield from api_routes(included.routes)
        elif isinstance(route, APIRoute):
            yield route


def dependency_calls(route: APIRoute) -> set:
    """Return every function the route depends on, at any depth."""
    calls, todo = set(), list(route.dependant.dependencies)
    while todo:
        dependant = todo.pop()
        if dependant.call is not None:
            calls.add(dependant.call)
        todo.extend(dependant.dependencies)
    return calls
