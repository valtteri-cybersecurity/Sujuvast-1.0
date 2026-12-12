"""Organization provisioning and the own memberships on real PostgreSQL
(SEC-V1-04, P3).

The services run with the real application account and its real grants. The
founder comes only from the SecurityContext. A real step-up proof is issued by
the repository (as the owner of the test database) and consumed by the service.
The key hook is a recording one. Every address, name and token is synthetic.
"""

import dataclasses
import inspect
from datetime import datetime
from datetime import timedelta
from datetime import timezone
from uuid import uuid4

import psycopg
import pytest

from carelog.database import postgres_permissions
from carelog.database.repositories.insert_step_up_proof import insert_step_up_proof
from carelog.security.lifecycle_gates import ProvisioningGate
from carelog.security.lifecycle_policy import DEVELOPMENT_LIFECYCLE_POLICY
from carelog.security.step_up import hash_step_up_token
from carelog.security.tokens import generate_token
from carelog.services import platform_provisioning
from carelog.services.authorization import CommitUnknownError
from carelog.services.authorization import DevelopmentPrincipal
from carelog.services.exceptions import InputValidationError
from carelog.services.exceptions import OrganizationAccessDeniedError
from carelog.services.exceptions import OrganizationKeyPreparationError
from carelog.services.exceptions import PlatformAccessDeniedError
from carelog.services.exceptions import ProvisioningConflictError
from carelog.services.exceptions import ProvisioningQuotaError
from carelog.services.exceptions import StepUpRequiredError
from carelog.services.organizations import list_own_memberships
from carelog.services.platform_provisioning import provision_organization
from tests.postgres_helpers import insert_active_identity
from tests.test_organization_authorization import make_context
from tests.test_postgres_permissions import app_database
from tests.test_postgres_permissions import get_table_owner

PROVISION_PURPOSE = "organization-provision"


class RecordingHook:
    def __init__(self, error=None):
        self.organizations = []
        self.error = error

    def prepare(self, organization_id):
        if self.error is not None:
            raise self.error
        self.organizations.append(organization_id)


@pytest.fixture
def world(app_database):
    cursor, app_user, connect_as_app = app_database
    postgres_permissions.grant_app_permissions(cursor, app_user, get_table_owner(cursor))

    founder = insert_active_identity(cursor, "founder@example.com", False)
    stranger = insert_active_identity(cursor, "stranger@example.com", False)

    # Only the founder holds the platform permission.
    cursor.execute(
        "INSERT INTO platform_permissions (user_id, permission, sequence, operator_reference) "
        "VALUES (%s, 'organization-provisioning', 1, 'TEST-1')",
        (founder["user_id"],),
    )

    return {
        "cursor": cursor,
        "connect": connect_as_app,
        "founder": founder,
        "stranger": stranger,
        "context": make_context(cursor, founder["user_id"]),
        "gate": ProvisioningGate(),
        "hook": RecordingHook(),
    }


def make_proof(world, identity=None, context=None, purpose=PROVISION_PURPOSE):
    # A real proof row for the session of the context. Returns the token.
    if identity is None:
        identity = world["founder"]
    if context is None:
        context = world["context"]
    token = generate_token()
    proof_id = insert_step_up_proof(
        world["cursor"],
        identity["user_id"],
        context.session_id,
        purpose,
        hash_step_up_token(token),
        identity["credential_id"],
        identity["credential_version"],
        300,
        3,
    )
    assert proof_id is not None
    return token


def provision(world, token, name="Synthetic Care", request_key=None, **changes):
    if request_key is None:
        request_key = uuid4()
    arguments = {
        "context": world["context"],
        "name": name,
        "industry": "home_assistance",
        "request_key": request_key,
        "step_up_token": token,
        "gate": world["gate"],
        "key_hook": world["hook"],
        "connect": world["connect"],
    }
    arguments.update(changes)
    return provision_organization(**arguments)


def scalar(cursor, statement, values=()):
    cursor.execute(statement, values)
    return cursor.fetchone()[0]


# HAPPY PATH AND REPLAY


def test_the_founder_gets_an_organization_and_an_admin_membership_together(world):
    token = make_proof(world)

    result = provision(world, token)

    cursor = world["cursor"]
    assert result.replayed is False
    assert scalar(cursor, "SELECT name FROM organizations WHERE id = %s", (result.organization_id,)) == "Synthetic Care"
    cursor.execute(
        "SELECT user_id, role, is_active FROM organization_memberships WHERE organization_id = %s",
        (result.organization_id,),
    )
    assert cursor.fetchall() == [(world["founder"]["user_id"], "admin", True)]
    assert scalar(cursor, "SELECT COUNT(*) FROM organization_provisioning_requests") == 1
    assert scalar(cursor, "SELECT COUNT(*) FROM step_up_proof_consumptions") == 1
    assert world["hook"].organizations == [result.organization_id]


