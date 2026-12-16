"""Trusted Alias runtime wiring without a database or synthetic repository."""

import secrets

import pytest
from fastapi import FastAPI
from starlette.requests import Request

from carelog.api.v1.routers.alias_clients import get_alias_components
from carelog.security.alias_nickname_protection import EnvelopeNicknameProtector
from carelog.security.dev_key_provider import DevKeyProvider
from carelog.security.dev_keyring import DevKey
from carelog.security.dev_keyring import DevKeyring
from carelog.security.errors import KeyUnavailableError
from carelog.security.key_management import KEY_PURPOSE_ALIAS_LOOKUP_DIGEST
from carelog.security.key_management import KEY_PURPOSE_BUSINESS_FIELD
from carelog.services.alias_clients import AliasRuntimeConfiguration
from carelog.services.alias_clients import build_alias_components
from carelog.services.alias_protection import UnavailableAliasClientStore
from carelog.services.alias_protection import UnavailableNicknameProtector
from carelog.services.alias_store import PostgresAliasClientStore
from carelog.services.profile_gate import load_organization_profile_policy
from carelog.services.profile_runtime import build_available_alias_profile_resolver
from carelog.profiles.policies import OrganizationProfilePolicy
from carelog.profiles.profile_types import CustomerOperation
from carelog.profiles.profile_types import ProfileType
from carelog.services.profile_gate import resolve_profile
from carelog.services.exceptions import CustomerProfileRefusedError


def load_missing_key(organization_id):
    return None


def make_provider():
    keys = (
        DevKey(
            key_purpose=KEY_PURPOSE_ALIAS_LOOKUP_DIGEST,
            kek_id="alias-lookup-kek",
            kek_version=1,
            key_bytes=secrets.token_bytes(32),
        ),
        DevKey(
            key_purpose=KEY_PURPOSE_BUSINESS_FIELD,
            kek_id="business-kek",
            kek_version=1,
            key_bytes=secrets.token_bytes(32),
        ),
    )
    return DevKeyProvider(keyring=DevKeyring(environment="test", keys=keys))


def test_trusted_runtime_builds_real_protector_and_repository(monkeypatch):
    monkeypatch.setenv("CARELOG_RUNTIME_MODE", "test")
    monkeypatch.setenv("CARELOG_CUSTOMER_PROFILE_POLICY", "development")
    configuration = AliasRuntimeConfiguration(
        resolver=build_available_alias_profile_resolver(),
        organization_policy=load_organization_profile_policy,
        key_provider=make_provider(),
        scope_id=bytes(range(1, 17)),
        load_stored_key=load_missing_key,
    )

    components = build_alias_components(configuration)

    assert type(components.protector) is EnvelopeNicknameProtector
    assert type(components.store) is PostgresAliasClientStore
    assert components.resolver is configuration.resolver
    granted = OrganizationProfilePolicy(
        organization_id=1, allowed_profiles=frozenset({ProfileType.ALIAS})
    )
    assert resolve_profile(
        components.resolver, granted, ProfileType.ALIAS, 1, CustomerOperation.READ
    ).profile_type is ProfileType.ALIAS
    with pytest.raises(CustomerProfileRefusedError):
        resolve_profile(
            components.resolver, load_organization_profile_policy(1),
            ProfileType.ALIAS, 1, CustomerOperation.READ,
        )
    with pytest.raises(KeyUnavailableError):
        components.protector.protect(
            organization_id=1,
            client_id=1,
            revision=1,
            nickname="Hilma",
            key_text="hilma",
        )

    app = FastAPI()
    app.state.alias_runtime_configuration = configuration
    request = Request({"type": "http", "app": app})
    from_request = get_alias_components(request)
    assert type(from_request.protector) is EnvelopeNicknameProtector
    assert type(from_request.store) is PostgresAliasClientStore


def test_missing_runtime_configuration_keeps_the_api_closed(monkeypatch):
    monkeypatch.setenv("CARELOG_RUNTIME_MODE", "test")
    monkeypatch.setenv("CARELOG_CUSTOMER_PROFILE_POLICY", "development")
    app = FastAPI()
    request = Request({"type": "http", "app": app})

    components = get_alias_components(request)

    assert type(components.protector) is UnavailableNicknameProtector
    assert type(components.store) is UnavailableAliasClientStore


def test_missing_database_profile_guard_is_a_profile_refusal(monkeypatch):
    from carelog.services.alias_clients import _resolve
    from carelog.services.alias_clients import build_database_alias_runtime_configuration

    class MissingGuardCursor:
        def execute(self, query, parameters):
            assert "organization_profile_guards" in query
            assert parameters == (23,)

        def fetchone(self):
            return None

    monkeypatch.setenv("CARELOG_RUNTIME_MODE", "test")
    configuration = build_database_alias_runtime_configuration(make_provider(), bytes(range(1, 17)))
    components = build_alias_components(configuration)
    with pytest.raises(CustomerProfileRefusedError):
        _resolve(MissingGuardCursor(), components, 23, CustomerOperation.READ)


def test_real_store_cannot_bypass_guard_by_wrapping_the_policy(monkeypatch):
    from dataclasses import replace
    from carelog.services import alias_clients
    from carelog.services.exceptions import AliasStorageUnavailableError

    def wrapped_policy(organization_id):
        raise AssertionError("policy callback must never run")

    def unexpected_work(cursor):
        raise AssertionError("unguarded work must never run")

    monkeypatch.setenv("CARELOG_RUNTIME_MODE", "test")
    config = alias_clients.build_database_alias_runtime_configuration(make_provider(), bytes(range(1, 17)))
    components = build_alias_components(replace(config, organization_policy=wrapped_policy))
    with pytest.raises(AliasStorageUnavailableError):
        alias_clients._read_alias(components, unexpected_work)
    with pytest.raises(AliasStorageUnavailableError):
        alias_clients._resolve(None, components, 1, CustomerOperation.CREATE)
