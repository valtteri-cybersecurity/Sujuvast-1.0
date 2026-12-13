# PROFILE-02: the customer profile type of a client row.
#
# NOT REGISTERED. This is a migration proposal. postgres_migrate.py does not
# run it. Version 25 is F-R04 of SEC-V1-04 (numbering option B), so this file
# is version 26 and can be registered only on top of v023, v024 and v025.
# Registration also needs the column in the validator's expected columns and
# the CHECK in its expected constraints, or validation fails. Never apply
# this file by hand to a real database.
#
# Only the person profile (the current name model) may be stored. The CHECK
# refuses alias rows and every unknown value, and NOT NULL refuses a missing
# value. The default keeps the current insert statements working. Both the
# CHECK and the default are changed by the later migration that adds the
# encrypted alias storage; no default remains after it.
#
# Existing rows get 'person' from the column default, so no UPDATE runs on
# them: no trigger fires and updated_at does not change.
#
# Aurora DSQL: this statement is not verified there. Check the current DSQL
# ALTER TABLE limits first; a CHECK added with ADD CONSTRAINT needs NOT VALID
# and a separate asynchronous validation.

PROFILE_TYPE_COLUMN = ("text", "NO", "'person'::text")
PROFILE_TYPE_CHECK = "CHECK ((profile_type = 'person'::text))"

COLUMN_ERROR = "Invalid column: clients.profile_type"
CHECK_ERROR = "Invalid constraint: chk_clients_profile_type"


def upgrade(cursor):
    cursor.execute("""
        ALTER TABLE clients
            ADD COLUMN profile_type TEXT NOT NULL DEFAULT 'person'
            CONSTRAINT chk_clients_profile_type
                CHECK (profile_type = 'person')
    """)


def validate(cursor):
    # Raises RuntimeError unless the column and the constraint are exactly
    # the ones that upgrade() creates.
    cursor.execute("""
        SELECT data_type, is_nullable, column_default
        FROM information_schema.columns
        WHERE table_schema = current_schema()
          AND table_name = 'clients'
          AND column_name = 'profile_type'
    """)
    if cursor.fetchall() != [PROFILE_TYPE_COLUMN]:
        raise RuntimeError(COLUMN_ERROR)

    cursor.execute("""
        SELECT pg_get_constraintdef(oid), convalidated
        FROM pg_constraint
        WHERE conrelid = 'clients'::regclass
          AND conname = 'chk_clients_profile_type'
    """)
    if cursor.fetchall() != [(PROFILE_TYPE_CHECK, True)]:
        raise RuntimeError(CHECK_ERROR)