def test_the_own_memberships_list_the_new_organization(world):
    token = make_proof(world)
    result = provision(world, token)

    listed = list_own_memberships(world["context"], world["connect"])

    assert listed == [
        {
            "id": result.organization_id,
            "name": "Synthetic Care",
            "industry": "home_assistance",
            "role": "admin",
        }
    ]


def test_a_replay_returns_the_stored_organization_and_calls_the_hook_again(world):
    key = uuid4()
    first = provision(world, make_proof(world), request_key=key)

    # A replay needs no proof and writes nothing.
    second = provision(world, None, request_key=key)

    cursor = world["cursor"]
    assert second.organization_id == first.organization_id
    assert second.replayed is True
    assert scalar(cursor, "SELECT COUNT(*) FROM organizations") == 1
    assert scalar(cursor, "SELECT COUNT(*) FROM step_up_proof_consumptions") == 1
    assert world["hook"].organizations == [first.organization_id, first.organization_id]


def test_a_request_key_with_another_request_is_refused(world):
    key = uuid4()
    provision(world, make_proof(world), request_key=key)

    with pytest.raises(ProvisioningConflictError):
        provision(world, make_proof(world), name="Another Name", request_key=key)

    assert scalar(world["cursor"], "SELECT COUNT(*) FROM organizations") == 1
    # The proof of the refused request was rolled back with it.
    assert scalar(world["cursor"], "SELECT COUNT(*) FROM step_up_proof_consumptions") == 1


# REFUSALS


def test_an_identity_without_the_permission_is_refused_and_writes_nothing(world):
    context = make_context(world["cursor"], world["stranger"]["user_id"])
    token = make_proof(world, identity=world["stranger"], context=context)

    with pytest.raises(PlatformAccessDeniedError):
        provision(world, token, context=context)

    cursor = world["cursor"]
    assert scalar(cursor, "SELECT COUNT(*) FROM organizations") == 0
    assert scalar(cursor, "SELECT COUNT(*) FROM step_up_proof_consumptions") == 0
    assert world["hook"].organizations == []


def test_a_revoked_permission_is_refused(world):
    cursor = world["cursor"]
    permission_id = scalar(cursor, "SELECT id FROM platform_permissions")
    cursor.execute(
        "INSERT INTO platform_permission_revocations (permission_id, operator_reference) "
        "VALUES (%s, 'TEST-2')",
        (permission_id,),
    )

    with pytest.raises(PlatformAccessDeniedError):
        provision(world, make_proof(world))

    assert scalar(cursor, "SELECT COUNT(*) FROM organizations") == 0


def test_a_revoked_session_is_refused(world):
    cursor = world["cursor"]
    token = make_proof(world)
    cursor.execute(
        "INSERT INTO session_revocations (session_id) VALUES (%s)",
        (world["context"].session_id,),
    )

    with pytest.raises(PlatformAccessDeniedError):
        provision(world, token)

    assert scalar(cursor, "SELECT COUNT(*) FROM organizations") == 0


def test_a_context_that_has_expired_is_refused_before_the_database(world):
    expired = make_context(
        world["cursor"],
        world["founder"]["user_id"],
        expires_at=datetime.now(timezone.utc) - timedelta(minutes=1),
    )

    with pytest.raises(PlatformAccessDeniedError):
        provision(world, make_proof(world, context=expired), context=expired)

    assert scalar(world["cursor"], "SELECT COUNT(*) FROM organizations") == 0


@pytest.mark.parametrize("token", [None, "", "not-a-token", 5])
def test_a_missing_or_malformed_proof_is_refused(world, token):
    with pytest.raises(StepUpRequiredError):
        provision(world, token)

    assert scalar(world["cursor"], "SELECT COUNT(*) FROM organizations") == 0


def test_a_proof_of_another_purpose_is_refused(world):
    token = make_proof(world, purpose="mfa-change")

    with pytest.raises(StepUpRequiredError):
        provision(world, token)

    assert scalar(world["cursor"], "SELECT COUNT(*) FROM organizations") == 0
    assert scalar(world["cursor"], "SELECT COUNT(*) FROM step_up_proof_consumptions") == 0


def test_a_proof_works_once(world):
    token = make_proof(world)
    provision(world, token)

    with pytest.raises(StepUpRequiredError):
        provision(world, token)

    assert scalar(world["cursor"], "SELECT COUNT(*) FROM organizations") == 1


def test_the_quota_is_enforced_and_the_proof_stays_unspent(world):
    policy = dataclasses.replace(DEVELOPMENT_LIFECYCLE_POLICY, provisioning_quota=1)
    gate = ProvisioningGate(lifecycle_policy=policy)
    provision(world, make_proof(world), gate=gate)
    second_token = make_proof(world)

    with pytest.raises(ProvisioningQuotaError):
        provision(world, second_token, gate=gate)

    cursor = world["cursor"]
    assert scalar(cursor, "SELECT COUNT(*) FROM organizations") == 1
    # The proof of the refused request was rolled back with it.
    assert scalar(cursor, "SELECT COUNT(*) FROM step_up_proof_consumptions") == 1
    assert world["hook"].organizations != []


