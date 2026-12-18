"""Organizations (SEC-V1-02).

get_organization() is a protected read: a member reads the name, the industry
and the active flag of the organization it acts in. The industry selects
features and terminology only; it never changes a security rule.

The other functions are OPERATOR functions of the platform: creating an
organization with its first admin, adding an EXISTING account to an
organization, and activating or deactivating an organization. They take no
OrganizationAccess, because no organization admin may do them: an admin of one
organization must not reach the accounts or the data of another one. They are
not part of the API and must not be exposed without a platform authorization
layer, which a later phase adds.

Concurrency. Changes of one organization lock its row (lock_organization).
Deactivating an organization writes the fence of every membership in the same
transaction, so no protected write of its members that started on the active
state can commit after the deactivation (SEC-18).
"""

from psycopg import errors

from carelog.database.postgres_connection import get_postgres_connection
from carelog.database.postgres_migrations.v022_organizations import INDUSTRIES
from carelog.database.postgres_migrations.v022_organizations import (
    MAX_ORGANIZATION_NAME_LENGTH,
)
from carelog.database.repositories.bump_account_fence import bump_account_fence
from carelog.database.repositories.bump_organization_fences import (
    bump_organization_fences,
)
from carelog.database.repositories.insert_membership import insert_membership
from carelog.database.repositories.insert_organization import insert_organization
from carelog.database.repositories.lock_organization import lock_organization
from carelog.database.repositories.select_organization import select_organization
from carelog.database.repositories.select_session_is_current import (
    select_session_is_current,
)
from carelog.database.repositories.select_user_account import select_user_account
from carelog.database.repositories.select_user_memberships import (
    select_user_memberships,
)
from carelog.database.repositories.update_organization_active import (
    update_organization_active,
)
from carelog.services.authorization import ALLOWED_ROLES
from carelog.services.authorization import authorize_read
from carelog.services.authorization import context_has_expired
from carelog.services.authorization import require_security_context
from carelog.services.authorization import run_protected_transaction
from carelog.services.authorization import validate_access
from carelog.services.exceptions import InputValidationError
from carelog.services.exceptions import InvalidTargetUserError
from carelog.services.exceptions import OrganizationAccessDeniedError
from carelog.services.text_validation import reject_null_character

MEMBERSHIPS_DENIED = "Organization access denied"


def validate_organization_name(name: object) -> str:
    if not isinstance(name, str):
        raise InputValidationError("Organization name must be a string")

    reject_null_character(name, "Organization name")
    name = name.strip()

    if not name:
        raise InputValidationError("Organization name cannot be empty")

    if len(name) > MAX_ORGANIZATION_NAME_LENGTH:
        raise InputValidationError("Organization name is too long")

    return name


def validate_industry(industry: object) -> str:
    if industry not in INDUSTRIES:
        raise InputValidationError("Industry is not allowed")

    return industry


def validate_organization_id(organization_id: object) -> int:
    if type(organization_id) is not int or organization_id <= 0:
        raise InputValidationError("Organization ID must be a positive integer")

    return organization_id


def validate_member_role(role: object) -> str:
    if role not in ALLOWED_ROLES:
        raise InputValidationError("Role is not allowed")

    return role


def validate_member_user_id(user_id: object) -> int:
    if type(user_id) is not int or user_id <= 0:
        raise InputValidationError("User ID must be a positive integer")

    return user_id


def get_organization(access) -> dict:
    """The organization the caller acts in (protected read)."""
    validate_access(access)

    connection = None
    cursor = None

    try:
        connection = get_postgres_connection()
        cursor = connection.cursor()

        actor = authorize_read(cursor, access)

        return select_organization(cursor, actor["organization_id"])

    finally:
        if cursor is not None:
            cursor.close()

        if connection is not None:
            connection.close()


