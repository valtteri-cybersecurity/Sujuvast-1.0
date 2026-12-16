"""Disposable PostgreSQL integration of operator grants, envelope and Alias API.

No mock repository or mock encryption is used. This requires the Codex test
server and intentionally does not register candidate migrations globally.
"""

import psycopg
import pytest

from carelog.api.main import app
from carelog.database import profile_alias_permissions_candidate
from carelog.database.postgres_migrations import alias_storage_candidate
from carelog.database.postgres_migrations import profile_grants_candidate
from carelog.database.postgres_migrations import v026_customer_profile_type
from carelog.security import envelope
from carelog.security.operator_commands import OperatorCommands
from carelog.services import alias_clients
from carelog.services import profile_gate
from tests.postgres_helpers import insert_membership
from tests.postgres_helpers import insert_organization
from tests.postgres_helpers import insert_test_users
from tests.test_alias_runtime_builder import make_provider
from tests.test_auth_runtime_roles import runtime_roles


def test_real_alias_api_with_operator_grants_and_encrypted_storage(
    migrated_cursor, connect_to_test_postgres, runtime_roles, monkeypatch,
    api_client, as_user
):
    monkeypatch.setenv("CARELOG_RUNTIME_MODE", "test")
    monkeypatch.setenv("CARELOG_CUSTOMER_PROFILE_POLICY", "development")
    monkeypatch.setattr(envelope, "ORGANIZATION_SEALING_ENABLED", True)

    cursor = migrated_cursor
    v026_customer_profile_type.upgrade(cursor)
    alias_storage_candidate.upgrade(cursor)
    profile_grants_candidate.upgrade(cursor)
    alias_storage_candidate.validate(cursor)
    profile_grants_candidate.validate(cursor)

    users = insert_test_users(cursor)
    organization_id = users.organization_id
    admin_id = users["admin"]
    other_id = insert_organization(cursor, "Other synthetic organization")
    insert_membership(cursor, other_id, admin_id, "admin")
    database = cursor.connection.info.dbname
    owner, create_role = runtime_roles
    operator_role, operator_connect = create_role("operator")
    app_role, app_connect = create_role("auth")
    profile_alias_permissions_candidate.apply(cursor, app_role, operator_role)
    profile_alias_permissions_candidate.validate(cursor, app_role, operator_role)

    with app_connect() as app_connection:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            app_connection.execute(
                "INSERT INTO organization_profile_grants "
                "(organization_id, profile_type, generation, operator_reference) "
                "VALUES (%s, 'alias', 1, 'FORBIDDEN')",
                (organization_id,),
            )

    def connect():
        return connect_to_test_postgres(database=database)

    monkeypatch.setattr(alias_clients, "get_postgres_connection", connect)
    monkeypatch.setattr(profile_gate, "get_postgres_connection", connect)
    provider = make_provider()
    commands = OperatorCommands(
        operator_connect, key_provider=provider, scope_id=bytes(range(1, 17))
    )
    assert commands.provision_alias_lookup_key("PROFILE-TEST", organization_id).exit_code == 0
    assert commands.grant_alias_profile("PROFILE-TEST", organization_id).exit_code == 0

    configuration = alias_clients.build_database_alias_runtime_configuration(
        provider, bytes(range(1, 17))
    )
    app.state.alias_runtime_configuration = configuration
    try:
        with as_user(admin_id, organization_id):
            created = api_client.post(
                "/api/v1/alias-clients", json={"nickname": "Synthetic Hilma"}
            )
            assert created.status_code == 201
            client_id = created.json()["id"]
            found = api_client.get("/api/v1/alias-clients/" + str(client_id))
            assert found.status_code == 200
            assert found.json()["nickname"] == "Synthetic Hilma"
            changed = api_client.patch(
                "/api/v1/alias-clients/" + str(client_id),
                json={"nickname": "Synthetic Aino"},
            )
            assert changed.status_code == 204
            archived = api_client.post(
                "/api/v1/alias-clients/" + str(client_id) + "/archive"
            )
            assert archived.status_code == 204

        cursor.execute(
            "SELECT nickname_payload, first_name, last_name FROM clients WHERE id = %s",
            (client_id,),
        )
        payload, first_name, last_name = cursor.fetchone()
        assert b"Synthetic Hilma" not in bytes(payload)
        assert b"Synthetic Aino" not in bytes(payload)
        assert first_name is None and last_name is None

        with as_user(admin_id, other_id):
            denied = api_client.get("/api/v1/alias-clients/" + str(client_id))
            assert denied.status_code == 403
        assert commands.revoke_alias_profile("PROFILE-TEST", organization_id).exit_code == 0
        with as_user(admin_id, organization_id):
            revoked = api_client.get("/api/v1/alias-clients/" + str(client_id))
            assert revoked.status_code == 403

        assert commands.grant_alias_profile("PROFILE-TEST", other_id).exit_code == 0
        with as_user(admin_id, other_id):
            missing_key = api_client.post(
                "/api/v1/alias-clients", json={"nickname": "Synthetic Other"}
            )
            assert missing_key.status_code == 503
    finally:
        app.state._state.pop("alias_runtime_configuration", None)
