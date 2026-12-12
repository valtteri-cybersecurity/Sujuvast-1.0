from carelog.database.postgres_connection import get_postgres_connection
from carelog.database.repositories.bump_account_fence import bump_account_fence
from carelog.database.repositories.bump_auth_generation import bump_auth_generation
from carelog.database.repositories.bump_user_authorization_fences import (
    bump_user_authorization_fences,
)
from carelog.database.repositories.count_other_active_organization_admins import (
    count_other_active_organization_admins,
)
from carelog.database.repositories.lock_organization import lock_organization
from carelog.database.repositories.select_organization_member import (
    select_organization_member,
)
from carelog.database.repositories.select_organization_members import (
    select_organization_members,
)
from carelog.database.repositories.update_membership import update_membership
from carelog.services.authorization import authorize_read
from carelog.services.authorization import authorize_write
from carelog.services.authorization import run_protected_transaction
from carelog.services.authorization import validate_access
from carelog.services.exceptions import (
    AdminRequiredError,
    InputValidationError,
    LastActiveAdminError,
    SelfDeactivationError,
)
from carelog.services.account_validation import validate_text
from carelog.services.user_validation import (
    ALLOWED_ROLES,
    is_admin,
)

# User administration of ONE organization (SEC-V1-02). This module does not
# authenticate anyone: users.id is the permanent, organization independent
# account identifier, and the caller gives an OrganizationAccess
# (carelog/services/authorization.py).
#
# - Only an admin OF THE ORGANIZATION manages users, and only the members of
#   that organization: an account of another organization is never listed,
#   read or changed. The role is the role of the membership.
# - An admin cannot create an account (SEC-V1-04): an account is created by
#   an invitation and its activation. The email and the name are account data
#   shared by every organization of the user, so an admin cannot change them
#   either. Only the role of a membership can be changed here.
# - A role change or a deactivation changes the membership and its fence in
#   the same transaction, so a protected write of the member that is still
#   running commits first or is refused (SEC-18). A role change also writes
#   the account fence of the user first and gets a new generation, so its
#   sessions stop validating. A deactivation ends the membership only: it
#   never changes the identity, the other memberships or the sessions.
# - Changes of one organization's memberships are serialized by the
#   organization row (lock_organization), so the last active admin of an
#   organization cannot be removed, also by concurrent requests. There is no
#   lock across organizations.


# The only change of a member that an admin may make. The email and the name
# belong to the identity and are not editable here.
ALLOWED_FIELDS = ("role",)


def validate_role(role: str) -> str:

    if not isinstance(role, str):
        raise InputValidationError("Role must be a string")

    if role not in ALLOWED_ROLES:
        raise InputValidationError("Role is not allowed")

    return role


def validate_target_user_id(user_id: int) -> None:

    if type(user_id) is not int:
        raise InputValidationError("User ID must be an integer")

    if user_id <= 0:
        raise InputValidationError("User ID must be positive")


def require_organization_admin(cursor, access) -> dict:

    # An admin of the organization, checked twice: a read check first, so
    # that a non-member never writes the organization row, then the lock of
    # the organization and the write authorization with its fence. A member
    # who was just demoted or deactivated cannot finish a change.

    actor = authorize_read(cursor, access)

    if not is_admin(actor):
        raise AdminRequiredError("Only an admin can manage users")

    lock_organization(cursor, access.organization_id)

    actor = authorize_write(cursor, access)

    if not is_admin(actor):
        raise AdminRequiredError("Only an admin can manage users")

    return actor


def check_another_active_admin(cursor, organization_id: int, member: dict) -> None:

    # Called before member stops being an active admin of the organization.
    # The caller holds the organization lock.

    if member["role"] != "admin" or not member["is_active"]:
        return

    if count_other_active_organization_admins(cursor, organization_id, member["id"]) == 0:
        raise LastActiveAdminError("The last active admin cannot be removed")


def public_member(member: dict) -> dict:

    return {
        "id": member["id"],
        "email": member["email"],
        "display_name": member["display_name"],
        "role": member["role"],
        "is_active": member["is_active"],
    }


def validate_user_changes(changes: dict) -> dict:

    if not isinstance(changes, dict):
        raise InputValidationError("Changes must be a dictionary")

    if not changes:
        raise InputValidationError("No fields to update")

    validated = {}

    for field, value in changes.items():

        if field not in ALLOWED_FIELDS:
            raise InputValidationError("Field cannot be updated")

        # None is rejected by the validator: the role is required.

        validated[field] = validate_role(value)

    return validated