def list_own_memberships(context: object, connect: object = None) -> list[dict]:
    """The active memberships of the authenticated user (protected read).

    The user and the session come ONLY from the SecurityContext of the
    validated session, never from a request, so a person sees only their own
    memberships. Each item has the organization id, its name, its industry and
    the role of the user in it. Inactive memberships and inactive
    organizations are not listed, and nothing about other members is read. The
    account and the session are checked again in the transaction, so a session
    that was revoked a moment ago sees nothing.
    """
    context = require_security_context(context)
    if connect is None:
        connect = get_postgres_connection

    if context_has_expired(context):
        raise OrganizationAccessDeniedError(MEMBERSHIPS_DENIED)

    def work(cursor):
        if not select_session_is_current(cursor, context.user_id, context.session_id):
            raise OrganizationAccessDeniedError(MEMBERSHIPS_DENIED)
        return select_user_memberships(cursor, context.user_id)

    return run_protected_transaction(connect, work)


def create_organization(name: str, industry: str, first_admin_user_id: int) -> int:
    """Operator: create an organization with an existing active first admin."""
    name = validate_organization_name(name)
    industry = validate_industry(industry)
    first_admin_user_id = validate_member_user_id(first_admin_user_id)

    def work(cursor):
        # The account fence is written first, so the account cannot be
        # deactivated while the organization is created (a deactivation writes
        # the same fence). The application has no privilege to lock the
        # account row itself. The state is read after the fence.
        if not bump_account_fence(cursor, first_admin_user_id):
            raise InvalidTargetUserError("The first admin must be an active user")

        user = select_user_account(cursor, first_admin_user_id)

        if user is None or not user["is_active"]:
            raise InvalidTargetUserError("The first admin must be an active user")

        organization_id = insert_organization(cursor, name, industry)
        insert_membership(cursor, organization_id, first_admin_user_id, "admin")
        return organization_id

    return _run_operator_transaction(work)


def add_existing_member(organization_id: int, user_id: int, role: str) -> int:
    """Operator: give an existing active account a membership."""
    organization_id = validate_organization_id(organization_id)
    user_id = validate_member_user_id(user_id)
    role = validate_member_role(role)

    def work(cursor):
        if lock_organization(cursor, organization_id) is None:
            raise InputValidationError("Organization not found")

        # The account fence is written after the organization row (design 5.1)
        # and before the state is read, so the account cannot be deactivated
        # while the membership is added. The application has no privilege to
        # lock the account row itself.
        if not bump_account_fence(cursor, user_id):
            raise InvalidTargetUserError("The member must be an active user")

        user = select_user_account(cursor, user_id)

        if user is None or not user["is_active"]:
            raise InvalidTargetUserError("The member must be an active user")

        try:
            return insert_membership(cursor, organization_id, user_id, role)
        except errors.UniqueViolation:
            raise InputValidationError("The user is already a member") from None

    return _run_operator_transaction(work)


def set_organization_active(organization_id: int, is_active: bool) -> bool:
    """Operator: activate or deactivate an organization. False if unknown.

    Open invitations (SEC-V1-04): nothing is written to them here, on purpose.
    An invitation is checked when it is used: the redemption, the activation
    completion and the acceptance lock this organization row and their
    statements require an active organization, so while the organization is
    inactive no invitation of it can be redeemed, completed or accepted. The
    invitations stay in the list of the admins, and they work again if the
    organization is activated before they expire. Revoking them here would
    make a short pause irreversible and would add a write that the rows
    cannot use. An admin or an operator can still revoke an invitation.
    """
    organization_id = validate_organization_id(organization_id)

    if type(is_active) is not bool:
        raise InputValidationError("Active flag must be true or false")

    def work(cursor):
        if lock_organization(cursor, organization_id) is None:
            return False

        # The fences of every member in the same transaction (SEC-18)
        bump_organization_fences(cursor, organization_id)
        return update_organization_active(cursor, organization_id, is_active)

    return _run_operator_transaction(work)


def _run_operator_transaction(work):
    # One transaction with bounded retries of a definite rollback
    return run_protected_transaction(get_postgres_connection, work)
