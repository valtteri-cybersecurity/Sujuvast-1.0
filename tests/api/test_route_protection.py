from contextlib import asynccontextmanager

import pytest
from fastapi import APIRouter, Depends, FastAPI
from fastapi.testclient import TestClient

from carelog.api.dependencies import get_current_access
from carelog.api.dependencies import get_security_context
from carelog.api.main import app
from carelog.api.route_protection import PUBLIC_ROUTES
from carelog.api.route_protection import UnprotectedRoutesError
from carelog.api.route_protection import find_unprotected_routes
from carelog.api.route_protection import require_protected_routes


def make_test_app():
    return FastAPI()


def test_application_has_no_unprotected_route():
    assert find_unprotected_routes(app) == []


def test_application_starts_its_check_without_error():
    require_protected_routes(app)


def test_unlisted_route_without_protection_is_found():
    test_app = make_test_app()

    @test_app.get("/open")
    def open_route():
        return {}

    assert find_unprotected_routes(test_app) == [("GET", "/open")]


def test_every_unprotected_method_is_found():
    test_app = make_test_app()

    @test_app.post("/open")
    def post_route():
        return {}

    @test_app.delete("/open")
    def delete_route():
        return {}

    found = find_unprotected_routes(test_app)

    assert ("POST", "/open") in found
    assert ("DELETE", "/open") in found


def test_route_with_current_access_is_protected():
    test_app = make_test_app()

    @test_app.get("/closed")
    def closed_route(access=Depends(get_current_access)):
        return {}

    assert find_unprotected_routes(test_app) == []


def test_route_with_security_context_is_protected():
    test_app = make_test_app()

    @test_app.get("/closed")
    def closed_route(context=Depends(get_security_context)):
        return {}

    assert find_unprotected_routes(test_app) == []


def test_protection_in_a_nested_dependency_counts():
    test_app = make_test_app()

    def inner(access=Depends(get_current_access)):
        return access

    def outer(value=Depends(inner)):
        return value

    @test_app.get("/closed")
    def closed_route(value=Depends(outer)):
        return {}

    assert find_unprotected_routes(test_app) == []


def test_router_level_dependency_counts():
    test_app = make_test_app()
    router = APIRouter(dependencies=[Depends(get_security_context)])

    @router.get("/closed")
    def closed_route():
        return {}

    test_app.include_router(router)

    assert find_unprotected_routes(test_app) == []


def test_another_dependency_does_not_protect_a_route():
    test_app = make_test_app()

    def helper():
        return 1

    @test_app.get("/open")
    def open_route(value=Depends(helper)):
        return {}

    assert find_unprotected_routes(test_app) == [("GET", "/open")]


def test_dependency_override_does_not_hide_a_missing_protection():
    test_app = make_test_app()

    def fake_access():
        return None

    test_app.dependency_overrides[get_current_access] = fake_access

    @test_app.get("/open")
    def open_route():
        return {}

    assert find_unprotected_routes(test_app) == [("GET", "/open")]


def test_dependency_override_does_not_remove_a_declared_protection():
    test_app = make_test_app()

    def fake_access():
        return None

    test_app.dependency_overrides[get_current_access] = fake_access

    @test_app.get("/closed")
    def closed_route(access=Depends(get_current_access)):
        return {}

    assert find_unprotected_routes(test_app) == []


def test_listed_public_route_is_allowed():
    test_app = make_test_app()

    @test_app.get("/health")
    def health():
        return {}

    assert find_unprotected_routes(test_app) == []


def test_public_route_is_allowed_only_for_the_listed_method():
    test_app = make_test_app()

    @test_app.post("/health")
    def health():
        return {}

    assert find_unprotected_routes(test_app) == [("POST", "/health")]


def test_mounted_application_is_not_protected():
    test_app = make_test_app()
    test_app.mount("/static", FastAPI())

    assert find_unprotected_routes(test_app) == [("*", "/static")]


def test_require_protected_routes_raises_for_an_unlisted_route():
    test_app = make_test_app()

    @test_app.get("/open")
    def open_route():
        return {}

    with pytest.raises(UnprotectedRoutesError) as exc:
        require_protected_routes(test_app)

    assert exc.value.routes == (("GET", "/open"),)
    assert "GET /open" in str(exc.value)


def test_unprotected_route_stops_the_start_of_an_application():
    test_app = make_test_app()

    @test_app.get("/open")
    def open_route():
        return {}

    @asynccontextmanager
    async def lifespan(application):
        require_protected_routes(application)
        yield

    test_app.router.lifespan_context = lifespan

    with pytest.raises(UnprotectedRoutesError):
        with TestClient(test_app):
            pass


def test_public_routes_are_a_small_explicit_list():
    for method, path in PUBLIC_ROUTES:
        assert method in ("GET", "POST")
        assert path.startswith("/")
        assert "{" not in path
    assert len(PUBLIC_ROUTES) <= 12
