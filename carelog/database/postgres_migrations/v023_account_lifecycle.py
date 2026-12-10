# The tables created by this migration. The migration runner validates and
# checks every one of them.
LIFECYCLE_TABLES = (
    "account_fences",
    "platform_guard",
    "platform_permissions",
    "platform_permission_revocations",
    "invitations",
    "invitation_consumptions",
    "invitation_revocations",
    "account_activations",
    "account_activation_completions",
    "password_resets",
    "password_reset_consumptions",
    "step_up_proofs",
    "step_up_proof_consumptions",
    "organization_provisioning_requests",
    "recovery_digest_keys",
)


# Why this migration exists (SEC-V1-04, docs/security/account-lifecycle.md):
# an account needs a life cycle that the database itself enforces, and the
# processes around it (invitation, activation, password reset, step-up proof,
# organization provisioning) need durable, single-use state that every
# instance of the application sees.
#
# 1. users.lifecycle_state (pending, active, deactivated) is tied to the
#    existing flag is_active by a CHECK constraint: an account is active if and
#    only if is_active is TRUE. Every statement that already checks
#    users.is_active therefore fails closed for a pending or deactivated
#    account without any change. Existing accounts keep their meaning: an
#    active account stays active, an inactive one becomes deactivated. After
#    this migration a plain INSERT into users is a pending, inactive account:
#    the defaults are changed to the fail-closed pair (is_active FALSE,
#    lifecycle_state 'pending').
# 2. account_fences is the account level write conflict (a fence, like the
#    fence_version of a membership, see v022): every change of the security
#    state of an identity writes its row first. An account without any
#    membership has no membership fence, so this row is the conflict point
#    for it. Every user gets one row (backfill below). A missing row makes a
#    security change fail closed, because the fence UPDATE must hit one row.
# 3. The lifecycle tables follow the append-only style of migrations 18 and 20:
#    a state is a marker row (consumption, revocation, completion), and a
#    unique constraint on the marker makes a token or a proof single use, also
#    for concurrent requests. No runtime capability gets UPDATE on a marker
#    table, and DELETE only for the expiry cleanup of the maintenance
#    capability (the markers go with their parent through ON DELETE CASCADE).
#    No trigger is used: the append-only rule is enforced by the privileges of
#    the runtime accounts (postgres_permissions.py), so the schema stays
#    portable to Aurora DSQL.
# 4. Only digests of tokens are stored, never a raw token, and no address or
#    device data. Expiry times are written from the database clock by the
#    repositories.
#
# 5. mfa_recovery_sets.material_version is the material version of the recovery
#    digest key (recovery_digest_keys) that made the digests of the set. A code
#    is redeemed only if the version of its set is the current (highest)
#    version of the key table, so after a rotation of the key a set of the old
#    key fails closed also if its revocation marker were lost (a restore), and
#    a runtime that still holds an old key can neither write nor redeem a set.
#    A set that exists before this migration was made with a key that is not
#    managed by this table: it gets version 0, which is never current. The
#    default is dropped afterwards, so every later insert must name the
#    version.
#
# Existing data. The migration only adds tables, one column to users and one
# column to mfa_recovery_sets. No row is deleted. The only rewritten rows are the inactive users, which get
# lifecycle_state 'deactivated'; their updated_at is kept (the trigger of
# users is disabled for that one statement and enabled again at once).
#
# This migration creates no trigger, no function and no advisory lock (see the
# DSQL notes of docs/security/account-lifecycle.md).


def lock_users(cursor):
    # No other connection may write users while the column and its
    # constraints are added and the fences are filled. The lock ends with the
    # migration transaction.
    cursor.execute("LOCK TABLE users IN ACCESS EXCLUSIVE MODE")


