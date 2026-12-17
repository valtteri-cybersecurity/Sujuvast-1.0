from psycopg import sql

from carelog.database import postgres_migrate
from carelog.database.postgres_migrations import activation_verifier_contract
from carelog.database.postgres_migrations import documented_invitation_sql
from carelog.database import profile_grant_permissions_candidate
from carelog.database.postgres_connection import get_postgres_connection


# The migration account creates and owns the CareLog tables.
MIGRATION_USER = "carelog_migrator"

# MINI-27A candidate contract. These constants are intentionally not merged
# into RUNTIME_CAPABILITIES or applied by install.sh yet.
PROFILE_GRANT_RUNTIME_PRIVILEGES = (
    profile_grant_permissions_candidate.RUNTIME_PRIVILEGES
)
PROFILE_GRANT_OPERATOR_PRIVILEGES = (
    profile_grant_permissions_candidate.OPERATOR_PRIVILEGES
)
PROFILE_GRANT_GUARD_OWNER_PRIVILEGES = (
    profile_grant_permissions_candidate.GUARD_OWNER_PRIVILEGES
)
PROFILE_GRANT_FUNCTION = profile_grant_permissions_candidate.GUARD_FUNCTION
PROFILE_GRANT_TABLES = profile_grant_permissions_candidate.TABLES

# Table privileges of the application account. Grant only what the
# repositories need. The user columns of v014 need no new privileges: a
# foreign key to users is checked with the rights of the table owner.
# The users and account_auth_state tables are not listed: they have only
# column privileges, below.
APP_TABLE_PRIVILEGES = {
    "clients": ("SELECT", "INSERT", "UPDATE"),
    "services": ("SELECT", "INSERT", "UPDATE"),
    "trips": ("SELECT", "INSERT", "UPDATE", "DELETE"),
    "visits": ("SELECT", "INSERT", "UPDATE"),
    "visit_notes": ("SELECT", "INSERT", "UPDATE"),
    "expenses": ("SELECT", "INSERT", "UPDATE"),
    "visit_trip_legs": ("SELECT", "INSERT", "DELETE"),
    # The history is written only by the trigger function of v013, which
    # runs with the rights of the migration account. The application may
    # only read it, so it cannot change or remove earlier versions.
    "visit_note_history": ("SELECT",),
}

# The application may read only these columns of users. Password
# verifiers are not in users: they are in password_credentials, which the
# application account cannot access.
APP_USERS_COLUMNS = ("id", "email", "display_name", "role", "is_active")

# The application has NO write privilege on users (SEC-V1-04). It cannot create
# an account (an account is created by an invitation and its activation,
# through the definer functions that the "activation" runtime capability
# below executes), it cannot change the email or the
# display name of an account (shared identity fields that an admin of one
# organization must not edit), and it cannot change is_active, lifecycle_state
# or role. Ending a membership no longer deactivates the identity: an account
# is activated only by carelog_definer.complete_account_activation (v024)
# and the "operator" capability, deactivated only by the "operator"
# capability, and the role that counts is the role of a membership, which the
# application changes in organization_memberships. It cannot delete users
# either. A row lock of a user (SELECT ... FOR UPDATE) needs a column UPDATE
# privilege, so the application locks the account fence row instead
# (bump_account_fence).
#
# All column privileges of the application account on users.
APP_USERS_PRIVILEGES = {
    "SELECT": APP_USERS_COLUMNS,
}

# The application account administers users for now, so it appends a new
# generation to account_auth_state in the same transaction as a user
# change. It may read and insert the two columns below. It has no UPDATE
# and no DELETE: a generation can never be lowered or removed. Of the other
# authentication tables it can only read the session columns of
# APP_SESSIONS_PRIVILEGES and APP_SESSION_REVOCATIONS_PRIVILEGES (SEC-V1-02).
APP_AUTH_STATE_PRIVILEGES = {
    "SELECT": ("user_id", "auth_generation"),
    "INSERT": ("user_id", "auth_generation"),
}

# Organizations (SEC-V1-02). The application creates an organization
# (bootstrap), reads it during authorization and changes only its active flag
# and security version. It cannot rename it or change its industry here.
APP_ORGANIZATIONS_PRIVILEGES = {
    "SELECT": ("id", "name", "industry", "is_active", "security_version"),
    "INSERT": ("name", "industry"),
    "UPDATE": ("is_active", "security_version", "updated_at"),
}

# Memberships (SEC-V1-02). The application administers the memberships of an
# organization and writes fence_version in every protected write
# (carelog/services/authorization.py). It cannot move a membership to another
# organization or user, and it cannot delete one.
APP_MEMBERSHIPS_PRIVILEGES = {
    "SELECT": (
        "id",
        "organization_id",
        "user_id",
        "role",
        "is_active",
        "security_version",
        "fence_version",
    ),
    "INSERT": ("organization_id", "user_id", "role", "is_active"),
    "UPDATE": ("role", "is_active", "security_version", "fence_version", "updated_at"),
}

# The session state that a protected write checks again in its own
# transaction (SEC-18): never the token digest or the assurance level.
APP_SESSIONS_PRIVILEGES = {
    "SELECT": ("id", "user_id", "auth_generation", "expires_at"),
}
APP_SESSION_REVOCATIONS_PRIVILEGES = {
    "SELECT": ("session_id",),
}

# The account lifecycle (SEC-V1-04). The application writes the fence of an
# account, issues, lists, supersedes and revokes the invitations of its
# organization, checks the platform permission and the step-up proof of its
# caller, and provisions organizations. It never reads a token digest of an
# invitation, a verifier or a seed, and it never updates or deletes a marker
# row. It reads the activation tables only to tell whether an invitation was
# completed (the status of an invitation and the "no completion" guard of a
# revocation).
APP_ACCOUNT_FENCES_PRIVILEGES = {
    "SELECT": ("user_id", "fence_version"),
    "UPDATE": ("fence_version",),
}
APP_INVITATIONS_PRIVILEGES = {
    "SELECT": (
        "id",
        "kind",
        "organization_id",
        "email",
        "email_key",
        "role",
        "invited_by_user_id",
        "operator_reference",
        "issued_at",
        "expires_at",
    ),
    "INSERT": (
        "kind",
        "organization_id",
        "email",
        "email_key",
        "role",
        "invited_by_user_id",
        "token_digest",
        "expires_at",
    ),
}
APP_INVITATION_REVOCATIONS_PRIVILEGES = {
    "SELECT": (
        "id",
        "invitation_id",
        "reason",
        "revoked_by_user_id",
        "operator_reference",
        "revoked_at",
    ),
    "INSERT": ("invitation_id", "reason", "revoked_by_user_id"),
}
APP_INVITATION_CONSUMPTIONS_PRIVILEGES = {
    "SELECT": ("invitation_id", "mode"),
}
APP_ACCOUNT_ACTIVATIONS_PRIVILEGES = {
    "SELECT": ("id", "invitation_id"),
}
APP_ACCOUNT_ACTIVATION_COMPLETIONS_PRIVILEGES = {
    "SELECT": ("activation_id",),
}
APP_PLATFORM_PERMISSIONS_PRIVILEGES = {
    "SELECT": ("id", "user_id", "permission", "sequence"),
}
APP_PLATFORM_PERMISSION_REVOCATIONS_PRIVILEGES = {
    "SELECT": ("permission_id",),
}
# The proof is read and consumed in the transaction of the protected write.
# RETURNING and ON CONFLICT of the consumption need SELECT on proof_id too.
APP_STEP_UP_PROOFS_PRIVILEGES = {
    "SELECT": (
        "id",
        "user_id",
        "session_id",
        "purpose",
        "proof_digest",
        "auth_generation",
        "credential_id",
        "credential_version",
        "issued_at",
        "expires_at",
    ),
}
APP_STEP_UP_PROOF_CONSUMPTIONS_PRIVILEGES = {
    "SELECT": ("proof_id",),
    "INSERT": ("proof_id",),
}
# The binding check of a step-up proof reads the id and the version of the
# credential, never the verifier.
APP_PASSWORD_CREDENTIALS_PRIVILEGES = {
    "SELECT": ("id", "version"),
}
APP_ORGANIZATION_PROVISIONING_REQUESTS_PRIVILEGES = {
    "SELECT": (
        "id",
        "requested_by_user_id",
        "request_key",
        "request_digest",
        "organization_id",
        "created_at",
    ),
    "INSERT": (
        "requested_by_user_id",
        "request_key",
        "request_digest",
        "organization_id",
    ),
}

# Tables where the application account has only column privileges:
# table -> privilege -> columns. Every other column and privilege is
# excessive. Granted by grant_app_permissions() and verified by
# check_app_permissions().
APP_COLUMN_PRIVILEGES = {
    "users": APP_USERS_PRIVILEGES,
    "account_auth_state": APP_AUTH_STATE_PRIVILEGES,
    "organizations": APP_ORGANIZATIONS_PRIVILEGES,
    "organization_memberships": APP_MEMBERSHIPS_PRIVILEGES,
    "sessions": APP_SESSIONS_PRIVILEGES,
    "session_revocations": APP_SESSION_REVOCATIONS_PRIVILEGES,
    "account_fences": APP_ACCOUNT_FENCES_PRIVILEGES,
    "invitations": APP_INVITATIONS_PRIVILEGES,
    "invitation_revocations": APP_INVITATION_REVOCATIONS_PRIVILEGES,
    "invitation_consumptions": APP_INVITATION_CONSUMPTIONS_PRIVILEGES,
    "account_activations": APP_ACCOUNT_ACTIVATIONS_PRIVILEGES,
    "account_activation_completions": APP_ACCOUNT_ACTIVATION_COMPLETIONS_PRIVILEGES,
    "platform_permissions": APP_PLATFORM_PERMISSIONS_PRIVILEGES,
    "platform_permission_revocations": APP_PLATFORM_PERMISSION_REVOCATIONS_PRIVILEGES,
    "step_up_proofs": APP_STEP_UP_PROOFS_PRIVILEGES,
    "step_up_proof_consumptions": APP_STEP_UP_PROOF_CONSUMPTIONS_PRIVILEGES,
    "password_credentials": APP_PASSWORD_CREDENTIALS_PRIVILEGES,
    "organization_provisioning_requests": APP_ORGANIZATION_PROVISIONING_REQUESTS_PRIVILEGES,
}

# All table privileges in PostgreSQL 16.
TABLE_PRIVILEGES = (
    "SELECT",
    "INSERT",
    "UPDATE",
    "DELETE",
    "TRUNCATE",
    "REFERENCES",
    "TRIGGER",
)

# Privileges that can also be granted for single columns.
COLUMN_PRIVILEGES = ("SELECT", "INSERT", "UPDATE", "REFERENCES")


def grant_app_permissions(cursor, app_user, owner_user):
    # sql.Identifier quotes the account names safely. The privilege and
    # table names are fixed values from this file.
    user = sql.Identifier(app_user)
    owner = sql.Identifier(owner_user)

    # Remove earlier privileges first, so that only the listed ones remain.
    # Revoking a table privilege also revokes its column privileges.
    cursor.execute(
        sql.SQL("REVOKE ALL ON ALL TABLES IN SCHEMA public FROM {}").format(user)
    )
    cursor.execute(
        sql.SQL("REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM {}").format(user)
    )

    # Default privileges are given automatically to tables and sequences
    # that owner_user creates later. The application gets no default
    # privileges. A REVOKE IN SCHEMA public does not remove a default that
    # was granted for all schemas, so both kinds are removed.
    default_privileges = [
        "ALTER DEFAULT PRIVILEGES FOR ROLE {} IN SCHEMA public "
        "REVOKE ALL ON TABLES FROM {}",
        "ALTER DEFAULT PRIVILEGES FOR ROLE {} IN SCHEMA public "
        "REVOKE ALL ON SEQUENCES FROM {}",
        "ALTER DEFAULT PRIVILEGES FOR ROLE {} REVOKE ALL ON TABLES FROM {}",
        "ALTER DEFAULT PRIVILEGES FOR ROLE {} REVOKE ALL ON SEQUENCES FROM {}",
    ]

    for query in default_privileges:
        cursor.execute(sql.SQL(query).format(owner, user))

    for table, privileges in APP_TABLE_PRIVILEGES.items():
        query = sql.SQL("GRANT " + ", ".join(privileges) + " ON TABLE {} TO {}")
        cursor.execute(query.format(sql.Identifier(table), user))

    # The column names come only from the fixed definitions above.
    for table, privileges in APP_COLUMN_PRIVILEGES.items():
        for privilege, columns in privileges.items():
            query = sql.SQL(
                "GRANT " + privilege + " (" + ", ".join(columns) + ") ON TABLE {} TO {}"
            )
            cursor.execute(query.format(sql.Identifier(table), user))


def check_app_view_permissions(cursor, app_user):
    # The application has no privileges on user-defined views. Include
    # other schemas and use relation IDs so search_path cannot hide a view.
    cursor.execute("""
        SELECT c.oid, n.nspname, c.relname
        FROM pg_class AS c
        JOIN pg_namespace AS n ON n.oid = c.relnamespace
        WHERE c.relkind IN ('v', 'm')
          AND left(n.nspname, 3) <> 'pg_'
          AND n.nspname <> 'information_schema'
        ORDER BY n.nspname, c.relname
    """)

    for view_id, schema, view in cursor.fetchall():
        for privilege in TABLE_PRIVILEGES:
            # PostgreSQL checks effective rights, including PUBLIC and
            # inherited grants. Column-only grants must also be rejected.
            cursor.execute(
                "SELECT has_table_privilege(%s, %s::oid, %s)",
                (app_user, view_id, privilege),
            )
            has_privilege = cursor.fetchone()[0]

            if not has_privilege and privilege in COLUMN_PRIVILEGES:
                cursor.execute(
                    "SELECT has_any_column_privilege(%s, %s::oid, %s)",
                    (app_user, view_id, privilege),
                )
                has_privilege = cursor.fetchone()[0]

            if has_privilege:
                raise RuntimeError(
                    f"Application account has excessive privilege: "
                    f"{privilege} on view {schema}.{view}. Manual review required"
                )


def check_app_table_columns(cursor, app_user, table):
    # Every column of the table must have exactly the privileges listed in
    # APP_COLUMN_PRIVILEGES. The privileges that are not listed (for
    # example UPDATE or REFERENCES) must be missing on every column.
    # has_column_privilege() is also true for a privilege on the whole
    # table, so a table-wide grant is found as well.
    allowed_privileges = APP_COLUMN_PRIVILEGES[table]

    # The system columns (xmin, ctid and the others, attnum < 0) are checked
    # too: a column privilege can be granted on them, and none is allowed.
    cursor.execute("""
        SELECT a.attname
        FROM pg_attribute AS a
        WHERE a.attrelid = %s::regclass
          AND NOT a.attisdropped
        ORDER BY a.attnum
    """, (table,))

    columns = []

    for row in cursor.fetchall():
        columns.append(row[0])

    for column in columns:
        for privilege in COLUMN_PRIVILEGES:
            allowed_columns = allowed_privileges.get(privilege, ())

            cursor.execute(
                "SELECT has_column_privilege(%s, %s, %s, %s)",
                (app_user, table, column, privilege),
            )
            has_privilege = cursor.fetchone()[0]

            if column in allowed_columns:
                if has_privilege:
                    continue

                if privilege == "SELECT":
                    raise RuntimeError(
                        f"Application account cannot read {table}.{column}"
                    )

                raise RuntimeError(
                    f"Application account is missing privilege: "
                    f"{privilege} on {table}.{column}"
                )

            if not has_privilege:
                continue

            if privilege == "SELECT":
                raise RuntimeError(
                    f"Application account can read {table}.{column}. "
                    "Manual review required"
                )

            raise RuntimeError(
                f"Application account has excessive privilege: "
                f"{privilege} on {table}.{column}. Manual review required"
            )


