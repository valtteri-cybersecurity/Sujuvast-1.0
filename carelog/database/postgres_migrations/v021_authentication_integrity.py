# Why this migration exists (SEC-V1-01, open findings of SEC-14): the checks
# of the repositories do not protect against a runtime account that writes
# SQL itself. Three facts of the authentication state are therefore moved into
# the database, where no runtime account can bypass them:
#
# 1. A generation is always below the safe limit of the application
#    (2**62, MAX_SAFE_GENERATION of the session service). A value near the
#    BIGINT maximum would make the next generation overflow, and "revoke all
#    sessions" could then no longer append one.
# 2. The generation ledger is a gap free chain: generation g > 1 can only be
#    stored if generation g - 1 of the same user exists. The column
#    previous_generation is computed by the database (GENERATED ALWAYS), so a
#    writer cannot choose it, and a foreign key points it to the row of the
#    previous generation. With the unique constraint on (user_id,
#    auth_generation), any writer can only append MAX + 1: it cannot jump to a
#    huge value, and it cannot lower or replace a generation.
# 3. A session and an MFA challenge are bound to an EXISTING generation row of
#    the SAME user (a composite foreign key). A session with a future
#    generation can no longer be stored, so it can never become valid later
#    when the generation of the account reaches that value.
#
# Older history. Before v018 an account had ONE state row whose generation was
# raised in place, and v018 kept that row: an upgraded account can have only
# generation 4, for example, and old sessions with generation 1. The migration
# fills the missing history rows 1 .. MAX - 1 of such an account. This changes
# no security state: the current generation (MAX) stays the same, a session
# with an older generation stays stale, and every row is an append-only INSERT.
# The created_at of a filled row is the time of the migration. More than
# MAX_FILLED_ROWS missing rows cannot come from normal use (one step per
# security change), so the migration then stops for a manual review instead of
# writing a huge number of rows.
#
# No other row is changed or deleted. If a session or a challenge has a
# generation ABOVE the current generation of its account (the SEC-14 finding),
# adding the foreign key fails and the whole migration is rolled back: those
# rows must be examined by hand. This fails closed.
#
# The constraints do not prove that a second factor was checked: the database
# cannot verify a TOTP code. They limit what a compromised runtime account can
# write. The separation of the runtime privileges is in postgres_permissions.
#
# Aurora DSQL: foreign keys and generated columns are not assumed to be
# supported there, so this migration needs a review (and the same rules as
# application checks or a different schema) before it is used on that
# database. No trigger, function or row level security is used.

# The safe limit of a generation. It is the same as MAX_SAFE_GENERATION of
# carelog.security.session_service.
SAFE_GENERATION_LIMIT = 4611686018427387904

# The most missing history rows that are filled, in all accounts together.
MAX_FILLED_ROWS = 100000

HISTORY_ERROR = "Generation history is too long to fill: manual review required"


def lock_tables(cursor):
    # No other connection may write these tables while the constraints are
    # added and the existing rows are checked. The lock ends with the
    # migration transaction.
    cursor.execute("""
        LOCK TABLE account_auth_state, sessions, mfa_challenges
            IN ACCESS EXCLUSIVE MODE
    """)


def change_account_auth_state(cursor):
    # 4611686018427387904 is SAFE_GENERATION_LIMIT (2**62).
    cursor.execute("""
        ALTER TABLE account_auth_state
            ADD CONSTRAINT chk_account_auth_state_safe_generation
            CHECK (auth_generation < 4611686018427387904)
    """)

    fill_generation_history(cursor)

    # NULL for generation 1, which has no previous generation. A foreign key
    # with a NULL column is not checked (MATCH SIMPLE).
    cursor.execute("""
        ALTER TABLE account_auth_state
            ADD COLUMN previous_generation BIGINT
            GENERATED ALWAYS AS (NULLIF(auth_generation - 1, 0)) STORED
    """)

    cursor.execute("""
        ALTER TABLE account_auth_state
            ADD CONSTRAINT fk_account_auth_state_previous_generation
            FOREIGN KEY (user_id, previous_generation)
            REFERENCES account_auth_state (user_id, auth_generation)
            ON DELETE RESTRICT
            ON UPDATE RESTRICT
    """)


def fill_generation_history(cursor):
    # The number of missing rows: per account, MAX minus the number of rows.
    # The unique constraint guarantees that the rows are distinct values
    # 1 .. MAX, so this is exact. NUMERIC, so a huge value cannot overflow.
    cursor.execute("""
        SELECT COALESCE(SUM(h.highest::NUMERIC - h.row_count), 0)
        FROM (
            SELECT MAX(auth_generation) AS highest, COUNT(*) AS row_count
            FROM account_auth_state
            GROUP BY user_id
        ) AS h
    """)
    missing = cursor.fetchone()[0]

    if missing > MAX_FILLED_ROWS:
        raise RuntimeError(HISTORY_ERROR)

    # Only missing generations below the current one of the same account.
    cursor.execute("""
        INSERT INTO account_auth_state (user_id, auth_generation)
        SELECT h.user_id, g.generation
        FROM (
            SELECT user_id, MAX(auth_generation) AS highest
            FROM account_auth_state
            GROUP BY user_id
        ) AS h
        CROSS JOIN LATERAL generate_series(1, h.highest - 1) AS g(generation)
        WHERE NOT EXISTS (
            SELECT 1
            FROM account_auth_state AS a
            WHERE a.user_id = h.user_id
              AND a.auth_generation = g.generation
        )
    """)


def bind_to_generation(cursor):
    cursor.execute("""
        ALTER TABLE sessions
            ADD CONSTRAINT fk_sessions_user_generation
            FOREIGN KEY (user_id, auth_generation)
            REFERENCES account_auth_state (user_id, auth_generation)
            ON DELETE RESTRICT
            ON UPDATE RESTRICT
    """)

    cursor.execute("""
        ALTER TABLE mfa_challenges
            ADD CONSTRAINT fk_mfa_challenges_user_generation
            FOREIGN KEY (user_id, auth_generation)
            REFERENCES account_auth_state (user_id, auth_generation)
            ON DELETE RESTRICT
            ON UPDATE RESTRICT
    """)


def upgrade(cursor):
    # Everything runs in the one transaction of the migration runner, so a
    # failed migration leaves nothing partial.
    lock_tables(cursor)
    change_account_auth_state(cursor)
    bind_to_generation(cursor)