def change_users(cursor):
    # Every existing row first gets 'active', then the inactive ones are
    # corrected. The constraints are added after the correction, so they find
    # no inconsistent row.
    cursor.execute("""
        ALTER TABLE users
            ADD COLUMN lifecycle_state VARCHAR(16) NOT NULL DEFAULT 'active'
    """)

    # The correction is not an edit of the account, so updated_at stays.
    cursor.execute("ALTER TABLE users DISABLE TRIGGER trg_users_updated_at")
    cursor.execute("""
        UPDATE users
        SET lifecycle_state = 'deactivated'
        WHERE NOT is_active
    """)
    cursor.execute("ALTER TABLE users ENABLE TRIGGER trg_users_updated_at")

    cursor.execute("""
        ALTER TABLE users
            ADD CONSTRAINT chk_users_lifecycle_state
            CHECK (lifecycle_state IN ('pending', 'active', 'deactivated'))
    """)

    # An account is active if and only if is_active is TRUE.
    cursor.execute("""
        ALTER TABLE users
            ADD CONSTRAINT chk_users_lifecycle_active
            CHECK (
                (is_active AND lifecycle_state = 'active')
                OR (NOT is_active AND lifecycle_state <> 'active')
            )
    """)

    # The fail-closed defaults: a new row without values is a pending account
    # that cannot sign in.
    cursor.execute("ALTER TABLE users ALTER COLUMN is_active SET DEFAULT FALSE")
    cursor.execute("""
        ALTER TABLE users ALTER COLUMN lifecycle_state SET DEFAULT 'pending'
    """)


def change_recovery_sets(cursor):
    # Version 0 is the version of every set that exists now (see note 5). It
    # is never the current version of the key table (those start at 1).
    cursor.execute("""
        ALTER TABLE mfa_recovery_sets
            ADD COLUMN material_version INT NOT NULL DEFAULT 0
    """)
    cursor.execute("""
        ALTER TABLE mfa_recovery_sets ALTER COLUMN material_version DROP DEFAULT
    """)
    cursor.execute("""
        ALTER TABLE mfa_recovery_sets
            ADD CONSTRAINT chk_mfa_recovery_sets_material_version
            CHECK (material_version >= 0)
    """)


def create_fence_tables(cursor):
    # The account fence. fence_version only counts up, and a value above the
    # safe limit is refused by the constraint (fail closed).
    cursor.execute("""
        CREATE TABLE account_fences (
            user_id INT PRIMARY KEY REFERENCES users(id) ON DELETE RESTRICT,
            fence_version BIGINT NOT NULL DEFAULT 0,

            -- 4611686018427387904 is 2**62, the safe limit (see v021)
            CONSTRAINT chk_account_fences_version
                CHECK (fence_version >= 0 AND fence_version <= 4611686018427387904)
        )
    """)

    # One row for the whole deployment. Bootstrap of the first platform user,
    # activation of a bootstrap invitation and the revocation of invitations
    # without an organization write this row, so they run one after the
    # other. A normal row update takes the lock, so no advisory lock is
    # needed (they are not available on Aurora DSQL).
    cursor.execute("""
        CREATE TABLE platform_guard (
            id SMALLINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
            guard_version BIGINT NOT NULL DEFAULT 0,

            CONSTRAINT chk_platform_guard_single_row CHECK (id = 1),
            CONSTRAINT chk_platform_guard_version
                CHECK (guard_version >= 0 AND guard_version <= 4611686018427387904)
        )
    """)


def create_platform_tables(cursor):
    # A platform permission of an identity. A grant is a row, a revocation is
    # a marker row. sequence is the compare-and-set counter of one
    # (user, permission): a re-grant after a revocation is a new row with the
    # next number. The permission gives no right inside any organization.
    cursor.execute("""
        CREATE TABLE platform_permissions (
            id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
            user_id INT NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
            permission VARCHAR(48) NOT NULL,
            sequence INT NOT NULL,
            operator_reference VARCHAR(64) NOT NULL,
            granted_at TIMESTAMP NOT NULL
                DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'UTC'),

            CONSTRAINT uq_platform_permissions_user_permission_sequence
                UNIQUE (user_id, permission, sequence),
            CONSTRAINT chk_platform_permissions_permission
                CHECK (permission = 'organization-provisioning'),
            CONSTRAINT chk_platform_permissions_sequence
                CHECK (sequence >= 1)
        )
    """)

    cursor.execute("""
        CREATE TABLE platform_permission_revocations (
            id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
            permission_id BIGINT NOT NULL
                REFERENCES platform_permissions(id) ON DELETE RESTRICT,
            operator_reference VARCHAR(64) NOT NULL,
            revoked_at TIMESTAMP NOT NULL
                DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'UTC'),

            CONSTRAINT uq_platform_permission_revocations_permission_id
                UNIQUE (permission_id)
        )
    """)