def check_app_system_columns(cursor, app_user, table, expected_privileges):
    # A column privilege on a system column (xmin, ctid and the others,
    # attnum < 0) is excessive unless the same privilege is allowed for the
    # whole table. Used for the tables that are not checked column by column.
    cursor.execute("""
        SELECT a.attname
        FROM pg_attribute AS a
        WHERE a.attrelid = %s::regclass
          AND a.attnum < 0
        ORDER BY a.attnum
    """, (table,))

    columns = []

    for row in cursor.fetchall():
        columns.append(row[0])

    for column in columns:
        for privilege in COLUMN_PRIVILEGES:
            if privilege in expected_privileges:
                continue

            cursor.execute(
                "SELECT has_column_privilege(%s, %s, %s, %s)",
                (app_user, table, column, privilege),
            )

            if cursor.fetchone()[0]:
                raise RuntimeError(
                    f"Application account has excessive privilege: "
                    f"{privilege} on {table}.{column}. Manual review required"
                )


def check_app_users_columns(cursor, app_user):
    # Every column of users must have exactly the listed privileges.
    check_app_table_columns(cursor, app_user, "users")


def check_app_permissions(cursor, app_user):
    # The application account must be an ordinary login account.
    cursor.execute("""
        SELECT rolsuper, rolcreatedb, rolcreaterole, rolreplication, rolbypassrls
        FROM pg_roles
        WHERE rolname = %s
    """, (app_user,))

    result = cursor.fetchone()

    if result is None:
        raise RuntimeError("Application account is missing")

    for value in result:
        if value:
            raise RuntimeError(
                "Application account has excessive role attributes. "
                "Manual review required"
            )

    # A member of another role also gets the privileges of that role.
    cursor.execute("""
        SELECT COUNT(*)
        FROM pg_auth_members AS m
        JOIN pg_roles AS r
          ON r.oid = m.member
        WHERE r.rolname = %s
    """, (app_user,))

    if cursor.fetchone()[0] != 0:
        raise RuntimeError(
            "Application account is a member of another role. "
            "Manual review required"
        )

    # The owner of a table, function, schema or database can always change
    # it. The owner of a trigger function could, for example, replace the
    # function that keeps created_by_user_id unchanged.
    cursor.execute("""
        SELECT
            (SELECT COUNT(*) FROM pg_class WHERE relowner = r.oid),
            (SELECT COUNT(*) FROM pg_proc WHERE proowner = r.oid),
            (SELECT COUNT(*) FROM pg_namespace WHERE nspowner = r.oid),
            (SELECT COUNT(*) FROM pg_database
             WHERE datname = current_database() AND datdba = r.oid)
        FROM pg_roles AS r
        WHERE r.rolname = %s
    """, (app_user,))

    for count in cursor.fetchone():
        if count != 0:
            raise RuntimeError(
                "Application account owns database objects. "
                "Manual review required"
            )

    # CREATE would allow new tables in the schema or new schemas.
    cursor.execute("""
        SELECT has_schema_privilege(%s, 'public', 'CREATE'),
               has_database_privilege(%s, current_database(), 'CREATE')
    """, (app_user, app_user))

    for value in cursor.fetchone():
        if value:
            raise RuntimeError(
                "Application account can create database objects. "
                "Manual review required"
            )

    # Default privileges of any account must not give the application
    # privileges on tables (r) or sequences (S) created later. Grants to
    # PUBLIC (grantee 0) reach every account, so they are checked too.
    # PostgreSQL gives PUBLIC no default privileges on tables or sequences,
    # so such a row is always an added grant. A row with no schema
    # (defaclnamespace 0) applies to all schemas.
    cursor.execute("""
        SELECT a.grantee, r.rolname, d.defaclnamespace, d.defaclobjtype,
               a.privilege_type
        FROM pg_default_acl AS d
        JOIN pg_roles AS r
          ON r.oid = d.defaclrole
        CROSS JOIN LATERAL aclexplode(d.defaclacl) AS a
        WHERE (a.grantee = (SELECT oid FROM pg_roles WHERE rolname = %s)
               OR a.grantee = 0)
          AND d.defaclobjtype IN ('r', 'S')
        ORDER BY a.grantee, r.rolname, d.defaclobjtype, a.privilege_type
    """, (app_user,))

    result = cursor.fetchone()

    if result is not None:
        grantee, owner, schema, object_type, privilege = result

        if grantee == 0:
            receiver = "PUBLIC"
        else:
            receiver = "Application account"

        if object_type == "r":
            objects = "tables"
        else:
            objects = "sequences"

        if schema == 0:
            scope = "in all schemas"
        else:
            scope = "in a schema"

        # The migration account cannot safely remove grants of other
        # accounts or grants to PUBLIC, so an administrator must do it.
        raise RuntimeError(
            f"{receiver} has default privilege {privilege} on new "
            f"{objects} of {owner} {scope}. An administrator must remove it "
            "with ALTER DEFAULT PRIVILEGES. Manual review required"
        )

    # Every table in the schema, including schema_migrations, must have
    # exactly the listed privileges.
    cursor.execute("""
        SELECT tablename
        FROM pg_tables
        WHERE schemaname = 'public'
        ORDER BY tablename
    """)

    tables = []

    for row in cursor.fetchall():
        tables.append(row[0])

    for table in tables:
        expected_privileges = APP_TABLE_PRIVILEGES.get(table, ())

        for privilege in TABLE_PRIVILEGES:
            cursor.execute(
                "SELECT has_table_privilege(%s, %s, %s)",
                (app_user, table, privilege)
            )
            table_privilege = cursor.fetchone()[0]

            # has_any_column_privilege() is also true for a privilege on
            # only one column.
            column_privilege = False

            if privilege in COLUMN_PRIVILEGES:
                cursor.execute(
                    "SELECT has_any_column_privilege(%s, %s, %s)",
                    (app_user, table, privilege)
                )
                column_privilege = cursor.fetchone()[0]

            if privilege in expected_privileges:
                if not table_privilege:
                    raise RuntimeError(
                        f"Application account is missing privilege: "
                        f"{privilege} on {table}"
                    )

            # users and account_auth_state are checked column by column
            # below.
            elif table in APP_COLUMN_PRIVILEGES and privilege == "SELECT":
                if table_privilege:
                    raise RuntimeError(
                        f"Application account can read every {table} column. "
                        "Manual review required"
                    )

            # A privilege on the whole table is excessive also for the
            # privileges that are allowed on some columns.
            elif (
                table in APP_COLUMN_PRIVILEGES
                and privilege in APP_COLUMN_PRIVILEGES[table]
            ):
                if table_privilege:
                    raise RuntimeError(
                        f"Application account has excessive privilege: "
                        f"{privilege} on {table}. Manual review required"
                    )

            elif table_privilege or column_privilege:
                raise RuntimeError(
                    f"Application account has excessive privilege: "
                    f"{privilege} on {table}. Manual review required"
                )

    for table in APP_COLUMN_PRIVILEGES:
        if table in tables:
            check_app_table_columns(cursor, app_user, table)

    # has_any_column_privilege() above sees only the user columns. The
    # system columns of the other tables are checked here.
    for table in tables:
        if table not in APP_COLUMN_PRIVILEGES:
            check_app_system_columns(
                cursor, app_user, table, APP_TABLE_PRIVILEGES.get(table, ())
            )

    check_app_view_permissions(cursor, app_user)

    # The application never executes a definer function of the activation
    # boundary and cannot use their schema (v024).
    check_definer_function_access(cursor, app_user, (), "Application account")
    check_other_definer_functions(cursor, app_user, "Application account")
    check_large_object_functions(cursor, app_user, "Application account")

    # Identity columns do not need sequence privileges. Changing a sequence
    # could break the id values of new rows.
    # The sequences come from pg_class (relkind 'S'), not from the view
    # pg_sequences, which Aurora DSQL does not provide: the same rows on
    # PostgreSQL, and one source for both engines (DSQL-LIVE-03R).
    cursor.execute(SEQUENCES_QUERY)

    sequences = []

    for row in cursor.fetchall():
        sequences.append(row[0])

    for sequence in sequences:
        cursor.execute(
            "SELECT has_sequence_privilege(%s, %s, 'USAGE, SELECT, UPDATE')",
            (app_user, sequence)
        )

        if cursor.fetchone()[0]:
            raise RuntimeError(
                f"Application account has privileges on sequence {sequence}. "
                "Manual review required"
            )


def apply_app_permissions(app_user, database=None, *, password):
    if not password:
        raise ValueError("A password for carelog_migrator is required")

    connection = None
    cursor = None

    try:
        # The migration account owns the tables, so it can grant and
        # revoke their privileges.
        connection = get_postgres_connection(
            database=database,
            user=MIGRATION_USER,
            password=password,
        )

        cursor = connection.cursor()
        grant_app_permissions(cursor, app_user, MIGRATION_USER)
        check_app_permissions(cursor, app_user)
        connection.commit()

    except Exception:
        if connection is not None:
            connection.rollback()

        raise

    finally:
        if cursor is not None:
            cursor.close()

        if connection is not None:
            connection.close()


# Runtime capabilities for the authentication accounts (SEC-13, SEC-14). A
# runtime account gets exactly one capability. Each capability lists the
# table privileges: table -> privilege -> columns. SELECT, INSERT and
# UPDATE are granted for the listed columns only, so a column added later
# is not exposed by default. DELETE is a table privilege and is given as
# True.
#
# Since migration 18 the generation ledger (account_auth_state), the session
# revocations and the token consumptions are append-only: no runtime
# account has UPDATE on them, and DELETE only where noted. So a runtime
# account cannot lower a generation, un-revoke a session or un-consume a
# token. The application account carelog_app gets only the column
# privileges of APP_AUTH_STATE_PRIVILEGES on account_auth_state.
ACCOUNT_AUTH_STATE_COLUMNS = (
    "id",
    "user_id",
    "auth_generation",
    "created_at",
)
PASSWORD_CREDENTIALS_COLUMNS = (
    "id",
    "user_id",
    "verifier",
    "verifier_format",
    "version",
    "created_at",
    "changed_at",
)
EXTERNAL_IDENTITIES_COLUMNS = (
    "id",
    "user_id",
    "issuer",
    "subject",
    "state",
    "verified_at",
    "version",
    "created_at",
    "updated_at",
)
SESSIONS_COLUMNS = (
    "id",
    "user_id",
    "token_digest",
    "auth_generation",
    "assurance_level",
    "created_at",
    "expires_at",
)
SESSION_REVOCATIONS_COLUMNS = ("id", "session_id", "revoked_at")
ONE_TIME_TOKENS_COLUMNS = (
    "id",
    "user_id",
    "purpose",
    "token_digest",
    "issued_at",
    "expires_at",
)
ONE_TIME_TOKEN_CONSUMPTIONS_COLUMNS = ("id", "token_id", "consumed_at")
ADMIN_GUARD_COLUMNS = ("id", "guard_version")
RATE_LIMIT_COUNTERS_COLUMNS = (
    "id",
    "bucket_id",
    "attempt_count",
    "expires_at",
    "created_at",
)
AUTH_CAPACITY_SLOTS_COLUMNS = (
    "id",
    "pool",
    "slot_number",
    "lease_id",
    "leased_at",
    "expires_at",
)

MFA_CHALLENGES_COLUMNS = (
    "id",
    "user_id",
    "purpose",
    "challenge_digest",
    "credential_id",
    "credential_version",
    "auth_generation",
    "issued_at",
    "expires_at",
)
MFA_CHALLENGE_CONSUMPTIONS_COLUMNS = ("id", "challenge_id", "consumed_at")
# The columns of an authenticator that hold no secret. The seed envelope
# (the wrapped key and the ciphertext) is read only by the "mfa" capability.
MFA_AUTHENTICATORS_PUBLIC_COLUMNS = (
    "id",
    "user_id",
    "kind",
    "version",
    "created_at",
    "enrollment_expires_at",
)
MFA_AUTHENTICATORS_COLUMNS = (
    "id",
    "user_id",
    "kind",
    "version",
    "aad_version",
    "dek_id",
    "provider_id",
    "kek_id",
    "kek_version",
    "wrapped_key",
    "payload",
    "created_at",
    "enrollment_expires_at",
)
MFA_AUTHENTICATORS_INSERT_COLUMNS = (
    "id",
    "user_id",
    "kind",
    "aad_version",
    "dek_id",
    "provider_id",
    "kek_id",
    "kek_version",
    "wrapped_key",
    "payload",
    "created_at",
    "enrollment_expires_at",
)
MFA_AUTHENTICATOR_ACTIVATIONS_COLUMNS = (
    "id",
    "authenticator_id",
    "user_id",
    "sequence",
    "activated_at",
)
MFA_AUTHENTICATOR_REVOCATIONS_COLUMNS = ("id", "authenticator_id", "revoked_at")
MFA_TOTP_STEPS_COLUMNS = ("id", "authenticator_id", "time_step", "accepted_at")
MFA_RECOVERY_SETS_COLUMNS = ("id", "user_id", "sequence", "code_count", "issued_at")
# The roles that redeem a recovery code or count the codes of a user also read
# the material version of the recovery digest key that made the set: a code of
# a set of any other version than the current one is never accepted.
MFA_RECOVERY_SETS_VERSION_COLUMNS = MFA_RECOVERY_SETS_COLUMNS + ("material_version",)
# The roles that store a set, or only compare versions, see this column of the
# key table and nothing else of it (never the wrapped key).
RECOVERY_DIGEST_KEY_VERSION_COLUMNS = ("material_version",)
MFA_RECOVERY_SET_REVOCATIONS_COLUMNS = ("id", "set_id", "revoked_at")
MFA_RECOVERY_CODES_COLUMNS = ("id", "set_id", "user_id", "code_digest")
MFA_RECOVERY_CODE_CONSUMPTIONS_COLUMNS = ("id", "code_id", "consumed_at")
# The columns of a recovery proof (a challenge of the purpose 'recovery-proof')
# that its consumption reads. The credential binding of a proof is checked
# when it is issued.
MFA_RECOVERY_PROOF_COLUMNS = (
    "id",
    "user_id",
    "purpose",
    "challenge_digest",
    "auth_generation",
    "issued_at",
    "expires_at",
)