def get_users(
    access,
    role: str | None = None,
    is_active: bool | None = None
) -> list[dict]:

    # Only an admin may list the members of the organization.

    validate_access(access)

    if role is not None:
        role = validate_role(role)

    if is_active is not None and type(is_active) is not bool:
        raise InputValidationError("Active filter must be true or false")

    connection = None
    cursor = None

    try:
        connection = get_postgres_connection()
        cursor = connection.cursor()

        actor = authorize_read(cursor, access)

        if not is_admin(actor):
            raise AdminRequiredError("Only an admin can list users")

        return select_organization_members(
            cursor, actor["organization_id"], role, is_active
        )

    finally:
        if cursor is not None:
            cursor.close()

        if connection is not None:
            connection.close()


def get_user(access, user_id: int) -> dict | None:

    # An admin may read the members of the organization, a worker only
    # their own account. None means that the account is not a member or may
    # not be read, so ids of other organizations cannot be found out.

    validate_access(access)
    validate_target_user_id(user_id)

    connection = None
    cursor = None

    try:
        connection = get_postgres_connection()
        cursor = connection.cursor()

        actor = authorize_read(cursor, access)

        if not is_admin(actor) and actor["id"] != user_id:
            return None

        member = select_organization_member(cursor, actor["organization_id"], user_id)

        if member is None:
            return None

        return public_member(member)

    finally:
        if cursor is not None:
            cursor.close()

        if connection is not None:
            connection.close()


def update_user(access, user_id: int, changes: dict) -> bool:

    # Only an admin of the organization may change the role of its members,
    # also their own. Returns False if the user is not a member. The email,
    # the name and is_active cannot be changed here.

    validate_access(access)
    validate_target_user_id(user_id)
    changes = validate_user_changes(changes)

    def work(cursor):
        actor = require_organization_admin(cursor, access)
        organization_id = actor["organization_id"]

        member = select_organization_member(cursor, organization_id, user_id)

        if member is None:
            return False

        if "role" in changes and changes["role"] != member["role"]:
            if changes["role"] != "admin":
                check_another_active_admin(cursor, organization_id, member)

            # The account fence of the target first (SEC-V1-04), because this
            # change appends a generation, then the fences of every
            # membership of the user (SEC-18). A missing account fence row
            # fails closed: nothing is written.
            #
            # The lock order of this transaction is: the organization row,
            # the membership fence of the actor (the write authorization),
            # the account fence of the target, the membership fences of the
            # target. Only ONE account fence is written here (the target's),
            # so there is no second account fence to put in an order by user
            # id, and two role changes of the same target in different
            # organizations meet on the same account fence row first. If a
            # deadlock between other transactions is ever detected anyway
            # (SQLSTATE 40P01), run_protected_transaction ends this
            # transaction as a definite rollback and runs it again (bounded,
            # with backoff), so it never leaves a partial change.
            if not bump_account_fence(cursor, user_id):
                raise RuntimeError("The account fence is missing")

            bump_user_authorization_fences(cursor, user_id)

            update_membership(
                cursor,
                organization_id,
                user_id,
                changes["role"],
                member["membership_is_active"],
            )

            # A role change signs the account out everywhere, as before
            # SEC-V1-02: the new generation is appended in the same
            # transaction, so every older session stops validating.
            bump_auth_generation(cursor, user_id)

        return True

    return run_protected_transaction(get_postgres_connection, work)


def deactivate_user(access, user_id: int) -> bool:

    # Only an admin of the organization may deactivate its members, never
    # themselves. Returns False if the user is not a member. Deactivating an
    # inactive member succeeds without changing anything, so a request can
    # be repeated.
    #
    # The membership ends in this organization only (SEC-V1-04). The identity,
    # its other memberships and its sessions are not changed, even if this was
    # the last active membership: an organization admin cannot deactivate an
    # identity that is shared with other organizations. Visits, trips,
    # expenses, notes and audit columns are kept.

    validate_access(access)
    validate_target_user_id(user_id)

    def work(cursor):
        actor = require_organization_admin(cursor, access)
        organization_id = actor["organization_id"]

        if actor["id"] == user_id:
            raise SelfDeactivationError("You cannot deactivate your own account")

        member = select_organization_member(cursor, organization_id, user_id)

        if member is None:
            return False

        # The actor is another active admin, so this cannot fail now. It
        # keeps the rule if the check above is ever changed.
        check_another_active_admin(cursor, organization_id, member)

        if member["membership_is_active"]:
            # The fences of every membership of the user first (SEC-18),
            # in the same order as every other change of the user
            bump_user_authorization_fences(cursor, user_id)

            update_membership(cursor, organization_id, user_id, member["role"], False)

        return True

    return run_protected_transaction(get_postgres_connection, work)