@pytest.mark.parametrize("request_key", [None, "", "not-a-uuid", 5])
def test_a_bad_request_key_is_refused(world, request_key):
    # None would be replaced by a new key in the helper, so it is set directly.
    with pytest.raises(InputValidationError):
        provision_organization(
            world["context"],
            "Synthetic Care",
            "home_assistance",
            request_key,
            make_proof(world),
            world["gate"],
            world["hook"],
            world["connect"],
        )


@pytest.mark.parametrize("industry", ["", "unknown", None])
def test_a_bad_industry_is_refused(world, industry):
    with pytest.raises(InputValidationError):
        provision(world, make_proof(world), industry=industry)


def test_only_a_security_context_can_found_an_organization(world):
    with pytest.raises(ValueError):
        provision(world, make_proof(world), context=object())
    with pytest.raises(ValueError):
        provision(world, make_proof(world), context=world["founder"]["user_id"])
    with pytest.raises(ValueError):
        provision(world, make_proof(world), context=DevelopmentPrincipal(1))

    assert scalar(world["cursor"], "SELECT COUNT(*) FROM organizations") == 0


def test_the_service_has_no_parameter_that_names_a_user():
    parameters = inspect.signature(provision_organization).parameters

    assert list(parameters) == [
        "context",
        "name",
        "industry",
        "request_key",
        "step_up_token",
        "gate",
        "key_hook",
        "connect",
    ]


# THE KEY HOOK AND AN UNKNOWN COMMIT


def test_a_failing_hook_keeps_the_organization_and_a_replay_repeats_the_hook(world):
    key = uuid4()
    failing = RecordingHook(error=RuntimeError("synthetic hook failure"))
    token = make_proof(world)

    with pytest.raises(OrganizationKeyPreparationError):
        provision(world, token, request_key=key, key_hook=failing)

    cursor = world["cursor"]
    assert scalar(cursor, "SELECT COUNT(*) FROM organizations") == 1
    replay = provision(world, None, request_key=key)
    assert replay.replayed is True
    assert world["hook"].organizations == [replay.organization_id]


class CommitFailingConnection:
    def __init__(self, connection):
        self.connection = connection

    def cursor(self):
        return self.connection.cursor()

    def rollback(self):
        self.connection.rollback()

    def commit(self):
        raise psycopg.OperationalError("synthetic commit failure")

    def close(self):
        self.connection.close()


def test_an_unknown_commit_is_not_retried_and_does_not_call_the_hook(world):
    token = make_proof(world)
    calls = []

    def connect():
        calls.append(1)
        return CommitFailingConnection(world["connect"]())

    with pytest.raises(CommitUnknownError):
        provision(world, token, connect=connect)

    assert len(calls) == 1
    assert world["hook"].organizations == []


# THE OWN MEMBERSHIPS


def test_the_own_memberships_hide_inactive_ones_and_other_users(world):
    cursor = world["cursor"]
    organizations = {}
    for name in ("Visible", "Closed", "Left", "Other"):
        cursor.execute(
            "INSERT INTO organizations (name, industry) VALUES (%s, 'cleaning') RETURNING id",
            (name,),
        )
        organizations[name] = cursor.fetchone()[0]
    founder_id = world["founder"]["user_id"]
    stranger_id = world["stranger"]["user_id"]
    rows = [
        ("Visible", founder_id, "worker"),
        ("Closed", founder_id, "admin"),
        ("Left", founder_id, "admin"),
        ("Other", stranger_id, "admin"),
    ]
    for name, user_id, role in rows:
        cursor.execute(
            "INSERT INTO organization_memberships (organization_id, user_id, role) "
            "VALUES (%s, %s, %s)",
            (organizations[name], user_id, role),
        )
    cursor.execute(
        "UPDATE organizations SET is_active = FALSE WHERE id = %s", (organizations["Closed"],)
    )
    cursor.execute(
        "UPDATE organization_memberships SET is_active = FALSE "
        "WHERE organization_id = %s AND user_id = %s",
        (organizations["Left"], founder_id),
    )

    listed = list_own_memberships(world["context"], world["connect"])

    assert listed == [
        {
            "id": organizations["Visible"],
            "name": "Visible",
            "industry": "cleaning",
            "role": "worker",
        }
    ]


def test_the_own_memberships_need_a_current_session(world):
    world["cursor"].execute(
        "INSERT INTO session_revocations (session_id) VALUES (%s)",
        (world["context"].session_id,),
    )

    with pytest.raises(OrganizationAccessDeniedError):
        list_own_memberships(world["context"], world["connect"])


def test_the_own_memberships_accept_only_a_security_context(world):
    with pytest.raises(ValueError):
        list_own_memberships(object(), world["connect"])
    with pytest.raises(ValueError):
        list_own_memberships(DevelopmentPrincipal(1), world["connect"])


def test_the_provisioning_module_has_no_user_id_input():
    source = inspect.getsource(platform_provisioning)

    assert "first_admin_user_id" not in source