# The account lifecycle tables (SEC-V1-04, migration 23). A marker table
# (consumption, revocation, completion) is append-only: no runtime capability
# has UPDATE on it, and only the maintenance capability has DELETE on the
# parents of the markers.
ACCOUNT_FENCES_COLUMNS = ("user_id", "fence_version")
PLATFORM_GUARD_COLUMNS = ("id", "guard_version")
PLATFORM_PERMISSIONS_COLUMNS = (
    "id",
    "user_id",
    "permission",
    "sequence",
    "operator_reference",
    "granted_at",
)
PLATFORM_PERMISSIONS_PUBLIC_COLUMNS = ("id", "user_id", "permission", "sequence")
PLATFORM_PERMISSION_REVOCATIONS_COLUMNS = (
    "id",
    "permission_id",
    "operator_reference",
    "revoked_at",
)
# An invitation without its token digest.
INVITATIONS_PUBLIC_COLUMNS = (
    "id",
    "kind",
    "organization_id",
    "email",
    "email_key",
    "role",
    "invited_by_user_id",
    "operator_reference",
    "issued_at",
    "expires_at",
)
INVITATION_CONSUMPTIONS_COLUMNS = (
    "id",
    "invitation_id",
    "user_id",
    "mode",
    "consumed_at",
)
INVITATION_REVOCATIONS_COLUMNS = (
    "id",
    "invitation_id",
    "reason",
    "revoked_by_user_id",
    "operator_reference",
    "revoked_at",
)
ACCOUNT_ACTIVATIONS_COLUMNS = (
    "id",
    "user_id",
    "invitation_id",
    "process_digest",
    "auth_generation",
    "credential_id",
    "credential_version",
    "issued_at",
    "expires_at",
)
ACCOUNT_ACTIVATION_COMPLETIONS_COLUMNS = ("id", "activation_id", "completed_at")
PASSWORD_RESETS_COLUMNS = (
    "id",
    "user_id",
    "request_digest",
    "auth_generation",
    "credential_id",
    "credential_version",
    "issued_at",
    "expires_at",
)
PASSWORD_RESET_CONSUMPTIONS_COLUMNS = ("id", "reset_id", "consumed_at")
STEP_UP_PROOFS_COLUMNS = (
    "id",
    "user_id",
    "session_id",
    "purpose",
    "proof_digest",
    "auth_generation",
    "credential_id",
    "credential_version",
    "issued_at",
    "expires_at",
)
STEP_UP_PROOF_CONSUMPTIONS_COLUMNS = ("id", "proof_id", "consumed_at")
RECOVERY_DIGEST_KEYS_COLUMNS = (
    "id",
    "material_version",
    "provider_id",
    "kek_id",
    "kek_version",
    "dek_id",
    "wrapped_key",
    "operator_reference",
    "created_at",
)
# What the runtime key load reads: the wrapped key and the data to unwrap it.
RECOVERY_DIGEST_KEYS_LOAD_COLUMNS = (
    "id",
    "material_version",
    "provider_id",
    "kek_id",
    "kek_version",
    "dek_id",
    "wrapped_key",
)

