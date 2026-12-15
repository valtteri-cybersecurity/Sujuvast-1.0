"""Run only on a dedicated, externally pinned two-tenant synthetic baseline."""

import os
from datetime import UTC, timedelta

from carelog.database.dsql_transaction import run_transaction
from carelog.database.repositories.bump_account_fence import bump_account_fence
from carelog.database.repositories.bump_session_account_fence import bump_session_account_fence
from carelog.database.repositories.bump_session_user_fences import bump_session_user_fences
from carelog.database.repositories.insert_session import insert_session
from carelog.database.repositories.revoke_session_by_digest import revoke_session_by_digest
from carelog.database.repositories.select_authorization_state import select_authorization_state
from carelog.database.repositories.select_session_state import select_session_state
from carelog.database.repositories.update_membership import update_membership
from carelog.security.session_service import SessionDescriptor
from carelog.services import authorization, clients


def require(condition):
    if not condition:
        raise ValueError("Synthetic isolation proof failed")


def load_pair(cursor, marker):
    # No externally supplied primary keys. Never load customer attributes
    # until both the cardinality and the approved markers have been proved.
    for table in ("users", "organizations", "organization_memberships", "clients"):
        cursor.execute("SELECT count(*) FROM public." + table)
        require(cursor.fetchall() == [(2,)])
    pair = []
    for suffix in ("a", "b"):
        label = "dsql-probe-" + marker + "-" + suffix
        cursor.execute(
            """
            SELECT u.id, o.id, c.id FROM public.users u
            JOIN public.organization_memberships m ON m.user_id = u.id
            JOIN public.organizations o ON o.id = m.organization_id
            JOIN public.clients c ON c.organization_id = o.id
            WHERE u.email = %s AND u.display_name = %s AND u.is_active
              AND m.is_active AND m.role = 'admin' AND o.is_active AND o.name = %s
              AND c.created_by_user_id = u.id AND c.archived_at IS NULL
              AND c.profile_type = 'person' AND c.first_name = 'Synthetic'
              AND c.last_name = %s AND c.phone IS NULL AND c.email IS NULL
              AND c.street_address IS NULL AND c.city IS NULL AND c.postal_code IS NULL
            """,
            (label + "@example.invalid", label, label, label),
        )
        rows = cursor.fetchall()
        require(len(rows) == 1)
        for value in rows[0]:
            require(type(value) is int and value > 0)
        pair.append(rows[0])
    for left, right in zip(*pair):
        require(left != right)
    return pair


def access_for(user, organization):
    return authorization.OrganizationAccess(
        authorization.DevelopmentPrincipal(user), organization
    )


def denied(operation, *args):
    try:
        operation(*args)
    except authorization.OrganizationAccessDeniedError:
        return
    raise ValueError("Expected organization access denial")


def check_boundaries(connection, marker):
    try:
        with connection.cursor() as cursor:
            pair = load_pair(cursor, marker)
            changes = {"first_name": "Control"}
            for own, other in (pair, reversed(pair)):
                user, org, client = own
                access = access_for(user, org)
                foreign = access_for(user, other[1])
                read = clients._read_authorized_client
                write = clients._update_authorized_client
                require(read(cursor, access, client)["first_name"] == "Synthetic")
                require(read(cursor, access, other[2]) is None)
                require(write(cursor, access, other[2], changes) is False)
                denied(read, cursor, foreign, other[2])
                denied(write, cursor, foreign, other[2], changes)
                require(write(cursor, access, client, changes) is True)
                require(read(cursor, access, client)["first_name"] == "Control")
    finally:
        connection.rollback()
    with connection.cursor() as cursor:
        require(load_pair(cursor, marker) == pair)
    connection.rollback()
    return pair


def create_session(connect, user):
    # This digest has no corresponding bearer token. Only synthetic history
    # is written. Losing an acknowledgement must not mint another session.
    digest = os.urandom(32)

    def authorize(cursor):
        require(bump_account_fence(cursor, user))
        cursor.execute(
            """SELECT max(a.auth_generation), pg_catalog.clock_timestamp() AT TIME ZONE 'UTC'
               FROM public.account_auth_state a JOIN public.users u ON a.user_id = u.id
               WHERE a.user_id = %s AND u.is_active""", (user,),
        )
        generation, now = cursor.fetchone()
        require(type(generation) is int and generation > 0)
        return generation, now

    def issue(cursor, context):
        generation, now = context
        session_id = insert_session(
            cursor, user, digest, generation, "aal1", now + timedelta(minutes=5)
        )
        require(type(session_id) is int and session_id > 0)
        return session_id

    return digest, run_transaction(connect, authorize, issue)


def stage_revocation(cursor, user, digest, session_id):
    require(bump_session_account_fence(cursor, digest))
    require(bump_session_user_fences(cursor, digest) == 1)
    state = select_session_state(cursor, digest)
    require(state["user_id"] == user and state["id"] == session_id)
    require(state["revoked_at"] is None and state["user_is_active"] is True)
    require(state["auth_generation"] == state["current_generation"])
    require(state["expires_at"] > state["database_now"])
    require(revoke_session_by_digest(cursor, digest))


def check_race(reader, writer, tenant, revoke_first, expect_conflict, session=None):
    """Race session revocation or membership deactivation against a protected write."""
    require(reader is not writer and not reader.autocommit and not writer.autocommit)
    user, org, client = tenant
    access = access_for(user, org)
    before = "Synthetic"
    after = "Session"
    if session is None:
        before = "Session"
        after = "Membership"
        if revoke_first:
            before = "Synthetic"

    def change(cursor):
        if session is None:
            require(update_membership(cursor, org, user, "admin", False))
        else:
            stage_revocation(cursor, user, *session)

    with reader.cursor() as business, writer.cursor() as security:
        require(clients._read_authorized_client(business, access, client)["first_name"] == before)
        authorization.authorize_write(business, access)
        if session is not None:
            # Exercise the actual freshness predicate. A descriptor is
            # never passed to OrganizationAccess as a trusted principal.
            current = select_session_state(security, session[0])
            require(current["user_id"] == user and current["id"] == session[1])
            descriptor = SessionDescriptor(
                current["id"], user, current["auth_generation"], current["assurance_level"],
                current["expires_at"].replace(tzinfo=UTC),
            )
            state = select_authorization_state(business, org, user, session[1])
            require(authorization._session_is_current(descriptor, state))
            require(state["session_id"] == session[1] and state["session_revoked"] is False)
            require(state["session_generation"] == state["current_generation"])
            require(state["session_not_expired"] is True)
        require(clients._update_authorized_client(business, access, client, {"first_name": after}))
        change(security)
        if revoke_first:
            writer.commit()
            expect_conflict(reader)
        else:
            reader.commit()
            expect_conflict(writer)
            change(security)
            writer.commit()
            before = after
        business.execute(
            "SELECT first_name FROM public.clients WHERE organization_id = %s AND id = %s",
            (org, client),
        )
        require(business.fetchall() == [(before,)])
        if session is None:
            denied(authorization.authorize_write, business, access)
            denied(authorization.authorize_read, business, access)
        else:
            state = select_authorization_state(business, org, user, session[1])
            require(state["session_id"] == session[1] and state["session_revoked"] is True)
            require(not authorization._session_is_current(descriptor, state))
            require(select_session_state(security, session[0])["revoked_at"] is not None)
        reader.rollback()
        writer.rollback()
