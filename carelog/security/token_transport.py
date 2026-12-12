"""The way of a raw lifecycle token to the database (SEC-V1-04, design 20.7).

The definer functions of the activation boundary (migration v024) verify the
emailed invitation token and the activation process token INSIDE the database:
they compute the purpose-bound digest themselves, so a compromised activation
runtime cannot present a digest that it read or made. The raw 32 bytes of
the token therefore cross the trust boundary of the application. This is the
one bounded exception of invariant 7 (docs/security/account-lifecycle.md): a
raw lifecycle token may be sent to the database only as a bind parameter of
an approved definer function call, and only after require_safe_token_transport
passed on the SAME cursor, in the same transaction, right before the call.

Since SEC-V1-04F-R03C (unregistered candidate, finding F-03) the same rule
covers the raw session token of an invitation acceptance and of its replay:
the database verifies the session from the raw token, because a stored
session digest must never work as a proof.

require_safe_token_transport refuses with LifecycleUnavailableError (the
generic 503) and sends nothing unless all of these hold:

1. The cursor binds the parameters on the server (an exact psycopg.Cursor).
   A ClientCursor would merge the token into the SQL text, which the server
   can log and show in pg_stat_activity.
2. In production and staging, and when the runtime mode cannot be read, the
   connection is encrypted with TLS (ssl_in_use), uses sslmode verify-full
   and a pinned root certificate file (not "system"). Development and test
   may use a local server without TLS.
3. The server does not log bind parameters for this session:
   log_parameter_max_length and log_parameter_max_length_on_error are 0,
   debug_print_plan is off (a custom plan shows parameter values as
   constants), auto_explain.log_parameter_max_length is 0 if auto_explain is
   loaded, pgaudit.log_parameter is not on, and on Aurora DSQL
   dsql_audit.log_parameter is off. A value that cannot be read is refused.
4. The session is configured as the architecture expects (SEC-V1-04D-R3,
   findings F-04D-4 and F-04D-7): debug_print_parse and debug_print_rewritten
   are off (query trees in the server log), standard_conforming_strings is
   on (off breaks the call after the token left), the session and the open
   transaction are read write and READ COMMITTED (the service never sets a
   level; design 20.5), statement_timeout and
   idle_in_transaction_session_timeout are 0 and transaction_timeout is 0 or
   unknown (no service duration exists; a bounded one needs an approved
   change), the effective schemas are exactly pg_catalog and public (no
   temporary schema, no "$user" schema: the same transaction runs
   unqualified reads), the login role has no persistent role setting other
   than the two log_parameter_* = 0 entries, in any database, and this
   session inherited no other value from a role setting (pg_settings.source
   "user" or "database user").
   lock_timeout is not judged: the caller sets it for the transaction
   (set_local_lock_timeout) immediately before this check.

Role settings reach only NEW connections; a session SET reaches only its own
session. The values above are read from the session at the moment of the
call, so they cover both. The catalog count refuses a role setting that was
changed after the installation check, also on a connection opened before the
change, and the inherited count refuses a value that this connection took
from a role setting that was removed again before the call. A value that a
session sets for itself (source "session") is judged only for the settings
listed above; only the service's own code runs on its connection. Nothing here changes a setting: a wrong configuration is refused,
never repaired. The role can still change its own settings (a PostgreSQL
property): this detects and refuses, it does not prevent.

log_statement, log_min_duration_statement and log_min_error_statement log the
statement text, which holds only placeholders; the parameters they add are
governed by log_parameter_max_length. pg_stat_statements stores the text
with placeholders, never the parameters. The checks read the values of this
session, so also a value that the session changed for itself (the context of
log_parameter_max_length_on_error is "user") is refused. The role settings
are checked at installation by postgres_permissions.check_token_logging_settings.

Nothing here logs, stores or returns a token, and the errors are fixed codes.
"""

import psycopg

from carelog.config.errors import ConfigurationError
from carelog.config.runtime_mode import get_runtime_mode
from carelog.config.runtime_mode import is_production_mode
from carelog.database.repositories.select_token_logging_settings import (
    select_token_logging_settings,
)
from carelog.security.lifecycle_support import LifecycleUnavailableError

# Internal code of LifecycleUnavailableError: the token is not sent.
UNAVAILABLE_TOKEN_TRANSPORT = "token_transport"

REQUIRED_SSL_MODE = "verify-full"
SYSTEM_ROOT_CERTIFICATE = "system"

# The value each setting must have. A setting of an extension that is not
# loaded reads as None and is allowed only where None is listed.
REQUIRED_SETTINGS = (
    ("log_parameter_max_length", ("0",)),
    ("log_parameter_max_length_on_error", ("0",)),
    ("debug_print_plan", ("off",)),
    ("auto_explain.log_parameter_max_length", (None, "0")),
    ("pgaudit.log_parameter", (None, "off")),
    ("dsql_audit.log_parameter", (None, "off")),
    ("debug_print_parse", ("off",)),
    ("debug_print_rewritten", ("off",)),
    ("standard_conforming_strings", ("on",)),
    ("default_transaction_read_only", ("off",)),
    ("transaction_read_only", ("off",)),
    ("default_transaction_isolation", ("read committed",)),
    ("transaction_isolation", ("read committed",)),
    ("statement_timeout", ("0",)),
    ("idle_in_transaction_session_timeout", ("0",)),
    ("transaction_timeout", (None, "0")),
    ("effective_schemas", ("{pg_catalog,public}",)),
    ("unapproved_role_settings", ("0",)),
    ("inherited_role_settings", ("0",)),
)


def require_safe_token_transport(cursor: object) -> None:
    """Refuse (503) unless a raw token can be sent on this cursor now.

    Call it inside the transaction, on the cursor of the definer function
    call, immediately before that call. It sends no token.
    """
    safe = False
    if type(cursor) is psycopg.Cursor:
        if _uses_safe_connection(cursor.connection):
            safe = _has_safe_logging_settings(select_token_logging_settings(cursor))

    # Raise here, after the checks, with a fixed code.
    if not safe:
        raise LifecycleUnavailableError(UNAVAILABLE_TOKEN_TRANSPORT)


def _requires_tls() -> bool:
    """Tell whether the connection must be verified TLS (fail closed)."""
    mode = None
    failed = False
    try:
        mode = get_runtime_mode()
    except ConfigurationError:
        failed = True

    # A mode that cannot be read is never treated as development.
    if failed:
        return True
    return is_production_mode(mode)


def _uses_safe_connection(connection: object) -> bool:
    """Tell whether the connection protects the token on the network."""
    if not _requires_tls():
        return True

    if connection.pgconn.ssl_in_use is not True:
        return False

    parameters = connection.info.get_parameters()
    if parameters.get("sslmode") != REQUIRED_SSL_MODE:
        return False

    root_certificate = parameters.get("sslrootcert")
    if root_certificate is None:
        return False
    if root_certificate == "":
        return False
    if root_certificate == SYSTEM_ROOT_CERTIFICATE:
        return False
    return True


def _has_safe_logging_settings(settings: dict) -> bool:
    """Tell whether the server will not log the bind parameters."""
    for name, allowed_values in REQUIRED_SETTINGS:
        if name not in settings:
            return False
        if settings[name] not in allowed_values:
            return False
    return True