RUNTIME_CAPABILITIES = {
    # Authentication and session issuance (SEC-16, SEC-17, SEC-25): password
    # verification, the MFA challenge, the session and its validation. Since
    # SEC-V1-01 this account cannot change a credential, append a generation
    # or activate or revoke an authenticator: those writes belong to
    # "credential" and "auth_state". A session it writes must point to an
    # existing generation of the same user (foreign key of v021).
    #
    # Trust boundary: the database cannot verify a TOTP code. An attacker who
    # controls this account can still write a session for a user with the
    # CURRENT generation without a second factor. The privilege separation
    # limits what else such an attacker can change, but it does not prove
    # that MFA was done.
    "auth": {
        "users": {
            "SELECT": ("id", "role", "is_active"),
        },
        # The fences of the user's memberships (SEC-V1-02): a change of the
        # security state waits for, or stops, every protected write that is
        # still running on the old state.
        "organization_memberships": {
            "SELECT": ("user_id", "fence_version"),
            "UPDATE": ("fence_version",),
        },
        # SEC-V1-04. Revoking one session writes the account fence first, in
        # the global order of the design (section 5.1). The account fence can
        # only be counted up: no INSERT, no DELETE, no other column.
        "account_fences": {
            "SELECT": ACCOUNT_FENCES_COLUMNS,
            "UPDATE": ("fence_version",),
        },
        "account_auth_state": {
            "SELECT": ACCOUNT_AUTH_STATE_COLUMNS,
        },
        "password_credentials": {
            "SELECT": PASSWORD_CREDENTIALS_COLUMNS,
        },
        "sessions": {
            "SELECT": SESSIONS_COLUMNS,
            "INSERT": (
                "user_id",
                "token_digest",
                "auth_generation",
                "assurance_level",
                "expires_at",
            ),
        },
        # A revoked session is a marker row. It cannot be removed.
        "session_revocations": {
            "SELECT": SESSION_REVOCATIONS_COLUMNS,
            "INSERT": ("session_id",),
        },
        "one_time_tokens": {
            "SELECT": ONE_TIME_TOKENS_COLUMNS,
            "INSERT": ("user_id", "purpose", "token_digest", "expires_at"),
        },
        # A consumed token is a marker row. It cannot be removed.
        "one_time_token_consumptions": {
            "SELECT": ONE_TIME_TOKEN_CONSUMPTIONS_COLUMNS,
            "INSERT": ("token_id",),
        },
        "admin_guard": {
            "SELECT": ADMIN_GUARD_COLUMNS,
            "UPDATE": ("guard_version",),
        },
        # The completion of an authentication (SEC-25): a challenge, its
        # consumption, the accepted TOTP steps and the authenticator
        # lifecycle markers. All of them are append-only: INSERT, no UPDATE
        # and no DELETE, so no marker can be undone. This account can read
        # no seed: it has no privilege on the secret columns of an
        # authenticator.
        "mfa_challenges": {
            "SELECT": MFA_CHALLENGES_COLUMNS,
            "INSERT": (
                "user_id",
                "purpose",
                "challenge_digest",
                "credential_id",
                "credential_version",
                "auth_generation",
                "issued_at",
                "expires_at",
            ),
        },
        "mfa_challenge_consumptions": {
            "SELECT": MFA_CHALLENGE_CONSUMPTIONS_COLUMNS,
            "INSERT": ("challenge_id",),
        },
        "mfa_authenticators": {
            "SELECT": MFA_AUTHENTICATORS_PUBLIC_COLUMNS,
        },
        "mfa_authenticator_activations": {
            "SELECT": MFA_AUTHENTICATOR_ACTIVATIONS_COLUMNS,
        },
        "mfa_authenticator_revocations": {
            "SELECT": MFA_AUTHENTICATOR_REVOCATIONS_COLUMNS,
        },
        "mfa_totp_steps": {
            "SELECT": MFA_TOTP_STEPS_COLUMNS,
            "INSERT": ("authenticator_id", "time_step"),
        },
        # A recovery code is redeemed here. Only digests exist, and they are
        # keyed, so reading them does not give a usable code. The version of
        # the set is compared with the current version of the key table (the
        # load of the key below already includes it).
        "mfa_recovery_sets": {
            "SELECT": MFA_RECOVERY_SETS_VERSION_COLUMNS,
        },
        "mfa_recovery_set_revocations": {
            "SELECT": MFA_RECOVERY_SET_REVOCATIONS_COLUMNS,
        },
        "mfa_recovery_codes": {
            "SELECT": MFA_RECOVERY_CODES_COLUMNS,
        },
        "mfa_recovery_code_consumptions": {
            "SELECT": MFA_RECOVERY_CODE_CONSUMPTIONS_COLUMNS,
            "INSERT": ("code_id",),
        },
        # A step-up proof is issued here (SEC-V1-04) after the password and a
        # second factor were verified again. It is consumed by the capability
        # of the protected write; this account only reads the consumption
        # markers (the cap of open proofs per session).
        "step_up_proofs": {
            "SELECT": STEP_UP_PROOFS_COLUMNS,
            "INSERT": (
                "user_id",
                "session_id",
                "purpose",
                "proof_digest",
                "auth_generation",
                "credential_id",
                "credential_version",
                "expires_at",
            ),
        },
        "step_up_proof_consumptions": {
            "SELECT": ("proof_id",),
        },
        # The runtime load of the wrapped recovery digest key. The key itself
        # is provisioned by the "operator" capability.
        "recovery_digest_keys": {
            "SELECT": RECOVERY_DIGEST_KEYS_LOAD_COLUMNS,
        },
    },
    # Changes of the security state of an account (SEC-V1-01): appending a
    # generation ("revoke all sessions"), the lifecycle markers of an
    # authenticator (activation with its confirming TOTP step, revocation) and
    # the revocation markers of sessions. Every write is an INSERT of an
    # append-only row, and the generation ledger accepts only MAX + 1 (v021).
    # It cannot issue a session, create or consume an MFA challenge, change a
    # credential or read a verifier or a seed.
    "auth_state": {
        "users": {
            "SELECT": ("id", "is_active"),
        },
        # The fences of the user's memberships (SEC-V1-02): a change of the
        # security state waits for, or stops, every protected write that is
        # still running on the old state.
        "organization_memberships": {
            "SELECT": ("user_id", "fence_version"),
            "UPDATE": ("fence_version",),
        },
        "account_auth_state": {
            "SELECT": ("user_id", "auth_generation"),
            "INSERT": ("user_id", "auth_generation"),
        },
        "sessions": {
            "SELECT": ("id", "user_id", "expires_at"),
        },
        "session_revocations": {
            "SELECT": SESSION_REVOCATIONS_COLUMNS,
            "INSERT": ("session_id",),
        },
        "mfa_authenticators": {
            "SELECT": MFA_AUTHENTICATORS_PUBLIC_COLUMNS,
        },
        "mfa_authenticator_activations": {
            "SELECT": MFA_AUTHENTICATOR_ACTIVATIONS_COLUMNS,
            "INSERT": ("authenticator_id", "user_id", "sequence"),
        },
        "mfa_authenticator_revocations": {
            "SELECT": MFA_AUTHENTICATOR_REVOCATIONS_COLUMNS,
            "INSERT": ("authenticator_id",),
        },
        "mfa_totp_steps": {
            "SELECT": MFA_TOTP_STEPS_COLUMNS,
            "INSERT": ("authenticator_id", "time_step"),
        },
        # SEC-V1-04. Every transaction of this capability writes the account
        # fence before it reads the security state of the account.
        "account_fences": {
            "SELECT": ACCOUNT_FENCES_COLUMNS,
            "UPDATE": ("fence_version",),
        },
        # The step-up proof of a protected write is read and consumed here
        # (authenticator replacement, new recovery codes). RETURNING and the
        # cap of the consumption need SELECT on proof_id.
        "step_up_proofs": {
            "SELECT": STEP_UP_PROOFS_COLUMNS,
        },
        "step_up_proof_consumptions": {
            "SELECT": ("proof_id",),
            "INSERT": ("proof_id",),
        },
        # The completion of a restricted recovery consumes the recovery proof
        # (a challenge of the purpose 'recovery-proof'), once.
        "mfa_challenges": {
            "SELECT": MFA_RECOVERY_PROOF_COLUMNS,
        },
        "mfa_challenge_consumptions": {
            "SELECT": MFA_CHALLENGE_CONSUMPTIONS_COLUMNS,
            "INSERT": ("challenge_id",),
        },
        # The binding check of a step-up proof reads the id and the version of
        # the credential, never the verifier.
        "password_credentials": {
            "SELECT": ("id", "user_id", "version"),
        },
        # Recovery sets are written here since SEC-V1-04 (moved from the
        # "mfa" capability, which keeps the seed envelopes only): a new set
        # revokes the older ones in the same transaction.
        "mfa_recovery_sets": {
            "SELECT": MFA_RECOVERY_SETS_COLUMNS,
            "INSERT": ("user_id", "sequence", "code_count", "material_version"),
        },
        "mfa_recovery_set_revocations": {
            "SELECT": MFA_RECOVERY_SET_REVOCATIONS_COLUMNS,
            "INSERT": ("set_id",),
        },
        "mfa_recovery_codes": {
            "INSERT": ("set_id", "user_id", "code_digest"),
        },
        # A set is stored only under the current recovery digest key. The
        # transaction writes the platform guard row first, then reads the
        # current version (see require_current_recovery_key), so it runs one
        # after the other with a rotation of the key.
        "recovery_digest_keys": {
            "SELECT": RECOVERY_DIGEST_KEY_VERSION_COLUMNS,
        },
        "platform_guard": {
            "SELECT": PLATFORM_GUARD_COLUMNS,
            "UPDATE": ("guard_version",),
        },
    },
    # Changes of a password credential (SEC-V1-01). A credential change must
    # append a generation in the SAME transaction (old sessions end with it),
    # so this account can also append a generation: a transaction cannot use
    # two database accounts. The new generation ends every session of the
    # user; since SEC-V1-04 it also writes the revocation markers of those
    # sessions (the password change of the account lifecycle). Otherwise it
    # cannot issue a session or touch any MFA table.
    "credential": {
        "users": {
            "SELECT": ("id", "is_active"),
        },
        # The fences of the user's memberships (SEC-V1-02): a change of the
        # security state waits for, or stops, every protected write that is
        # still running on the old state.
        "organization_memberships": {
            "SELECT": ("user_id", "fence_version"),
            "UPDATE": ("fence_version",),
        },
        "account_auth_state": {
            "SELECT": ("user_id", "auth_generation"),
            "INSERT": ("user_id", "auth_generation"),
        },
        "password_credentials": {
            "SELECT": PASSWORD_CREDENTIALS_COLUMNS,
            "INSERT": ("user_id", "verifier", "verifier_format"),
            "UPDATE": ("verifier", "verifier_format", "version", "changed_at"),
            "DELETE": True,
        },
        # SEC-V1-04. A password change writes the account fence first,
        # consumes the step-up proof of its session, and revokes the sessions
        # of the user after the new generation. RETURNING and the cap of the
        # consumption need SELECT on proof_id.
        "account_fences": {
            "SELECT": ACCOUNT_FENCES_COLUMNS,
            "UPDATE": ("fence_version",),
        },
        "step_up_proofs": {
            "SELECT": STEP_UP_PROOFS_COLUMNS,
        },
        "step_up_proof_consumptions": {
            "SELECT": ("proof_id",),
            "INSERT": ("proof_id",),
        },
        "sessions": {
            "SELECT": ("id", "user_id", "auth_generation", "expires_at"),
        },
        "session_revocations": {
            "SELECT": SESSION_REVOCATIONS_COLUMNS,
            "INSERT": ("session_id",),
        },
    },
    # Resolution of external identities (SEC-V1-01): read only. A binding is
    # never created, re-enabled or removed by this account, so an attacker
    # with its credentials cannot link a subject to another user. Linking and
    # disabling need their own capability with append-only markers, which a
    # later phase adds before any external identity provider is used.
    "identity": {
        "users": {
            "SELECT": ("id", "is_active"),
        },
        # Read only: only the "auth_state" and "credential" capabilities and
        # the user administration of the application account add generations.
        "account_auth_state": {
            "SELECT": ("user_id", "auth_generation"),
        },
        "external_identities": {
            "SELECT": EXTERNAL_IDENTITIES_COLUMNS,
        },
    },
    # Removal of expired sessions and one-time tokens. Their revocation and
    # consumption markers have no privileges here: the foreign keys remove
    # them together with their session or token (ON DELETE CASCADE).
    "auth_maintenance": {
        "sessions": {
            "SELECT": ("id", "expires_at"),
            "DELETE": True,
        },
        "one_time_tokens": {
            "SELECT": ("id", "expires_at"),
            "DELETE": True,
        },
        # SEC-V1-04. The ended lifecycle rows are removed after their
        # retention (the markers go with their parent through ON DELETE
        # CASCADE). An invitation that an activation still refers to is not
        # removed (the foreign key is RESTRICT), so the activation table also
        # shows invitation_id.
        "invitations": {
            "SELECT": ("id", "expires_at"),
            "DELETE": True,
        },
        "account_activations": {
            "SELECT": ("id", "invitation_id", "expires_at"),
            "DELETE": True,
        },
        "password_resets": {
            "SELECT": ("id", "expires_at"),
            "DELETE": True,
        },
        # F36: the step-up proofs of an expired session are removed first
        # and explicitly, in a bounded batch, so removing the session
        # cascades no unbounded number of rows; session_id shows the owner.
        "step_up_proofs": {
            "SELECT": ("id", "session_id", "expires_at"),
            "DELETE": True,
        },
    },
    # Distributed rate limiting and the limit of concurrent heavy
    # authentication operations (SEC-19). This account reads and writes only
    # these two tables. It cannot read any account, credential or session
    # data, and the accounts of the other capabilities cannot touch these
    # tables. A counter is created or counted up, never lowered or removed
    # here: its UPDATE is limited to attempt_count and the SQL of the
    # repository only adds one. A capacity slot is a fixed row, so there is
    # no INSERT and no DELETE: a lease is taken and given back with UPDATE.
    "rate_limit": {
        "rate_limit_counters": {
            "SELECT": RATE_LIMIT_COUNTERS_COLUMNS,
            "INSERT": ("bucket_id", "attempt_count", "expires_at"),
            "UPDATE": ("attempt_count",),
        },
        "auth_capacity_slots": {
            "SELECT": AUTH_CAPACITY_SLOTS_COLUMNS,
            "UPDATE": ("lease_id", "leased_at", "expires_at"),
        },
    },
    # Removal of counters of ended windows. It can see only the expiry time.
    "rate_limit_maintenance": {
        "rate_limit_counters": {
            "SELECT": ("id", "expires_at"),
            "DELETE": True,
        },
    },
    # The custody of MFA secrets (SEC-25). This account reads the seed
    # envelope of an authenticator (the application still needs the key
    # service to open it) and enrolls new authenticators. It cannot consume a
    # challenge, accept a TOTP step, activate or revoke an authenticator or
    # issue a session: it has no INSERT on those tables. Since SEC-V1-04 it
    # cannot write a recovery code set either: the sets are written by the
    # "auth_state" capability together with the account fence. It reads no
    # user row: whether the account is active is decided by the validated
    # session and by the "auth" capability. The business account
    # (carelog_app) has no privilege on any of these tables.
    "mfa": {
        "mfa_authenticators": {
            "SELECT": MFA_AUTHENTICATORS_COLUMNS,
            "INSERT": MFA_AUTHENTICATORS_INSERT_COLUMNS,
        },
        "mfa_authenticator_activations": {
            "SELECT": MFA_AUTHENTICATOR_ACTIVATIONS_COLUMNS,
        },
        "mfa_authenticator_revocations": {
            "SELECT": MFA_AUTHENTICATOR_REVOCATIONS_COLUMNS,
        },
        "mfa_recovery_sets": {
            "SELECT": MFA_RECOVERY_SETS_COLUMNS,
        },
        "mfa_recovery_set_revocations": {
            "SELECT": MFA_RECOVERY_SET_REVOCATIONS_COLUMNS,
        },
    },
    # Removal of ended MFA records (SEC-25). It sees only the columns that
    # decide whether a row has ended. The markers of a removed row go with it
    # (ON DELETE CASCADE). It cannot read a seed or a digest.
    # F36: the TOTP steps of an authenticator that is removed are deleted
    # first and explicitly, in a bounded batch (an authenticator has one step
    # row per accepted code). The account sees only which authenticator a
    # step belongs to, never the time step, and it cannot write a step.
    "mfa_maintenance": {
        "mfa_totp_steps": {
            "SELECT": ("id", "authenticator_id"),
            "DELETE": True,
        },
        "mfa_challenges": {
            "SELECT": ("id", "expires_at"),
            "DELETE": True,
        },
        "mfa_authenticators": {
            "SELECT": ("id", "enrollment_expires_at"),
            "DELETE": True,
        },
        "mfa_authenticator_activations": {
            "SELECT": ("authenticator_id",),
        },
        "mfa_authenticator_revocations": {
            "SELECT": ("authenticator_id", "revoked_at"),
        },
        "mfa_recovery_sets": {
            "SELECT": ("id",),
            "DELETE": True,
        },
        "mfa_recovery_set_revocations": {
            "SELECT": ("set_id", "revoked_at"),
        },
    },
    # The account lifecycle (SEC-V1-04, docs/security/account-lifecycle.md).
    #
    # "activation": accept an invitation with an existing account and read
    # the bounded invitation summary (migration v025, SEC-V1-04F). Every step
    # is a SECURITY DEFINER function of the schema carelog_definer, which
    # verifies the raw tokens inside the database and decides in one
    # statement (RUNTIME_FUNCTIONS). Finding F-05: the account holds no
    # privilege on any table, view or sequence, so it cannot read addresses,
    # invitation metadata or process rows. Finding F-03: it cannot execute
    # the legacy accept_invitation (the stored digest as session proof) or
    # complete_account_activation of v024.
    "activation": {},
    # "activation_verifier": the separate login that redeems an invitation,
    # enrolls and completes the bound MFA of an activation and reads the
    # bounded process summary, only through the definer functions of v025.
    # It holds no table privilege either.
    "activation_verifier": {},
    # "recovery": request and complete a password reset. A reset needs the
    # token and a second factor in one transaction, and it ends every session
    # of the account. It cannot read a verifier or a seed, create an account,
    # or activate or revoke an authenticator.
    "recovery": {
        "users": {
            "SELECT": ("id", "is_active"),
        },
        "account_fences": {
            "SELECT": ACCOUNT_FENCES_COLUMNS,
            "UPDATE": ("fence_version",),
        },
        "organization_memberships": {
            "SELECT": ("user_id", "fence_version"),
            "UPDATE": ("fence_version",),
        },
        "account_auth_state": {
            "SELECT": ("user_id", "auth_generation"),
            "INSERT": ("user_id", "auth_generation"),
        },
        "password_credentials": {
            "SELECT": ("id", "user_id", "version"),
            "UPDATE": ("verifier", "verifier_format", "version", "changed_at"),
        },
        "password_resets": {
            "SELECT": PASSWORD_RESETS_COLUMNS,
            "INSERT": (
                "user_id",
                "request_digest",
                "auth_generation",
                "credential_id",
                "credential_version",
                "expires_at",
            ),
        },
        "password_reset_consumptions": {
            "SELECT": ("reset_id",),
            "INSERT": ("reset_id",),
        },
        "mfa_authenticators": {
            "SELECT": MFA_AUTHENTICATORS_PUBLIC_COLUMNS,
        },
        "mfa_authenticator_activations": {
            "SELECT": MFA_AUTHENTICATOR_ACTIVATIONS_COLUMNS,
        },
        "mfa_authenticator_revocations": {
            "SELECT": MFA_AUTHENTICATOR_REVOCATIONS_COLUMNS,
        },
        "mfa_totp_steps": {
            "SELECT": MFA_TOTP_STEPS_COLUMNS,
            "INSERT": ("authenticator_id", "time_step"),
        },
        # A recovery code of a set of the current key version only (the
        # statement of consume_recovery_code compares the set version with the
        # highest version of the key table).
        "mfa_recovery_sets": {
            "SELECT": MFA_RECOVERY_SETS_VERSION_COLUMNS,
        },
        "mfa_recovery_set_revocations": {
            "SELECT": MFA_RECOVERY_SET_REVOCATIONS_COLUMNS,
        },
        "mfa_recovery_codes": {
            "SELECT": ("id", "set_id", "user_id", "code_digest"),
        },
        "recovery_digest_keys": {
            "SELECT": RECOVERY_DIGEST_KEY_VERSION_COLUMNS,
        },
        "mfa_recovery_code_consumptions": {
            "SELECT": MFA_RECOVERY_CODE_CONSUMPTIONS_COLUMNS,
            "INSERT": ("code_id",),
        },
        "sessions": {
            "SELECT": ("id", "user_id", "expires_at"),
        },
        "session_revocations": {
            "SELECT": SESSION_REVOCATIONS_COLUMNS,
            "INSERT": ("session_id",),
        },
    },
    # "operator": the operator command line only (never the API process).
    # It bootstraps the first platform user, grants and revokes platform
    # permissions, deactivates and reactivates an account, revokes
    # invitations and provisions the recovery digest key. It has no INSERT on
    # mfa_authenticator_revocations: no operator command can revoke or
    # replace an authenticator, and no operator command can create an
    # invitation of an organization (the INSERT columns of invitations are
    # the bootstrap ones). It reads the id and the format of a credential
    # (never the verifier).
    "operator": {
        "users": {
            "SELECT": ("id", "email", "is_active", "lifecycle_state"),
            # F34: updated_at is written by the deactivation and the
            # reactivation from the database clock (Aurora DSQL has no
            # trigger). On PostgreSQL the trigger overrides any value. On
            # Aurora DSQL the operator can store any value, so updated_at is
            # never a trusted audit time and no security decision reads it:
            # no runtime role, the application and the definer role cannot
            # even SELECT it (tests/security/test_users_updated_at_untrusted.py).
            "UPDATE": ("lifecycle_state", "is_active", "updated_at"),
        },
        "account_fences": {
            "SELECT": ACCOUNT_FENCES_COLUMNS,
            "UPDATE": ("fence_version",),
        },
        "organization_memberships": {
            "SELECT": ("user_id", "fence_version"),
            "UPDATE": ("fence_version",),
        },
        "account_auth_state": {
            "SELECT": ("user_id", "auth_generation"),
            "INSERT": ("user_id", "auth_generation"),
        },
        "platform_guard": {
            "SELECT": PLATFORM_GUARD_COLUMNS,
            "UPDATE": ("guard_version",),
        },
        "platform_permissions": {
            "SELECT": PLATFORM_PERMISSIONS_COLUMNS,
            "INSERT": ("user_id", "permission", "sequence", "operator_reference"),
        },
        "platform_permission_revocations": {
            "SELECT": PLATFORM_PERMISSION_REVOCATIONS_COLUMNS,
            "INSERT": ("permission_id", "operator_reference"),
        },
        "invitations": {
            "SELECT": INVITATIONS_PUBLIC_COLUMNS,
            "INSERT": (
                "kind",
                "email",
                "email_key",
                "operator_reference",
                "token_digest",
                "expires_at",
            ),
        },
        # An open invitation has no consumption and no revocation, and a
        # revocation is refused after a completion: the operator reads those
        # markers. The bootstrap command also needs to know whether a redeemed
        # invitation still has a live activation process (not expired, not
        # completed, the generation still current), so it reads the identity,
        # the generation and the expiry of the activation. Never the digest of
        # the process, the credential or the invitation.
        "invitation_consumptions": {
            "SELECT": ("invitation_id", "mode"),
        },
        "invitation_revocations": {
            "SELECT": INVITATION_REVOCATIONS_COLUMNS,
            "INSERT": ("invitation_id", "reason", "operator_reference"),
        },
        "account_activations": {
            "SELECT": ("id", "user_id", "invitation_id", "auth_generation", "expires_at"),
        },
        "account_activation_completions": {
            "SELECT": ("activation_id",),
        },
        "password_credentials": {
            "SELECT": ("id", "user_id", "verifier_format"),
        },
        "mfa_authenticator_activations": {
            "SELECT": MFA_AUTHENTICATOR_ACTIVATIONS_COLUMNS,
        },
        "mfa_authenticator_revocations": {
            "SELECT": MFA_AUTHENTICATOR_REVOCATIONS_COLUMNS,
        },
        "mfa_recovery_sets": {
            "SELECT": MFA_RECOVERY_SETS_COLUMNS,
        },
        "mfa_recovery_set_revocations": {
            "SELECT": MFA_RECOVERY_SET_REVOCATIONS_COLUMNS,
            "INSERT": ("set_id",),
        },
        "sessions": {
            "SELECT": ("id", "user_id", "expires_at"),
        },
        "session_revocations": {
            "SELECT": SESSION_REVOCATIONS_COLUMNS,
            "INSERT": ("session_id",),
        },
        "recovery_digest_keys": {
            "SELECT": RECOVERY_DIGEST_KEYS_COLUMNS,
            "INSERT": (
                "material_version",
                "provider_id",
                "kek_id",
                "kek_version",
                "dek_id",
                "wrapped_key",
                "operator_reference",
            ),
        },
    },
}


# The SECURITY DEFINER functions of the activation boundary (v024, design
# section 20 of docs/security/account-lifecycle.md). They live in their own
# schema, which the migration account owns. They are owned by the NOLOGIN
# role DEFINER_ROLE, which the administrator creates (nothing here creates a
# role) and makes a member of the migration account WITH INHERIT TRUE, SET
# TRUE (no ADMIN). Nothing connects as that role. Each function: name and
# its identity argument types. The role name is defined once, in
# postgres_migrate.py, because its schema check pins the owner as well
# (SEC-V1-04C).
DEFINER_ROLE = postgres_migrate.DEFINER_ROLE
DEFINER_SCHEMA = postgres_migrate.DEFINER_SCHEMA

# The sequences of the public schema, from pg_class: Aurora DSQL has no
# pg_sequences view (DSQL-ARCH-01 5.2).
SEQUENCES_QUERY = """
    SELECT c.relname
    FROM pg_class AS c
    JOIN pg_namespace AS n
      ON n.oid = c.relnamespace
    WHERE n.nspname = 'public'
      AND c.relkind = 'S'
    ORDER BY c.relname
"""
V024_DEFINER_FUNCTIONS = (
    ("redeem_invitation", "bytea, text, text, bytea, integer"),
    ("complete_account_activation", "bytea, bigint, bigint, integer, bytea[]"),
    ("accept_invitation", "bytea, integer, bytea"),
)
# Since v025 (F-R04) the schema also holds the verifier functions. The two
# lists of v024 and v025 are both kept: the schema check of a database whose
# history ends at version 24 expects only the first.
V025_DEFINER_FUNCTIONS = V024_DEFINER_FUNCTIONS + activation_verifier_contract.FUNCTIONS
DEFINER_FUNCTIONS = V025_DEFINER_FUNCTIONS + (
    documented_invitation_sql.signature(documented_invitation_sql.REDEMPTION),
    documented_invitation_sql.signature(documented_invitation_sql.ACCEPTANCE),
)
PROFILE_GRANT_GUARD_FUNCTIONS = DEFINER_FUNCTIONS + (
    profile_grant_permissions_candidate.GUARD_FUNCTION[:2],
)

