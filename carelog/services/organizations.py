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
from carelog.database.repositories.bump_organization_fences import (
    bump_organization_fences,
)
from carelog.database.repositories.insert_membership import insert_membership
from carelog.database.repositories.insert_organization import insert_organization
from carelog.database.repositories.lock_organization import lock_organization
from carelog.database.repositories.select_organization import select_organization
from carelog.database.repositories.select_user_account import select_user_account
from carelog.database.repositories.update_organization_active import (
    update_organization_active,
)
from carelog.services.authorization import ALLOWED_ROLES
from carelog.services.authorization import authorize_read
from carelog.services.authorization import run_protected_transaction
from carelog.services.authorization import validate_access
from carelog.services.exceptions import InputValidationError
from carelog.services.exceptions import InvalidTargetUserError
from carelog.services.text_validation import reject_null_character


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


def create_organization(name: str, industry: str, first_admin_user_id: int) -> int:
    """Operator: create an organization with an existing active first admin."""
    name = validate_organization_name(name)
    industry = validate_industry(industry)
    first_admin_user_id = validate_member_user_id(first_admin_user_id)

    def work(cursor):
        # The account row is locked, as in services/users.py
        user = select_user_account(cursor, first_admin_user_id, for_update=True)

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

        # The account row is locked, as in services/users.py, so the account
        # cannot be deactivated while the membership is added
        user = select_user_account(cursor, user_id, for_update=True)

        if user is None or not user["is_active"]:
            raise InvalidTargetUserError("The member must be an active user")

        try:
            return insert_membership(cursor, organization_id, user_id, role)
        except errors.UniqueViolation:
            raise InputValidationError("The user is already a member") from None

    return _run_operator_transaction(work)


def set_organization_active(organization_id: int, is_active: bool) -> bool:
    """Operator: activate or deactivate an organization. False if unknown."""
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