def create_invitation_tables(cursor):
    # An offer of a membership (kind member) or of the first platform
    # permission (kind bootstrap) to an email address. It is not an identity.
    # Only the SHA-256 digest of the token is stored. email_key is a stored
    # column (not an expression index) so that Aurora DSQL can index it; it is
    # always written as lower(email).
    cursor.execute("""
        CREATE TABLE invitations (
            id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
            kind VARCHAR(16) NOT NULL,
            organization_id INT REFERENCES organizations(id) ON DELETE RESTRICT,
            email VARCHAR(254) NOT NULL,
            email_key VARCHAR(254) NOT NULL,
            role VARCHAR(16),
            invited_by_user_id INT REFERENCES users(id) ON DELETE RESTRICT,
            operator_reference VARCHAR(64),
            token_digest BYTEA NOT NULL,
            issued_at TIMESTAMP NOT NULL
                DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'UTC'),
            expires_at TIMESTAMP NOT NULL,

            CONSTRAINT uq_invitations_token_digest UNIQUE (token_digest),
            CONSTRAINT chk_invitations_kind
                CHECK (kind IN ('member', 'bootstrap')),
            CONSTRAINT chk_invitations_kind_fields
                CHECK (
                    (
                        kind = 'member'
                        AND organization_id IS NOT NULL
                        AND role IS NOT NULL
                        AND invited_by_user_id IS NOT NULL
                        AND operator_reference IS NULL
                    )
                    OR (
                        kind = 'bootstrap'
                        AND organization_id IS NULL
                        AND role IS NULL
                        AND invited_by_user_id IS NULL
                        AND operator_reference IS NOT NULL
                    )
                ),
            CONSTRAINT chk_invitations_role
                CHECK (role IN ('admin', 'worker')),
            CONSTRAINT chk_invitations_token_digest
                CHECK (octet_length(token_digest) = 32),
            CONSTRAINT chk_invitations_email_key
                CHECK (email_key = lower(email)),
            CONSTRAINT chk_invitations_expiry
                CHECK (expires_at > issued_at)
        )
    """)

    cursor.execute("""
        CREATE INDEX idx_invitations_organization_email_key
            ON invitations (organization_id, email_key)
    """)

    cursor.execute("""
        CREATE INDEX idx_invitations_expires_at ON invitations (expires_at)
    """)

    # A consumed invitation: redeemed by a new or pending identity, or
    # accepted by an existing one. The unique constraint makes an invitation
    # single use.
    cursor.execute("""
        CREATE TABLE invitation_consumptions (
            id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
            invitation_id BIGINT NOT NULL
                REFERENCES invitations(id) ON DELETE CASCADE,
            user_id INT NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
            mode VARCHAR(16) NOT NULL,
            consumed_at TIMESTAMP NOT NULL
                DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'UTC'),

            CONSTRAINT uq_invitation_consumptions_invitation_id
                UNIQUE (invitation_id),
            CONSTRAINT chk_invitation_consumptions_mode
                CHECK (mode IN ('redemption', 'acceptance'))
        )
    """)

    # A revoked invitation. It can never be removed.
    cursor.execute("""
        CREATE TABLE invitation_revocations (
            id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
            invitation_id BIGINT NOT NULL
                REFERENCES invitations(id) ON DELETE CASCADE,
            reason VARCHAR(16) NOT NULL,
            revoked_by_user_id INT REFERENCES users(id) ON DELETE RESTRICT,
            operator_reference VARCHAR(64),
            revoked_at TIMESTAMP NOT NULL
                DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'UTC'),

            CONSTRAINT uq_invitation_revocations_invitation_id
                UNIQUE (invitation_id),
            CONSTRAINT chk_invitation_revocations_reason
                CHECK (reason IN ('revoked', 'superseded', 'restored'))
        )
    """)