# The runtime capabilities that may execute definer functions, and which
# ones. Every other capability, the application account and PUBLIC have no
# EXECUTE and no USAGE on the schema.
V025_RUNTIME_FUNCTIONS = {
    "activation": activation_verifier_contract.ACTIVATION_FUNCTIONS,
    "activation_verifier": activation_verifier_contract.VERIFIER_FUNCTIONS,
}
RUNTIME_FUNCTIONS = {
    "activation": documented_invitation_sql.ACTIVATION_FUNCTIONS,
    "activation_verifier": documented_invitation_sql.VERIFIER_FUNCTIONS,
}

# F-R04: the capabilities whose login must be NOINHERIT. In PostgreSQL 16 the
# role attribute is the default of the INHERIT option of every membership
# granted to the login later, so a membership granted without options gives
# it no privilege. check_runtime_role refuses every membership anyway; this
# is the second layer. The administrator creates the login so (LOGIN
# NOINHERIT): the checks only read the attribute and never change a role.
# Other capabilities are not required to be NOINHERIT, so that existing
# installations keep working.
NOINHERIT_CAPABILITIES = ("activation_verifier",)

# The raw token is a bind parameter of a definer function call. PostgreSQL can
# log bind parameters, so a role that executes a definer function must have
# both settings at 0 as role settings (ALTER ROLE ... SET ..., by an
# administrator). The service also checks the values of its own connection
# before every call (carelog/security/token_transport.py).
TOKEN_LOGGING_SETTINGS = (
    "log_parameter_max_length",
    "log_parameter_max_length_on_error",
)

# The ONLY persistent role settings (pg_db_role_setting) that a role which
# sends raw tokens may have: exactly these entries, in any scope
# (SEC-V1-04D-R3, findings F-04D-4 and F-04D-7). The list is fixed here and is
# never read from the checked role. Any other entry, also of another database
# or a custom placeholder, is refused: the role can change its own USERSET
# settings (a PostgreSQL property), so this is detection, not prevention.
APPROVED_ROLE_SETTING_ENTRIES = (
    "log_parameter_max_length=0",
    "log_parameter_max_length_on_error=0",
)

# Database defaults (ALTER DATABASE ... SET) and ALTER ROLE ALL defaults of
# this database reach every new connection of the runtime account, which
# cannot write them. Such an entry is refused only if its setting is listed
# here with another value. These are the values the token transport guard
# demands (carelog/security/token_transport.py, REQUIRED_SETTINGS).
APPROVED_SESSION_DEFAULTS = {
    "log_parameter_max_length": "0",
    "log_parameter_max_length_on_error": "0",
    "debug_print_plan": "off",
    "debug_print_parse": "off",
    "debug_print_rewritten": "off",
    "standard_conforming_strings": "on",
    "default_transaction_read_only": "off",
    "default_transaction_isolation": "read committed",
    "statement_timeout": "0",
    "idle_in_transaction_session_timeout": "0",
}

# A database or ALTER ROLE ALL default of this setting is always refused: the
# guard demands the server default resolution of the schemas.
REFUSED_SESSION_DEFAULTS = ("search_path",)

# Large objects (SEC-V1-04D-R4, finding F-04D-9). CareLog stores no large
# object, but PostgreSQL lets PUBLIC execute most large object functions, so
# any account could create objects (storage) or open its own ones. The
# functions belong to the bootstrap superuser, so neither the migration
# account nor a runtime account can revoke them: an administrator runs
# LARGE_OBJECT_ADMIN_STEP once in the CareLog database (never in another
# database, never ALTER SYSTEM, no object is deleted). The checks below then
# refuse any account that can still execute one of them.
# (name, identity argument types as pg_get_function_identity_arguments
# shows them)
LARGE_OBJECT_FUNCTIONS = (
    ("lo_close", "integer"),
    ("lo_creat", "integer"),
    ("lo_create", "oid"),
    ("lo_export", "oid, text"),
    ("lo_from_bytea", "oid, bytea"),
    ("lo_get", "oid"),
    ("lo_get", "oid, bigint, integer"),
    ("lo_import", "text"),
    ("lo_import", "text, oid"),
    ("lo_lseek", "integer, integer, integer"),
    ("lo_lseek64", "integer, bigint, integer"),
    ("lo_open", "oid, integer"),
    ("lo_put", "oid, bigint, bytea"),
    ("lo_tell", "integer"),
    ("lo_tell64", "integer"),
    ("lo_truncate", "integer, integer"),
    ("lo_truncate64", "integer, bigint"),
    ("lo_unlink", "oid"),
    ("loread", "integer, integer"),
    ("lowrite", "integer, bytea"),
)


def build_large_object_admin_step():
    # The administrator statement for LARGE_OBJECT_FUNCTIONS, made only from
    # the constant above.
    signatures = []

    for name, argument_types in LARGE_OBJECT_FUNCTIONS:
        signatures.append("pg_catalog." + name + "(" + argument_types + ")")

    return (
        "REVOKE EXECUTE ON FUNCTION "
        + ", ".join(signatures)
        + " FROM PUBLIC"
    )


LARGE_OBJECT_ADMIN_STEP = build_large_object_admin_step()

# Exact column privileges of DEFINER_ROLE: the union of what the three
# function bodies read and write (design 20.3). No DELETE, no verifier or
# seed read, no marker UPDATE. users.email is updatable because a restart
# resets every field of an inert row (left by an older installation, whose
# activation account could still insert one) to the invited values (the
# email becomes the invited email key).
V024_DEFINER_PRIVILEGES = {
    "users": {
        "SELECT": ("id", "email", "is_active", "lifecycle_state"),
        "INSERT": ("email", "display_name", "role"),
        "UPDATE": ("is_active", "lifecycle_state", "display_name", "role", "email"),
    },
    "account_fences": {
        "SELECT": ("user_id", "fence_version"),
        "INSERT": ("user_id",),
        "UPDATE": ("fence_version",),
    },
    "account_auth_state": {
        "SELECT": ("user_id", "auth_generation"),
        "INSERT": ("user_id", "auth_generation"),
    },
    "password_credentials": {
        "SELECT": ("id", "user_id", "version", "verifier_format"),
        "INSERT": ("user_id", "verifier", "verifier_format"),
        "UPDATE": ("verifier", "verifier_format", "version", "changed_at"),
    },
    "organizations": {
        "SELECT": ("id", "is_active", "security_version"),
        "UPDATE": ("security_version", "updated_at"),
    },
    "organization_memberships": {
        "SELECT": (
            "organization_id",
            "user_id",
            "role",
            "is_active",
            "security_version",
            "fence_version",
        ),
        "INSERT": ("organization_id", "user_id", "role", "is_active"),
        "UPDATE": (
            "role",
            "is_active",
            "security_version",
            "fence_version",
            "updated_at",
        ),
    },
    "invitations": {
        "SELECT": (
            "id",
            "kind",
            "organization_id",
            "email_key",
            "role",
            "invited_by_user_id",
            "operator_reference",
            "token_digest",
            "expires_at",
        ),
    },
    "invitation_consumptions": {
        "SELECT": ("invitation_id", "user_id", "mode"),
        "INSERT": ("invitation_id", "user_id", "mode"),
    },
    "invitation_revocations": {
        "SELECT": ("invitation_id",),
    },
    "account_activations": {
        "SELECT": (
            "id",
            "user_id",
            "invitation_id",
            "process_digest",
            "auth_generation",
            "credential_id",
            "credential_version",
            "expires_at",
        ),
        "INSERT": (
            "user_id",
            "invitation_id",
            "process_digest",
            "auth_generation",
            "credential_id",
            "credential_version",
            "expires_at",
        ),
    },
    "account_activation_completions": {
        "SELECT": ("activation_id",),
        "INSERT": ("activation_id",),
    },
    "mfa_authenticators": {
        "SELECT": ("id", "user_id", "kind", "enrollment_expires_at"),
    },
    "mfa_authenticator_activations": {
        "SELECT": ("authenticator_id", "user_id", "sequence"),
        "INSERT": ("authenticator_id", "user_id", "sequence"),
    },
    "mfa_authenticator_revocations": {
        "SELECT": ("authenticator_id",),
    },
    "mfa_totp_steps": {
        "SELECT": ("authenticator_id", "time_step"),
        "INSERT": ("authenticator_id", "time_step"),
    },
    "mfa_recovery_sets": {
        "SELECT": ("id", "user_id", "sequence"),
        "INSERT": ("user_id", "sequence", "code_count", "material_version"),
    },
    "mfa_recovery_codes": {
        "INSERT": ("set_id", "user_id", "code_digest"),
    },
    "recovery_digest_keys": {
        "SELECT": ("material_version",),
    },
    "platform_guard": {
        "SELECT": ("id", "guard_version"),
        "UPDATE": ("guard_version",),
    },
    "platform_permissions": {
        "SELECT": ("id", "user_id", "permission"),
        "INSERT": ("user_id", "permission", "sequence", "operator_reference"),
    },
    "platform_permission_revocations": {
        "SELECT": ("permission_id",),
    },
    # accept_invitation proves the session by its token digest and checks its
    # assurance level (SEC-V1-04F, F-03). The R03C candidate functions
    # accept_verified_invitation and read_verified_acceptance compute that
    # digest from the raw token and read the same columns. Only this owner
    # reads token_digest; the activation account cannot.
    "sessions": {
        "SELECT": (
            "id",
            "user_id",
            "auth_generation",
            "expires_at",
            "token_digest",
            "assurance_level",
        ),
    },
    "session_revocations": {
        "SELECT": ("session_id",),
    },
}
# Since v025 the definer role also has the column privileges of the verifier
# functions (one combined contract).
V025_DEFINER_PRIVILEGES = activation_verifier_contract.definer_privileges(V024_DEFINER_PRIVILEGES)
DEFINER_PRIVILEGES = dict(V025_DEFINER_PRIVILEGES)
DEFINER_PRIVILEGES.update(documented_invitation_sql.ADDITIONAL_PRIVILEGES)


def get_definer_functions(version):
    # The definer functions of a database whose history ends at version
    # (24, 25, 28 or 29). Every other value is refused.
    if version == postgres_migrate.PROFILE_GRANT_GUARD_VERSION:
        return PROFILE_GRANT_GUARD_FUNCTIONS
    if version == postgres_migrate.DOCUMENTED_INVITATIONS_VERSION:
        return DEFINER_FUNCTIONS
    if version == postgres_migrate.ACTIVATION_VERIFIER_VERSION:
        return V025_DEFINER_FUNCTIONS
    if version == postgres_migrate.DEFINER_FUNCTIONS_VERSION:
        return V024_DEFINER_FUNCTIONS
    raise ValueError("Unknown definer functions version")


def get_definer_privileges(version):
    if version == postgres_migrate.PROFILE_GRANT_GUARD_VERSION:
        return DEFINER_PRIVILEGES
    if version == postgres_migrate.DOCUMENTED_INVITATIONS_VERSION:
        return DEFINER_PRIVILEGES
    if version == postgres_migrate.ACTIVATION_VERIFIER_VERSION:
        return V025_DEFINER_PRIVILEGES
    if version == postgres_migrate.DEFINER_FUNCTIONS_VERSION:
        return V024_DEFINER_PRIVILEGES
    raise ValueError("Unknown definer functions version")


def get_runtime_privileges(capability):
    if capability not in RUNTIME_CAPABILITIES:
        raise ValueError("Unknown runtime capability")

    return RUNTIME_CAPABILITIES[capability]


def get_runtime_functions(capability):
    # The definer functions that the capability may execute (often none).
    get_runtime_privileges(capability)

    if capability in RUNTIME_FUNCTIONS:
        return RUNTIME_FUNCTIONS[capability]

    return ()


def get_function_signature(name, argument_types):
    # The name and the types come only from DEFINER_FUNCTIONS, never from
    # outside. The schema and the function name are quoted as identifiers.
    return sql.SQL("{}.{}(" + argument_types + ")").format(
        sql.Identifier(DEFINER_SCHEMA), sql.Identifier(name)
    )


def definer_schema_exists(cursor):
    cursor.execute(
        "SELECT 1 FROM pg_namespace WHERE nspname = %s", (DEFINER_SCHEMA,)
    )
    return cursor.fetchone() is not None


def get_definer_function_owner(cursor, name, argument_types):
    # Returns the owner role name of one definer function, or None if the
    # function does not exist.
    cursor.execute("""
        SELECT r.rolname
        FROM pg_proc AS p
        JOIN pg_namespace AS n
          ON n.oid = p.pronamespace
        JOIN pg_roles AS r
          ON r.oid = p.proowner
        WHERE n.nspname = %s
          AND p.proname = %s
          AND oidvectortypes(p.proargtypes) = %s
    """, (DEFINER_SCHEMA, name, argument_types))

    result = cursor.fetchone()

    if result is None:
        return None

    return result[0]


def check_definer_role_attributes(cursor, definer_role, owner_user):
    # The owner role of the definer functions (design 20.3): it exists,
    # cannot log in, has no special attribute, is a member of no role, and
    # its only member is the migration account (owner_user), with INHERIT
    # and SET but without ADMIN. PostgreSQL 16 needs SET to give a function
    # away, and INHERIT lets the migration account grant EXECUTE and replace
    # a body in a later migration. ADMIN would let it add other members.
    cursor.execute("""
        SELECT rolcanlogin, rolsuper, rolcreatedb, rolcreaterole,
               rolreplication, rolbypassrls
        FROM pg_roles
        WHERE rolname = %s
    """, (definer_role,))

    result = cursor.fetchone()

    if result is None:
        raise RuntimeError(
            "Definer role is missing. An administrator must create it"
        )

    for value in result:
        if value:
            raise RuntimeError(
                "Definer role can log in or has excessive role attributes. "
                "Manual review required"
            )

    cursor.execute("""
        SELECT COUNT(*)
        FROM pg_auth_members AS m
        JOIN pg_roles AS r
          ON r.oid = m.member
        WHERE r.rolname = %s
    """, (definer_role,))

    if cursor.fetchone()[0] != 0:
        raise RuntimeError(
            "Definer role is a member of another role. Manual review required"
        )

    cursor.execute("""
        SELECT member.rolname, m.admin_option, m.inherit_option, m.set_option
        FROM pg_auth_members AS m
        JOIN pg_roles AS r
          ON r.oid = m.roleid
        JOIN pg_roles AS member
          ON member.oid = m.member
        WHERE r.rolname = %s
    """, (definer_role,))

    members = cursor.fetchall()

    if len(members) != 1:
        raise RuntimeError(
            "Definer role must have exactly one member, the migration account. "
            "Manual review required"
        )

    member, admin_option, inherit_option, set_option = members[0]

    if member != owner_user:
        raise RuntimeError(
            "Definer role must have exactly one member, the migration account. "
            "Manual review required"
        )

    if admin_option or not inherit_option or not set_option:
        raise RuntimeError(
            "The migration account must be a member of the definer role "
            "WITH INHERIT TRUE, SET TRUE and without ADMIN"
        )


