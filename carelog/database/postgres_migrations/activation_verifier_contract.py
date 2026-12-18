"""The combined pinned contract of the activation verifier (registered as v025).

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

# The runtime matrix of migration v025 (F-R04, SEC-V1-04F). The process
# pre-read belongs to the verifier, which already carries the raw process
# token; the activation login never receives a process token. Acceptance
# stays an activation capability: the database verifies the raw invitation
# and session tokens itself, so no verifier trust is needed, and the
# invitation pre-read needs the raw invitation token. The legacy acceptance
# and completion of v024 are executable by no runtime role (F-03), and
# neither login holds a table privilege (F-05).
VERIFIER_ROLE = "carelog_activation_verifier"
REDEMPTION_FUNCTION = ("redeem_invitation", "bytea, text, text, bytea, integer")
LEGACY_COMPLETION = ("complete_account_activation", "bytea, bigint, bigint, integer, bytea[]")
LEGACY_ACCEPTANCE = ("accept_invitation", "bytea, integer, bytea")
INVITATION_SUMMARY_FUNCTION = ("read_invitation_summary", "bytea")
PROCESS_READ_FUNCTION = ("read_activation_process", "bytea")
if read_sql.FUNCTIONS != (INVITATION_SUMMARY_FUNCTION, PROCESS_READ_FUNCTION):
    raise RuntimeError("Unexpected activation verifier read functions")
VERIFIER_FUNCTIONS = (REDEMPTION_FUNCTION,) + mfa_sql.FUNCTIONS + (PROCESS_READ_FUNCTION,)
ACTIVATION_FUNCTIONS = session_sql.FUNCTIONS + (INVITATION_SUMMARY_FUNCTION,)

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