def create_activation_tables(cursor):
    # The process after a redeemed invitation: it is bound to the identity,
    # the invitation, the generation and the credential id and version, so a
    # security change of the identity ends it. The (user, generation) pair
    # points to an existing generation row (see v021). The credential id has a
    # foreign key here only: an activation is bound to a credential that
    # exists.
    cursor.execute("""
        CREATE TABLE account_activations (
            id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
            user_id INT NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
            invitation_id BIGINT NOT NULL
                REFERENCES invitations(id) ON DELETE RESTRICT,
            process_digest BYTEA NOT NULL,
            auth_generation BIGINT NOT NULL,
            credential_id INT NOT NULL
                REFERENCES password_credentials(id) ON DELETE RESTRICT,
            credential_version INT NOT NULL,
            issued_at TIMESTAMP NOT NULL
                DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'UTC'),
            expires_at TIMESTAMP NOT NULL,

            CONSTRAINT uq_account_activations_process_digest
                UNIQUE (process_digest),
            CONSTRAINT uq_account_activations_invitation_id
                UNIQUE (invitation_id),
            CONSTRAINT chk_account_activations_process_digest
                CHECK (octet_length(process_digest) = 32),
            CONSTRAINT chk_account_activations_expiry
                CHECK (expires_at > issued_at),

            FOREIGN KEY (user_id, auth_generation)
                REFERENCES account_auth_state (user_id, auth_generation)
                ON DELETE RESTRICT
                ON UPDATE RESTRICT
        )
    """)

    cursor.execute("""
        CREATE INDEX idx_account_activations_user_id
            ON account_activations (user_id)
    """)

    cursor.execute("""
        CREATE TABLE account_activation_completions (
            id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
            activation_id BIGINT NOT NULL
                REFERENCES account_activations(id) ON DELETE CASCADE,
            completed_at TIMESTAMP NOT NULL
                DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'UTC'),

            CONSTRAINT uq_account_activation_completions_activation_id
                UNIQUE (activation_id)
        )
    """)


def create_password_reset_tables(cursor):
    # A password reset request. credential_id has no foreign key on purpose,
    # like the challenges of v020: a replaced credential must not be blocked
    # by a reset, and the binding is compared when the reset is consumed.
    cursor.execute("""
        CREATE TABLE password_resets (
            id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
            user_id INT NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
            request_digest BYTEA NOT NULL,
            auth_generation BIGINT NOT NULL,
            credential_id INT NOT NULL,
            credential_version INT NOT NULL,
            issued_at TIMESTAMP NOT NULL
                DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'UTC'),
            expires_at TIMESTAMP NOT NULL,

            CONSTRAINT uq_password_resets_request_digest
                UNIQUE (request_digest),
            CONSTRAINT chk_password_resets_request_digest
                CHECK (octet_length(request_digest) = 32),
            CONSTRAINT chk_password_resets_expiry
                CHECK (expires_at > issued_at),

            FOREIGN KEY (user_id, auth_generation)
                REFERENCES account_auth_state (user_id, auth_generation)
                ON DELETE RESTRICT
                ON UPDATE RESTRICT
        )
    """)

    cursor.execute("""
        CREATE INDEX idx_password_resets_user_id ON password_resets (user_id)
    """)

    cursor.execute("""
        CREATE TABLE password_reset_consumptions (
            id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
            reset_id BIGINT NOT NULL
                REFERENCES password_resets(id) ON DELETE CASCADE,
            consumed_at TIMESTAMP NOT NULL
                DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'UTC'),

            CONSTRAINT uq_password_reset_consumptions_reset_id
                UNIQUE (reset_id)
        )
    """)


def create_step_up_tables(cursor):
    # A step-up proof: password and TOTP shown again in one request. It is
    # bound to the user, the session (it goes with its session), the
    # generation, the credential and the purpose of its single use.
    cursor.execute("""
        CREATE TABLE step_up_proofs (
            id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
            user_id INT NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
            session_id BIGINT NOT NULL
                REFERENCES sessions(id) ON DELETE CASCADE,
            purpose VARCHAR(32) NOT NULL,
            proof_digest BYTEA NOT NULL,
            auth_generation BIGINT NOT NULL,
            credential_id INT NOT NULL,
            credential_version INT NOT NULL,
            issued_at TIMESTAMP NOT NULL
                DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'UTC'),
            expires_at TIMESTAMP NOT NULL,

            CONSTRAINT uq_step_up_proofs_proof_digest UNIQUE (proof_digest),
            CONSTRAINT chk_step_up_proofs_purpose
                CHECK (
                    purpose IN (
                        'password-change',
                        'mfa-change',
                        'recovery-codes',
                        'organization-provision'
                    )
                ),
            CONSTRAINT chk_step_up_proofs_proof_digest
                CHECK (octet_length(proof_digest) = 32),
            CONSTRAINT chk_step_up_proofs_expiry
                CHECK (expires_at > issued_at),

            FOREIGN KEY (user_id, auth_generation)
                REFERENCES account_auth_state (user_id, auth_generation)
                ON DELETE RESTRICT
                ON UPDATE RESTRICT
        )
    """)

    cursor.execute("""
        CREATE INDEX idx_step_up_proofs_session_id
            ON step_up_proofs (session_id)
    """)

    cursor.execute("""
        CREATE TABLE step_up_proof_consumptions (
            id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
            proof_id BIGINT NOT NULL
                REFERENCES step_up_proofs(id) ON DELETE CASCADE,
            consumed_at TIMESTAMP NOT NULL
                DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'UTC'),

            CONSTRAINT uq_step_up_proof_consumptions_proof_id
                UNIQUE (proof_id)
        )
    """)