def check_definer_role(
    cursor, definer_role, owner_user, *, version=postgres_migrate.DOCUMENTED_INVITATIONS_VERSION
):
    # The full check of the owner role after the grant: the attributes, it
    # owns exactly the definer functions of its version and nothing else, it can
    # create nothing, it can use the public schema, and no default privilege
    # names it.
    check_definer_role_attributes(cursor, definer_role, owner_user)

    cursor.execute("""
        SELECT
            (SELECT COUNT(*) FROM pg_class WHERE relowner = r.oid),
            (SELECT COUNT(*) FROM pg_namespace WHERE nspowner = r.oid),
            (SELECT COUNT(*) FROM pg_type WHERE typowner = r.oid),
            (SELECT COUNT(*) FROM pg_database WHERE datdba = r.oid),
            (SELECT COUNT(*) FROM pg_default_acl WHERE defaclrole = r.oid)
        FROM pg_roles AS r
        WHERE r.rolname = %s
    """, (definer_role,))

    for count in cursor.fetchone():
        if count != 0:
            raise RuntimeError(
                "Definer role owns database objects. Manual review required"
            )

    cursor.execute("""
        SELECT n.nspname, p.proname, oidvectortypes(p.proargtypes)
        FROM pg_proc AS p
        JOIN pg_namespace AS n
          ON n.oid = p.pronamespace
        WHERE p.proowner = (SELECT oid FROM pg_roles WHERE rolname = %s)
        ORDER BY n.nspname, p.proname
    """, (definer_role,))

    owned = cursor.fetchall()
    expected = []

    # v029 adds an inert guard owned by the migration owner,
    # not by the Auth definer role. The full schema contract
    # still requires all v029 functions.
    auth_functions = get_definer_functions(version)
    if version == postgres_migrate.PROFILE_GRANT_GUARD_VERSION:
        auth_functions = get_definer_functions(
            postgres_migrate.DOCUMENTED_INVITATIONS_VERSION
        )

    for name, argument_types in auth_functions:
        expected.append((DEFINER_SCHEMA, name, argument_types))

    if len(owned) != len(expected):
        raise RuntimeError(
            "Definer role must own exactly the definer functions. "
            "Manual review required"
        )

    for function in owned:
        if function not in expected:
            raise RuntimeError(
                "Definer role must own exactly the definer functions. "
                "Manual review required"
            )

    cursor.execute("""
        SELECT has_schema_privilege(%s, 'public', 'CREATE'),
               has_schema_privilege(%s, %s, 'CREATE'),
               has_schema_privilege(%s, %s, 'USAGE'),
               has_database_privilege(%s, current_database(), 'CREATE')
    """, (
        definer_role,
        definer_role,
        DEFINER_SCHEMA,
        definer_role,
        DEFINER_SCHEMA,
        definer_role,
    ))

    public_create, definer_create, definer_usage, database_create = cursor.fetchone()

    if public_create or definer_create or definer_usage or database_create:
        raise RuntimeError(
            "Definer role has privileges on a schema or the database. "
            "Manual review required"
        )

    cursor.execute(
        "SELECT has_schema_privilege(%s, 'public', 'USAGE')", (definer_role,)
    )

    if not cursor.fetchone()[0]:
        raise RuntimeError(
            "Definer role is missing USAGE on schema public. An administrator "
            "must grant it"
        )

    check_runtime_default_privileges(cursor, definer_role)


def grant_definer_permissions(cursor, definer_role, owner_user):
    # Makes DEFINER_ROLE the owner of the definer functions and gives it
    # exactly DEFINER_PRIVILEGES. EXECUTE for a runtime capability is granted
    # by grant_runtime_permissions, never here.
    if definer_role == MIGRATION_USER or definer_role == owner_user:
        raise ValueError("The definer role cannot be the migration or owner account")

    check_definer_role_attributes(cursor, definer_role, owner_user)

    if not definer_schema_exists(cursor):
        raise RuntimeError(
            "Schema carelog_definer is missing. Run the migrations first"
        )

    # sql.Identifier quotes the role, table and column names safely. The
    # privilege, table and column names come only from the fixed definitions
    # above.
    role = sql.Identifier(definer_role)
    owner = sql.Identifier(owner_user)
    schema = sql.Identifier(DEFINER_SCHEMA)

    # Remove earlier privileges first, so that only the listed ones remain.
    cursor.execute(
        sql.SQL("REVOKE ALL ON ALL TABLES IN SCHEMA public FROM {}").format(role)
    )
    cursor.execute(
        sql.SQL("REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM {}").format(role)
    )

    default_privileges = [
        "ALTER DEFAULT PRIVILEGES FOR ROLE {} IN SCHEMA public "
        "REVOKE ALL ON TABLES FROM {}",
        "ALTER DEFAULT PRIVILEGES FOR ROLE {} IN SCHEMA public "
        "REVOKE ALL ON SEQUENCES FROM {}",
        "ALTER DEFAULT PRIVILEGES FOR ROLE {} REVOKE ALL ON TABLES FROM {}",
        "ALTER DEFAULT PRIVILEGES FOR ROLE {} REVOKE ALL ON SEQUENCES FROM {}",
    ]

    for query in default_privileges:
        cursor.execute(sql.SQL(query).format(owner, role))

    for table, privileges in DEFINER_PRIVILEGES.items():
        for privilege, columns in privileges.items():
            if privilege not in ("SELECT", "INSERT", "UPDATE"):
                raise ValueError("Invalid definer privilege")

            column_names = []

            for column in columns:
                column_names.append(sql.Identifier(column))

            query = sql.SQL("GRANT " + privilege + " ({}) ON TABLE {} TO {}")
            cursor.execute(
                query.format(
                    sql.SQL(", ").join(column_names),
                    sql.Identifier(table),
                    role,
                )
            )

    # PostgreSQL requires CREATE on the schema for the NEW owner of a
    # function. The role gets it only for the ownership change, in the same
    # transaction, so it never keeps it.
    for name, argument_types in DEFINER_FUNCTIONS:
        current_owner = get_definer_function_owner(cursor, name, argument_types)

        if current_owner is None:
            raise RuntimeError(f"Definer function is missing: {name}")

        signature = get_function_signature(name, argument_types)

        if current_owner != definer_role:
            cursor.execute(
                sql.SQL("GRANT CREATE ON SCHEMA {} TO {}").format(schema, role)
            )
            cursor.execute(
                sql.SQL("ALTER FUNCTION {} OWNER TO {}").format(signature, role)
            )
            cursor.execute(
                sql.SQL("REVOKE CREATE ON SCHEMA {} FROM {}").format(schema, role)
            )

        cursor.execute(
            sql.SQL("REVOKE ALL ON FUNCTION {} FROM PUBLIC").format(signature)
        )


def check_activation_relation(cursor, owner, definer_role, table):
    # Plain owner tables only. No RLS, rewrite rule, trigger or additional
    # reader/writer, including inherited rows or grants to PUBLIC.
    cursor.execute("""
        SELECT c.relkind = 'r' AND NOT c.relrowsecurity AND NOT c.relforcerowsecurity
               AND c.relowner = (SELECT oid FROM pg_catalog.pg_roles WHERE rolname = %s)
               AND NOT EXISTS (
                   SELECT 1 FROM pg_catalog.aclexplode(c.relacl) AS acl
                   WHERE acl.grantee <> c.relowner
               )
               AND NOT EXISTS (
                   SELECT 1 FROM pg_catalog.pg_trigger AS t
                   WHERE t.tgrelid = c.oid AND NOT t.tgisinternal
               )
               AND NOT EXISTS (
                   SELECT 1 FROM pg_catalog.pg_attribute AS a
                   CROSS JOIN LATERAL pg_catalog.aclexplode(a.attacl) AS acl
                   WHERE a.attrelid = c.oid AND acl.grantee <> c.relowner
                     AND acl.grantee <> (SELECT oid FROM pg_catalog.pg_roles WHERE rolname = %s)
               )
        FROM pg_catalog.pg_class AS c
        WHERE c.oid = %s::regclass
          AND NOT c.relhasrules AND NOT c.relispartition
          AND NOT EXISTS (
              SELECT 1 FROM pg_catalog.pg_inherits AS i
              WHERE i.inhrelid = c.oid OR i.inhparent = c.oid
          )
    """, (owner, definer_role, "public." + table))
    if cursor.fetchone() != (True,):
        if table != "activation_authenticator_bindings":
            raise RuntimeError("Invalid account document relation")
        raise RuntimeError("Invalid activation authenticator binding relation")


def check_activation_bindings(cursor, owner, definer_role):
    check_activation_relation(cursor, owner, definer_role, "activation_authenticator_bindings")
    cursor.execute("""
        SELECT attname, atttypid = 'pg_catalog.int8'::regtype, attnotnull
        FROM pg_catalog.pg_attribute
        WHERE attrelid = 'public.activation_authenticator_bindings'::regclass
          AND attnum > 0 AND NOT attisdropped
        ORDER BY attname
    """)
    if cursor.fetchall() != [("activation_id", True, True), ("authenticator_id", True, True)]:
        raise RuntimeError("Invalid activation authenticator binding columns")

    cursor.execute("""
        SELECT c.contype, a.attname,
               c.confrelid = 'public.account_activations'::regclass,
               c.confrelid = 'public.mfa_authenticators'::regclass,
               x.attname,
               CASE WHEN c.contype = 'f' THEN
                   c.confdeltype = 'c' AND c.confupdtype = 'a' AND c.confmatchtype = 's'
               END,
               c.convalidated AND NOT c.condeferrable
        FROM pg_catalog.pg_constraint AS c
        LEFT JOIN pg_catalog.pg_attribute AS a ON a.attrelid = c.conrelid
          AND c.conkey = ARRAY[a.attnum]
        LEFT JOIN pg_catalog.pg_attribute AS x ON x.attrelid = c.confrelid
          AND c.confkey = ARRAY[x.attnum]
        WHERE c.conrelid = 'public.activation_authenticator_bindings'::regclass
        ORDER BY c.contype, a.attname
    """)
    expected = [
        ("f", "activation_id", True, False, "id", True, True),
        ("f", "authenticator_id", False, True, "id", True, True),
        ("p", "authenticator_id", False, False, None, None, True),
    ]
    if cursor.fetchall() != expected:
        raise RuntimeError("Invalid activation authenticator binding constraints")


def check_definer_permissions(
    cursor,
    definer_role,
    owner_user,
    allowed_executors=(),
    *,
    version=postgres_migrate.PROFILE_GRANT_GUARD_VERSION,
):
    # The owner role, its exact table privileges, and the definer functions:
    # their attributes and bodies (postgres_migrate), their owner (the role),
    # and their ACL, which may name only the owner and the runtime accounts in
    # allowed_executors. Whether a runtime account HAS EXECUTE is checked by
    # check_runtime_permissions.
    #
    # validate_definer_functions accepts only definer_role as the owner and
    # then also checks the role with check_definer_role (membership of the
    # table owner) and check_exact_table_privileges (DEFINER_PRIVILEGES). The
    # loop below refuses any other owner, so the exact privileges are always
    # checked once here, never skipped.
    check_definer_role(cursor, definer_role, owner_user, version=version)
    postgres_migrate.validate_definer_functions(
        cursor, definer_role=definer_role, version=version
    )

    allowed = [definer_role]

    for executor in allowed_executors:
        allowed.append(executor)

    if version >= postgres_migrate.ACTIVATION_VERIFIER_VERSION:
        check_activation_bindings(cursor, owner_user, definer_role)
    if version >= postgres_migrate.DOCUMENTED_INVITATIONS_VERSION:
        for table in documented_invitation_sql.ADDITIONAL_PRIVILEGES:
            check_activation_relation(cursor, owner_user, definer_role, table)

    for name, argument_types in get_definer_functions(version):
        if (
            version == postgres_migrate.PROFILE_GRANT_GUARD_VERSION
            and name == "lock_organization_profile_guards"
        ):
            profile_grant_permissions_candidate.validate_guard_function(
                cursor,
                definer_role,
                postgres_migrate.get_table_owner_name(cursor),
            )
            continue
        if get_definer_function_owner(cursor, name, argument_types) != definer_role:
            raise RuntimeError(
                f"Definer function is not owned by the definer role: {name}"
            )

        cursor.execute("""
            SELECT COALESCE(r.rolname, 'PUBLIC')
            FROM pg_proc AS p
            JOIN pg_namespace AS n
              ON n.oid = p.pronamespace
            CROSS JOIN LATERAL aclexplode(p.proacl) AS a
            LEFT JOIN pg_roles AS r
              ON r.oid = a.grantee
            WHERE n.nspname = %s
              AND p.proname = %s
              AND oidvectortypes(p.proargtypes) = %s
        """, (DEFINER_SCHEMA, name, argument_types))

        for row in cursor.fetchall():
            if row[0] not in allowed:
                raise RuntimeError(
                    f"Unexpected EXECUTE grant on definer function {name}. "
                    "Manual review required"
                )


def apply_definer_permissions(
    definer_role=DEFINER_ROLE, database=None, *, allowed_executors=(), password
):
    if not password:
        raise ValueError("A password for carelog_migrator is required")

    connection = None
    cursor = None

    try:
        # The migration account owns the tables and the schema, and it is a
        # member of the definer role, so it can give the functions away and
        # grant the table privileges.
        connection = get_postgres_connection(
            database=database,
            user=MIGRATION_USER,
            password=password,
        )

        cursor = connection.cursor()
        grant_definer_permissions(cursor, definer_role, MIGRATION_USER)
        check_definer_permissions(
            cursor, definer_role, MIGRATION_USER, allowed_executors
        )
        connection.commit()

    except Exception:
        if connection is not None:
            connection.rollback()

        raise

    finally:
        if cursor is not None:
            cursor.close()

        if connection is not None:
            connection.close()


