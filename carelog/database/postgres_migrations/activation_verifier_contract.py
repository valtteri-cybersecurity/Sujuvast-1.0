"""The combined pinned contract of the unregistered activation verifier candidate.

One place for the extra definer functions of R03B (MFA), R03C (session proof)
and R03D (bounded reads), so the checks of postgres_permissions.py,
postgres_migrate.py and the candidate never keep their own copies of the
lists.
"""

from carelog.database.postgres_migrations import activation_verifier_mfa_sql as mfa_sql
from carelog.database.postgres_migrations import activation_verifier_read_sql as read_sql
from carelog.database.postgres_migrations import activation_verifier_session_sql as session_sql

DEFINITIONS = mfa_sql.DEFINITIONS + session_sql.DEFINITIONS + read_sql.DEFINITIONS
FUNCTIONS = mfa_sql.FUNCTIONS + session_sql.FUNCTIONS + read_sql.FUNCTIONS

EXPECTED_FUNCTIONS = {}
for _source in (
    mfa_sql.EXPECTED_FUNCTIONS,
    session_sql.EXPECTED_FUNCTIONS,
    read_sql.EXPECTED_FUNCTIONS,
):
    for _name, _expected in _source.items():
        if _name in EXPECTED_FUNCTIONS:
            raise RuntimeError("Duplicate activation verifier function")
        EXPECTED_FUNCTIONS[_name] = _expected

# The extra definer column privileges of the candidate. The session functions
# read only columns that DEFINER_PRIVILEGES already grants (the v024
# acceptance reads the same ones), so only the MFA and read additions exist.
ADDITIONAL_PRIVILEGES_SOURCES = (
    mfa_sql.ADDITIONAL_PRIVILEGES,
    read_sql.ADDITIONAL_PRIVILEGES,
)


def definer_privileges(baseline):
    merged = dict(baseline)
    for source in ADDITIONAL_PRIVILEGES_SOURCES:
        for table, additions in source.items():
            existing = dict(merged.get(table, {}))
            for operation, columns in additions.items():
                existing[operation] = existing.get(operation, ()) + columns
            merged[table] = existing
    return merged