def create_provisioning_tables(cursor):
    # One row per provisioned organization: the replay key of the founder.
    # The unique constraint makes a request key single use per founder.
    cursor.execute("""
        CREATE TABLE organization_provisioning_requests (
            id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
            requested_by_user_id INT NOT NULL
                REFERENCES users(id) ON DELETE RESTRICT,
            request_key UUID NOT NULL,
            request_digest BYTEA NOT NULL,
            organization_id INT NOT NULL
                REFERENCES organizations(id) ON DELETE RESTRICT,
            created_at TIMESTAMP NOT NULL
                DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'UTC'),

            CONSTRAINT uq_organization_provisioning_requests_user_key
                UNIQUE (requested_by_user_id, request_key),
            CONSTRAINT chk_organization_provisioning_requests_digest
                CHECK (octet_length(request_digest) = 32)
        )
    """)

    cursor.execute("""
        CREATE INDEX idx_organization_provisioning_requests_user_created
            ON organization_provisioning_requests (requested_by_user_id, created_at)
    """)


def create_recovery_key_table(cursor):
    # The wrapped key of the recovery code digester (see the key design of
    # the account lifecycle). Only the wrapped key and the data to unwrap it
    # are stored, never the key itself.
    cursor.execute("""
        CREATE TABLE recovery_digest_keys (
            id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
            material_version INT NOT NULL,
            provider_id VARCHAR(128) NOT NULL,
            kek_id VARCHAR(256) NOT NULL,
            kek_version INT NOT NULL,
            dek_id BYTEA NOT NULL,
            wrapped_key BYTEA NOT NULL,
            operator_reference VARCHAR(64) NOT NULL,
            created_at TIMESTAMP NOT NULL
                DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'UTC'),

            CONSTRAINT uq_recovery_digest_keys_material_kek
                UNIQUE (material_version, kek_id, kek_version),
            CONSTRAINT chk_recovery_digest_keys_material_version
                CHECK (material_version >= 1),
            CONSTRAINT chk_recovery_digest_keys_dek_id
                CHECK (octet_length(dek_id) = 16)
        )
    """)


def create_tables(cursor):
    create_fence_tables(cursor)
    create_platform_tables(cursor)
    create_invitation_tables(cursor)
    create_activation_tables(cursor)
    create_password_reset_tables(cursor)
    create_step_up_tables(cursor)
    create_provisioning_tables(cursor)
    create_recovery_key_table(cursor)


def backfill_account_fences(cursor):
    # Every existing account gets its fence row. The count is checked, so an
    # account without a fence can never remain.
    cursor.execute("""
        INSERT INTO account_fences (user_id)
        SELECT id
        FROM users
        ORDER BY id
    """)

    cursor.execute("SELECT COUNT(*) FROM users")
    user_count = cursor.fetchone()[0]

    cursor.execute("SELECT COUNT(*) FROM account_fences")
    fence_count = cursor.fetchone()[0]

    if user_count != fence_count:
        raise RuntimeError(
            "Migration 23 was not applied: the number of account fences "
            "does not match the number of users."
        )


def upgrade(cursor):
    # Everything runs in the one transaction of the migration runner, so a
    # failed or interrupted migration leaves nothing partial.
    lock_users(cursor)
    change_users(cursor)
    change_recovery_sets(cursor)
    create_tables(cursor)
    backfill_account_fences(cursor)

    # The single guard row.
    cursor.execute("INSERT INTO platform_guard (id) VALUES (1)")