def check_other_definer_functions(cursor, role_user, label):
    # A SECURITY DEFINER function outside the definer schema runs with the
    # rights of its owner. The accounts never execute one: the trigger
    # functions of the note history are revoked from PUBLIC, and a new
    # function would get EXECUTE for PUBLIC by default. has_function_privilege()
    # includes grants to PUBLIC and inherited grants (F-R04, R03D-R3).
    #
    # DSQL-LIVE-03R: an empty answer is trusted only from a catalog that
    # shows functions at all. When the definer schema exists, pg_proc must
    # list its v024 functions; a catalog that hides them could hide another
    # definer function too, so the check fails closed.
    if definer_schema_exists(cursor):
        check_function_catalog_is_visible(cursor, label)

    cursor.execute("""
        SELECT n.nspname, p.proname
        FROM pg_proc AS p
        JOIN pg_namespace AS n
          ON n.oid = p.pronamespace
        WHERE p.prosecdef
          AND n.nspname NOT IN ('pg_catalog', 'information_schema', %s)
          AND has_function_privilege(%s, p.oid, 'EXECUTE')
        ORDER BY n.nspname, p.proname, p.oid
    """, (DEFINER_SCHEMA, role_user))

    row = cursor.fetchone()

    if row is not None:
        raise RuntimeError(
            f"{label} has excessive privilege: EXECUTE on security definer "
            f"function {row[0]}.{row[1]}. Manual review required"
        )


def check_function_catalog_is_visible(cursor, label):
    # The functions of v024 exist in every database that has the definer
    # schema. They must all be visible in pg_proc.
    cursor.execute("""
        SELECT p.proname, oidvectortypes(p.proargtypes)
        FROM pg_proc AS p
        JOIN pg_namespace AS n
          ON n.oid = p.pronamespace
        WHERE n.nspname = %s
    """, (DEFINER_SCHEMA,))

    found = []

    for row in cursor.fetchall():
        found.append((row[0], row[1]))

    for function in V024_DEFINER_FUNCTIONS:
        if function not in found:
            raise RuntimeError(
                f"{label}: the function catalog is incomplete. "
                "Manual review required"
            )


def check_definer_function_access(cursor, role_user, allowed_functions, label):
    # Every function of the definer schema: EXECUTE only for the allowed
    # ones, and USAGE on the schema only if one is allowed. CREATE on the
    # schema never. has_function_privilege() includes grants to PUBLIC and
    # inherited grants. A missing schema means no access at all (before v024).
    if not definer_schema_exists(cursor):
        if len(allowed_functions) > 0:
            raise RuntimeError(
                "Schema carelog_definer is missing. Run the migrations first"
            )
        return

    cursor.execute("""
        SELECT has_schema_privilege(%s, %s, 'USAGE'),
               has_schema_privilege(%s, %s, 'CREATE')
    """, (role_user, DEFINER_SCHEMA, role_user, DEFINER_SCHEMA))

    usage, create = cursor.fetchone()

    if create:
        raise RuntimeError(
            f"{label} can create objects in schema {DEFINER_SCHEMA}. "
            "Manual review required"
        )

    if len(allowed_functions) > 0:
        if not usage:
            raise RuntimeError(
                f"{label} is missing privilege: USAGE on schema {DEFINER_SCHEMA}"
            )

    elif usage:
        raise RuntimeError(
            f"{label} has excessive privilege: USAGE on schema {DEFINER_SCHEMA}. "
            "Manual review required"
        )

    cursor.execute("""
        SELECT p.proname,
               oidvectortypes(p.proargtypes),
               has_function_privilege(%s, p.oid, 'EXECUTE')
        FROM pg_proc AS p
        JOIN pg_namespace AS n
          ON n.oid = p.pronamespace
        WHERE n.nspname = %s
        ORDER BY p.proname, p.oid
    """, (role_user, DEFINER_SCHEMA))

    found = []

    for name, argument_types, can_execute in cursor.fetchall():
        function = (name, argument_types)
        found.append(function)

        if function in allowed_functions:
            if not can_execute:
                raise RuntimeError(
                    f"{label} is missing privilege: EXECUTE on {name}"
                )

        elif can_execute:
            raise RuntimeError(
                f"{label} has excessive privilege: EXECUTE on {name}. "
                "Manual review required"
            )

    for function in allowed_functions:
        if function not in found:
            raise RuntimeError(f"Definer function is missing: {function[0]}")


def check_token_logging_settings(cursor, role_user):
    # A role that sends a raw token as a bind parameter must not let the
    # server log it (design 20.7), and must not carry any other persistent
    # setting (SEC-V1-04D-R3). Every row of pg_db_role_setting that reaches
    # this role is read: its own rows in every database, and the database
    # default and ALTER ROLE ALL rows of this database. An error names a fixed
    # scope, never the name or value of an unapproved entry: the role can
    # store any text there.
    cursor.execute("""
        SELECT s.setrole <> 0,
               s.setdatabase = 0,
               d.datname IS NOT NULL AND d.datname = current_database(),
               s.setconfig
        FROM pg_db_role_setting AS s
        LEFT JOIN pg_database AS d
          ON d.oid = s.setdatabase
        WHERE s.setrole = (SELECT oid FROM pg_roles WHERE rolname = %s)
           OR (
               s.setrole = 0
               AND (
                   s.setdatabase = 0
                   OR d.datname = current_database()
               )
           )
    """, (role_user,))

    role_values = {}
    database_values = {}

    for is_role_row, all_databases, this_database, config in cursor.fetchall():
        if config is None:
            continue

        if not is_role_row:
            check_session_defaults(config)
            continue

        scope = "another database"
        if all_databases:
            scope = "all databases"
        elif this_database:
            scope = "this database"

        for entry in config:
            name, separator, value = entry.partition("=")

            if name not in TOKEN_LOGGING_SETTINGS:
                raise RuntimeError(
                    f"Runtime account has a role setting that is not approved "
                    f"({scope}). Manual review required"
                )

            if entry not in APPROVED_ROLE_SETTING_ENTRIES:
                raise RuntimeError(
                    f"Runtime account must have the role setting {name} = 0. "
                    f"An administrator must run ALTER ROLE ... SET {name} = 0"
                )

            if all_databases:
                role_values[name] = value
            elif this_database:
                database_values[name] = value

    # The value that a new connection to this database gets: a setting for
    # the role in this database wins over the setting of the role for all
    # databases (PostgreSQL's order).
    for name in TOKEN_LOGGING_SETTINGS:
        value = None

        if name in database_values:
            value = database_values[name]
        elif name in role_values:
            value = role_values[name]

        if value != "0":
            raise RuntimeError(
                f"Runtime account must have the role setting {name} = 0. "
                f"An administrator must run ALTER ROLE ... SET {name} = 0"
            )

    # Who can change the settings. log_parameter_max_length is a superuser
    # setting in PostgreSQL 16: the runtime account must not hold SET on it,
    # because then it could log its own parameters. A setting of the context
    # "user" (log_parameter_max_length_on_error) can be changed by any
    # session for itself, so the service checks the value of its own
    # connection right before every call that sends a token and refuses
    # without sending it (carelog/security/token_transport.py). Any other
    # context cannot be a role setting and is refused.
    cursor.execute("""
        SELECT name, context
        FROM pg_settings
        WHERE name = ANY(%s)
    """, (list(TOKEN_LOGGING_SETTINGS),))

    contexts = {}

    for name, context in cursor.fetchall():
        contexts[name] = context

    for name in TOKEN_LOGGING_SETTINGS:
        if name not in contexts:
            raise RuntimeError(f"The server does not know the setting {name}")

        context = contexts[name]

        if context == "superuser":
            cursor.execute(
                "SELECT has_parameter_privilege(%s, %s, 'SET')", (role_user, name)
            )

            if cursor.fetchone()[0]:
                raise RuntimeError(
                    f"Runtime account can change the setting {name}. "
                    "Manual review required"
                )

        elif context != "user":
            raise RuntimeError(
                f"Unexpected context of the setting {name}. Manual review required"
            )


def check_large_object_functions(cursor, role_user, label):
    # SEC-V1-04D-R4 (F-04D-9): nobody but the owner of a large object
    # function (the bootstrap superuser) may execute it in this database, and
    # lo_compat_privileges (which would switch off the checks on large
    # objects) is off. A server with another set of these functions needs a
    # review first. The signature in an error comes from the constant.
    cursor.execute("""
        SELECT p.proname,
               pg_get_function_identity_arguments(p.oid),
               p.proacl IS NULL
                   OR EXISTS (
                       SELECT 1
                       FROM aclexplode(p.proacl) AS a
                       WHERE a.grantee <> p.proowner
                         AND a.privilege_type = 'EXECUTE'
                   ),
               has_function_privilege(%s, p.oid, 'EXECUTE')
        FROM pg_proc AS p
        WHERE p.pronamespace = 'pg_catalog'::regnamespace
          AND (
              left(p.proname, 3) = 'lo_'
              OR p.proname = 'loread'
              OR p.proname = 'lowrite'
          )
        ORDER BY p.proname, 2
    """, (role_user,))

    found = []
    executable = []

    for name, argument_types, others_may_execute, can_execute in cursor.fetchall():
        function = (name, argument_types)
        found.append(function)

        if others_may_execute or can_execute:
            executable.append(function)

    if sorted(found) != sorted(LARGE_OBJECT_FUNCTIONS):
        raise RuntimeError(
            "Unexpected large object functions on this server. "
            "Manual review required"
        )

    for function in LARGE_OBJECT_FUNCTIONS:
        if function in executable:
            raise RuntimeError(
                f"{label} or PUBLIC can execute the large object function "
                f"{function[0]}({function[1]}). An administrator must revoke "
                "the large object functions from PUBLIC in this database"
            )

    cursor.execute("SELECT current_setting('lo_compat_privileges')")

    if cursor.fetchone()[0] != "off":
        raise RuntimeError("lo_compat_privileges must be off. Manual review required")

    cursor.execute("""
        SELECT COUNT(*)
        FROM pg_db_role_setting AS s
        CROSS JOIN LATERAL unnest(s.setconfig) AS e(entry)
        WHERE left(e.entry, 21) = 'lo_compat_privileges='
          AND (
              s.setdatabase = 0
              OR s.setdatabase = (
                  SELECT oid FROM pg_database WHERE datname = current_database()
              )
          )
    """)

    if cursor.fetchone()[0] != 0:
        raise RuntimeError("lo_compat_privileges must be off. Manual review required")


def check_session_defaults(config):
    # A database default or an ALTER ROLE ALL default of this database. Only
    # a listed setting with another value, or a refused setting, stops the
    # check; the name in the error comes from the constants above.
    for entry in config:
        name, separator, value = entry.partition("=")

        if name in REFUSED_SESSION_DEFAULTS:
            raise RuntimeError(
                f"Database default {name} is not allowed. Manual review required"
            )

        if name in APPROVED_SESSION_DEFAULTS:
            if value != APPROVED_SESSION_DEFAULTS[name]:
                raise RuntimeError(
                    f"Database default {name} is not the approved value. "
                    "Manual review required"
                )


def grant_runtime_permissions(cursor, role_user, owner_user, capability):
    privileges_by_table = get_runtime_privileges(capability)

    if role_user == MIGRATION_USER or role_user == owner_user:
        raise ValueError("A runtime account cannot be the migration or owner account")

    # F-R04: an inheriting verifier login gets nothing, not even the revokes
    # below. apply_runtime_permissions rolls the transaction back.
    check_runtime_inheritance(cursor, role_user, capability)

    # sql.Identifier quotes the account, table and column names safely.
    # The privilege, table and column names come only from the fixed
    # definitions above.
    user = sql.Identifier(role_user)
    owner = sql.Identifier(owner_user)

    # Remove earlier privileges first, so that only the listed ones remain.
    # Revoking a table privilege also revokes its column privileges.
    cursor.execute(
        sql.SQL("REVOKE ALL ON ALL TABLES IN SCHEMA public FROM {}").format(user)
    )
    cursor.execute(
        sql.SQL("REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM {}").format(user)
    )

    # A runtime account gets no default privileges on future objects of
    # the owner. Both the schema and the global defaults are removed.
    default_privileges = [
        "ALTER DEFAULT PRIVILEGES FOR ROLE {} IN SCHEMA public "
        "REVOKE ALL ON TABLES FROM {}",
        "ALTER DEFAULT PRIVILEGES FOR ROLE {} IN SCHEMA public "
        "REVOKE ALL ON SEQUENCES FROM {}",
        "ALTER DEFAULT PRIVILEGES FOR ROLE {} REVOKE ALL ON TABLES FROM {}",
        "ALTER DEFAULT PRIVILEGES FOR ROLE {} REVOKE ALL ON SEQUENCES FROM {}",
    ]

    for query in default_privileges:
        cursor.execute(sql.SQL(query).format(owner, user))

    for table, privileges in privileges_by_table.items():
        for privilege, columns in privileges.items():
            if privilege == "DELETE":
                query = sql.SQL("GRANT DELETE ON TABLE {} TO {}")
                cursor.execute(query.format(sql.Identifier(table), user))
                continue

            if privilege not in ("SELECT", "INSERT", "UPDATE"):
                raise ValueError("Invalid runtime privilege")

            column_names = []

            for column in columns:
                column_names.append(sql.Identifier(column))

            query = sql.SQL("GRANT " + privilege + " ({}) ON TABLE {} TO {}")
            cursor.execute(
                query.format(
                    sql.SQL(", ").join(column_names),
                    sql.Identifier(table),
                    user,
                )
            )

    grant_runtime_functions(cursor, role_user, owner_user, capability)


def grant_runtime_functions(cursor, role_user, owner_user, capability):
    # EXECUTE on the definer functions (v024): first everything is revoked,
    # then a capability of RUNTIME_FUNCTIONS gets USAGE on the schema and
    # EXECUTE on its functions. EXECUTE is never granted while a function is
    # still owned by the table owner (the inert state after the migration):
    # apply_definer_permissions must run first.
    functions = get_runtime_functions(capability)

    if not definer_schema_exists(cursor):
        if len(functions) > 0:
            raise RuntimeError(
                "Schema carelog_definer is missing. Run the migrations first"
            )
        return

    user = sql.Identifier(role_user)
    schema = sql.Identifier(DEFINER_SCHEMA)

    cursor.execute(
        sql.SQL("REVOKE ALL ON ALL FUNCTIONS IN SCHEMA {} FROM {}").format(schema, user)
    )
    cursor.execute(sql.SQL("REVOKE ALL ON SCHEMA {} FROM {}").format(schema, user))

    if len(functions) == 0:
        return

    for name, argument_types in functions:
        function_owner = get_definer_function_owner(cursor, name, argument_types)

        if function_owner is None:
            raise RuntimeError(f"Definer function is missing: {name}")

        if function_owner == owner_user or function_owner == MIGRATION_USER:
            raise RuntimeError(
                f"Definer function {name} is still owned by the table owner. "
                "Apply the definer permissions first"
            )

    cursor.execute(sql.SQL("GRANT USAGE ON SCHEMA {} TO {}").format(schema, user))

    for name, argument_types in functions:
        cursor.execute(
            sql.SQL("GRANT EXECUTE ON FUNCTION {} TO {}").format(
                get_function_signature(name, argument_types), user
            )
        )


def check_runtime_role(cursor, role_user):
    # A runtime account must be an ordinary login account.
    cursor.execute("""
        SELECT rolsuper, rolcreatedb, rolcreaterole, rolreplication, rolbypassrls
        FROM pg_roles
        WHERE rolname = %s
    """, (role_user,))

    result = cursor.fetchone()

    if result is None:
        raise RuntimeError("Runtime account is missing")

    for value in result:
        if value:
            raise RuntimeError(
                "Runtime account has excessive role attributes. "
                "Manual review required"
            )

    # A member of another role gets the privileges of that role. A role
    # that is a member of the account gives its own privileges to it.
    cursor.execute("""
        SELECT COUNT(*)
        FROM pg_auth_members AS m
        JOIN pg_roles AS r
          ON r.oid = m.member OR r.oid = m.roleid
        WHERE r.rolname = %s
    """, (role_user,))

    if cursor.fetchone()[0] != 0:
        raise RuntimeError(
            "Runtime account has role memberships. Manual review required"
        )

    check_no_role_membership(cursor, role_user, "Runtime account")

    # The owner of a table, function, schema or database can always change
    # it.
    cursor.execute("""
        SELECT
            (SELECT COUNT(*) FROM pg_class WHERE relowner = r.oid),
            (SELECT COUNT(*) FROM pg_proc WHERE proowner = r.oid),
            (SELECT COUNT(*) FROM pg_namespace WHERE nspowner = r.oid),
            (SELECT COUNT(*) FROM pg_database WHERE datdba = r.oid)
        FROM pg_roles AS r
        WHERE r.rolname = %s
    """, (role_user,))

    for count in cursor.fetchone():
        if count != 0:
            raise RuntimeError(
                "Runtime account owns database objects. Manual review required"
            )

    # SEC-V1-04D-R4: the owner of a large object can read, change and keep
    # it. The check never deletes one.
    cursor.execute("""
        SELECT COUNT(*)
        FROM pg_largeobject_metadata AS l
        JOIN pg_roles AS r
          ON r.oid = l.lomowner
        WHERE r.rolname = %s
    """, (role_user,))

    if cursor.fetchone()[0] != 0:
        raise RuntimeError(
            "Runtime account owns large objects. Manual review required"
        )

    # SEC-V1-04D-R4: GRANT SET ON PARAMETER (PostgreSQL 15+) to the account
    # or to PUBLIC would let it change a superuser setting, for example
    # log_parameter_max_length or lo_compat_privileges.
    cursor.execute("""
        SELECT COUNT(*)
        FROM pg_parameter_acl AS p
        CROSS JOIN LATERAL aclexplode(p.paracl) AS a
        WHERE a.grantee = 0
           OR a.grantee = (SELECT oid FROM pg_roles WHERE rolname = %s)
    """, (role_user,))

    if cursor.fetchone()[0] != 0:
        raise RuntimeError(
            "Runtime account or PUBLIC holds a parameter privilege. "
            "Manual review required"
        )

    # SEC-V1-04D-R4: a prepared transaction keeps its locks (the platform
    # guard, a fence) after the session of the account was terminated, so
    # the server must not allow them (a server prerequisite).
    cursor.execute("SELECT current_setting('max_prepared_transactions')")

    if cursor.fetchone()[0] != "0":
        raise RuntimeError(
            "The server allows prepared transactions. Manual review required"
        )

    # CREATE would allow new tables in the schema or new schemas.
    cursor.execute("""
        SELECT has_schema_privilege(%s, 'public', 'CREATE'),
               has_database_privilege(%s, current_database(), 'CREATE')
    """, (role_user, role_user))

    for value in cursor.fetchone():
        if value:
            raise RuntimeError(
                "Runtime account can create database objects. "
                "Manual review required"
            )


def check_no_role_membership(cursor, role_user, label):
    # A second, independent source for the membership check above
    # (DSQL-LIVE-03R): pg_has_role() resolves membership itself, so a
    # catalog that hides rows of pg_auth_members cannot make an account look
    # free of memberships. Every other role is checked in both directions;
    # an unreadable or empty role list is refused (fail closed). A superuser
    # counts as a member of every role without any grant, so the reverse
    # direction is not asked for one (it already has every privilege).
    cursor.execute("""
        SELECT r.rolname,
               pg_has_role(%s, r.oid, 'MEMBER'),
               CASE
                   WHEN r.rolsuper THEN FALSE
                   ELSE pg_has_role(r.oid, %s, 'MEMBER')
               END
        FROM pg_roles AS r
        WHERE r.rolname <> %s
        ORDER BY r.rolname
    """, (role_user, role_user, role_user))

    rows = cursor.fetchall()

    if len(rows) == 0:
        raise RuntimeError(
            f"{label}: the role catalog is empty. Manual review required"
        )

    for name, member_of, has_member in rows:
        if member_of is not False or has_member is not False:
            raise RuntimeError(
                f"{label} has a role membership. Manual review required"
            )


def check_runtime_inheritance(cursor, role_user, capability):
    # F-R04: the login of a capability in NOINHERIT_CAPABILITIES must be
    # NOINHERIT. The attribute is only read, never changed.
    if capability not in NOINHERIT_CAPABILITIES:
        return

    cursor.execute("""
        SELECT rolinherit
        FROM pg_roles
        WHERE rolname = %s
    """, (role_user,))

    result = cursor.fetchone()

    if result is None:
        raise RuntimeError("Runtime account is missing")

    if result[0] is not False:
        raise RuntimeError(
            "Runtime account must be a NOINHERIT login. Manual review required"
        )


def check_runtime_default_privileges(cursor, role_user):
    # Default privileges of any account must not give the runtime account
    # (or PUBLIC, grantee 0) privileges on tables (r) or sequences (S)
    # created later.
    cursor.execute("""
        SELECT a.grantee, d.defaclobjtype, a.privilege_type
        FROM pg_default_acl AS d
        CROSS JOIN LATERAL aclexplode(d.defaclacl) AS a
        WHERE (a.grantee = (SELECT oid FROM pg_roles WHERE rolname = %s)
               OR a.grantee = 0)
          AND d.defaclobjtype IN ('r', 'S')
        ORDER BY a.grantee, d.defaclobjtype, a.privilege_type
    """, (role_user,))

    result = cursor.fetchone()

    if result is not None:
        grantee, object_type, privilege = result

        if grantee == 0:
            receiver = "PUBLIC"
        else:
            receiver = "Runtime account"

        if object_type == "r":
            objects = "tables"
        else:
            objects = "sequences"

        raise RuntimeError(
            f"{receiver} has default privilege {privilege} on new {objects}. "
            "An administrator must remove it with ALTER DEFAULT PRIVILEGES. "
            "Manual review required"
        )


def check_runtime_grant_options(cursor, role_user):
    # The runtime account must not be able to pass privileges on. Check the
    # table ACLs and the column ACLs of the public tables.
    cursor.execute("""
        SELECT COUNT(*)
        FROM pg_class AS c
        CROSS JOIN LATERAL aclexplode(c.relacl) AS a
        WHERE c.relnamespace = 'public'::regnamespace
          AND c.relkind IN ('r', 'p')
          AND a.grantee = (SELECT oid FROM pg_roles WHERE rolname = %s)
          AND a.is_grantable
    """, (role_user,))

    table_grant_options = cursor.fetchone()[0]

    cursor.execute("""
        SELECT COUNT(*)
        FROM pg_attribute AS t
        JOIN pg_class AS c
          ON c.oid = t.attrelid
        CROSS JOIN LATERAL aclexplode(t.attacl) AS a
        WHERE c.relnamespace = 'public'::regnamespace
          AND c.relkind IN ('r', 'p')
          AND NOT t.attisdropped
          AND a.grantee = (SELECT oid FROM pg_roles WHERE rolname = %s)
          AND a.is_grantable
    """, (role_user,))

    column_grant_options = cursor.fetchone()[0]

    if table_grant_options != 0 or column_grant_options != 0:
        raise RuntimeError(
            "Runtime account has grant options. Manual review required"
        )


def check_runtime_view_permissions(cursor, role_user):
    # The runtime account has no privileges on user-defined views. Include
    # other schemas and use relation IDs so search_path cannot hide a view.
    cursor.execute("""
        SELECT c.oid, n.nspname, c.relname
        FROM pg_class AS c
        JOIN pg_namespace AS n ON n.oid = c.relnamespace
        WHERE c.relkind IN ('v', 'm')
          AND left(n.nspname, 3) <> 'pg_'
          AND n.nspname <> 'information_schema'
        ORDER BY n.nspname, c.relname
    """)

    for view_id, schema, view in cursor.fetchall():
        for privilege in TABLE_PRIVILEGES:
            cursor.execute(
                "SELECT has_table_privilege(%s, %s::oid, %s)",
                (role_user, view_id, privilege),
            )
            has_privilege = cursor.fetchone()[0]

            if not has_privilege and privilege in COLUMN_PRIVILEGES:
                cursor.execute(
                    "SELECT has_any_column_privilege(%s, %s::oid, %s)",
                    (role_user, view_id, privilege),
                )
                has_privilege = cursor.fetchone()[0]

            if has_privilege:
                raise RuntimeError(
                    f"Runtime account has excessive privilege: "
                    f"{privilege} on view {schema}.{view}. Manual review required"
                )


def check_runtime_table_columns(cursor, role_user, table, allowed_columns_by_privilege):
    # Every column of the table must have exactly the listed column
    # privileges. has_column_privilege() is also true when the privilege is
    # held for the whole table, so a table-wide grant is found as well. The
    # system columns (xmin, ctid and the others, attnum < 0) are checked too:
    # a column privilege can be granted on them, and none is allowed.
    cursor.execute("""
        SELECT a.attname
        FROM pg_attribute AS a
        WHERE a.attrelid = %s::regclass
          AND NOT a.attisdropped
        ORDER BY a.attnum
    """, (table,))

    columns = []

    for row in cursor.fetchall():
        columns.append(row[0])

    for column in columns:
        for privilege in COLUMN_PRIVILEGES:
            allowed_columns = allowed_columns_by_privilege.get(privilege, ())

            cursor.execute(
                "SELECT has_column_privilege(%s, %s, %s, %s)",
                (role_user, table, column, privilege),
            )
            has_privilege = cursor.fetchone()[0]

            if column in allowed_columns:
                if not has_privilege:
                    raise RuntimeError(
                        f"Runtime account is missing privilege: "
                        f"{privilege} on {table}.{column}"
                    )

            elif has_privilege:
                raise RuntimeError(
                    f"Runtime account has excessive privilege: "
                    f"{privilege} on {table}.{column}. Manual review required"
                )


def check_runtime_permissions(
    cursor, role_user, capability, *,
    definer_role=DEFINER_ROLE,
    definer_version=postgres_migrate.PROFILE_GRANT_GUARD_VERSION,
):
    # definer_role is the production DEFINER_ROLE: install.sh and the
    # services never pass it. Only tests pass the random definer role of
    # their own fixture (SEC-V1-04C).
    privileges_by_table = get_runtime_privileges(capability)
    functions = get_runtime_functions(capability)

    check_runtime_role(cursor, role_user)
    check_runtime_inheritance(cursor, role_user, capability)
    check_large_object_functions(cursor, role_user, "Runtime account")
    check_runtime_default_privileges(cursor, role_user)
    check_exact_table_privileges(cursor, role_user, privileges_by_table)
    check_definer_function_access(cursor, role_user, functions, "Runtime account")
    check_other_definer_functions(cursor, role_user, "Runtime account")

    # A capability that executes a definer function sends a raw token as a
    # bind parameter: the functions must be the reviewed ones (attributes,
    # bodies, owned by exactly definer_role with its exact shape and
    # privileges) and the server must not log the parameters of this
    # account.
    if len(functions) > 0:
        postgres_migrate.validate_definer_functions(
            cursor,
            definer_role=definer_role,
            version=definer_version,
        )

        # The migration check also accepts the inert state (owned by the
        # table owner). A runtime account must never execute a function in
        # that state, so here the owner must be exactly the definer role.
        for name, argument_types in functions:
            function_owner = get_definer_function_owner(cursor, name, argument_types)
            if function_owner != definer_role or function_owner == MIGRATION_USER:
                raise RuntimeError(
                    f"Definer function {name} is not owned by the definer role. "
                    "Manual review required"
                )

        check_token_logging_settings(cursor, role_user)


def check_exact_table_privileges(cursor, role_user, privileges_by_table):
    # Every table, view and sequence of the public schema: exactly the
    # listed column privileges and table DELETE, no grant option.
    cursor.execute("""
        SELECT tablename
        FROM pg_tables
        WHERE schemaname = 'public'
        ORDER BY tablename
    """)

    tables = []

    for row in cursor.fetchall():
        tables.append(row[0])

    for table in privileges_by_table:
        if table not in tables:
            raise RuntimeError(f"Runtime account table is missing: {table}")

    for table in tables:
        allowed = privileges_by_table.get(table, {})

        # Table-level privileges: only DELETE can be given for the whole
        # table. All others, including SELECT, INSERT and UPDATE, are
        # column privileges.
        for privilege in TABLE_PRIVILEGES:
            cursor.execute(
                "SELECT has_table_privilege(%s, %s, %s)",
                (role_user, table, privilege),
            )
            table_privilege = cursor.fetchone()[0]

            if privilege == "DELETE" and allowed.get("DELETE", False):
                if not table_privilege:
                    raise RuntimeError(
                        f"Runtime account is missing privilege: "
                        f"{privilege} on {table}"
                    )

            elif table_privilege:
                raise RuntimeError(
                    f"Runtime account has excessive privilege: "
                    f"{privilege} on {table}. Manual review required"
                )

        check_runtime_table_columns(cursor, role_user, table, allowed)

    check_runtime_view_permissions(cursor, role_user)
    check_runtime_grant_options(cursor, role_user)

    # Identity columns do not need sequence privileges. Changing a sequence
    # could break the id values of new rows.
    # The sequences come from pg_class (relkind 'S'), not from the view
    # pg_sequences, which Aurora DSQL does not provide: the same rows on
    # PostgreSQL, and one source for both engines (DSQL-LIVE-03R).
    cursor.execute(SEQUENCES_QUERY)

    sequences = []

    for row in cursor.fetchall():
        sequences.append(row[0])

    for sequence in sequences:
        cursor.execute(
            "SELECT has_sequence_privilege(%s, %s, 'USAGE, SELECT, UPDATE')",
            (role_user, sequence),
        )

        if cursor.fetchone()[0]:
            raise RuntimeError(
                f"Runtime account has privileges on sequence {sequence}. "
                "Manual review required"
            )


def apply_runtime_permissions(role_user, capability, database=None, *, password):
    if not password:
        raise ValueError("A password for carelog_migrator is required")

    connection = None
    cursor = None

    try:
        # The migration account owns the tables, so it can grant and
        # revoke their privileges.
        connection = get_postgres_connection(
            database=database,
            user=MIGRATION_USER,
            password=password,
        )

        cursor = connection.cursor()
        grant_runtime_permissions(cursor, role_user, MIGRATION_USER, capability)
        check_runtime_permissions(cursor, role_user, capability)
        connection.commit()

    except Exception:
        if connection is not None:
            connection.rollback()

        raise

    finally:
        if cursor is not None:
            cursor.close()

        if connection is not None:
            connection.close()
