"""Retention cleanup of the account lifecycle records (SEC-V1-04 review).

    python -m carelog.security.lifecycle_maintenance cleanup-expired-records [--batch-limit N]

Why. Invitations (they hold an email address), activation processes, password
resets, step-up proofs, sessions and one-time tokens are personal data with a
purpose that ends. Their rows have an expiry time, and a record is useless
after it. Without a job that removes them they would stay for ever, so this
module is the one place that removes them (data minimization).

What is removed, by the database account "carelog_auth_maintenance" (the
"auth_maintenance" capability, which can only see the end times of these rows
and delete them):

- sessions and one-time tokens that expired (the markers of a removed row go
  with it through ON DELETE CASCADE),
- activation processes, invitations, password resets and step-up proofs that
  expired more than LifecyclePolicy.lifecycle_retention ago (30 days). An
  invitation that an activation process still refers to is never removed (the
  foreign key is RESTRICT and the statement skips it), so nothing that is still
  security relevant is deleted.

How it stays safe.

- The cutoff comes from the CLOCK OF THE DATABASE (CURRENT_TIMESTAMP minus the
  retention), never from the machine that runs the job.
- The work is bounded: at most batch_limit rows of each kind per transaction
  (a transaction of a distributed database has a row limit), and at most
  MAX_ROUNDS transactions per run. Every round has its own short connection.
  A run that stops at the bound is continued by the next run.
- The job needs only the maintenance capability. It cannot read an address, a
  digest or a token, and it writes nothing but the removals.
- A record that is removed can never be used again: it was expired. A restored
  backup is handled by the restore procedure (quarantine-lifecycle-after-
  restore revokes every open invitation before traffic is opened).

Schedule. There is no background thread and no timer in the application
process: the application stays stateless and serverless-ready. An EXTERNAL
scheduler (cron, a systemd timer, a scheduled container task) runs the command
above, for example once an hour. A missed run only delays the removal. The
command is idempotent and safe to run twice at the same time (the second run
finds fewer rows).

Output and exit codes (as the operator commands). ONE line
"result=<fixed code>" followed by "name=<number>" pairs, never a value of a
record. 0 done, 2 invalid argument, 4 unavailable (also production and staging:
the approved workload credential provider and the approved lifecycle policy of
those modes do not exist yet, so the command refuses there). The database
password is read from CARELOG_LIFECYCLE_CLEANUP_DB_PASSWORD at the moment of
each connection and is never kept, printed or logged. The name has neither
MIGRAT nor MAINTENANCE on purpose: the settings of the database refuse an
environment that holds a variable with such a name.
"""

import argparse
import logging
import os
import sys
from collections.abc import Callable
from collections.abc import Mapping
from typing import TextIO

from carelog.config.errors import ConfigurationError
from carelog.config.runtime_mode import get_runtime_mode
from carelog.config.runtime_mode import is_production_mode
from carelog.database.postgres_connection import get_postgres_connection
from carelog.database.repositories.delete_expired_auth_records import (
    ONE_TIME_TOKEN_LIMIT,
)
from carelog.database.repositories.delete_expired_auth_records import SESSION_LIMIT
from carelog.database.repositories.delete_expired_auth_records import (
    delete_expired_auth_records,
)
from carelog.database.repositories.delete_expired_lifecycle_records import (
    ACTIVATION_LIMIT,
)
from carelog.database.repositories.delete_expired_lifecycle_records import (
    INVITATION_LIMIT,
)
from carelog.database.repositories.delete_expired_lifecycle_records import (
    PASSWORD_RESET_LIMIT,
)
from carelog.database.repositories.delete_expired_lifecycle_records import (
    STEP_UP_PROOF_LIMIT,
)
from carelog.database.repositories.delete_expired_lifecycle_records import (
    delete_expired_lifecycle_records,
)
from carelog.database.repositories.select_lifecycle_cutoff import (
    select_lifecycle_cutoff,
)
from carelog.database.repositories.set_local_lock_timeout import (
    set_local_lock_timeout,
)
from carelog.security.lifecycle_policy import DEVELOPMENT_LIFECYCLE_POLICY
from carelog.security.lifecycle_policy import LifecyclePolicy
from carelog.security.lifecycle_policy import require_lifecycle_policy
from carelog.security.session_policy import DEVELOPMENT_POLICY
from carelog.security.session_policy import SessionPolicy
from carelog.security.session_service import SessionUnavailableError
from carelog.security.session_service import _run_with_retries

LOGGER = logging.getLogger(__name__)

CLEANUP_ACCOUNT = "carelog_auth_maintenance"
CLEANUP_PASSWORD_VARIABLE = "CARELOG_LIFECYCLE_CLEANUP_DB_PASSWORD"

COMMAND_CLEANUP = "cleanup-expired-records"

# Rows of each kind per transaction, and transactions per run. Together they
# bound what one run removes (a run that stops at the bound is continued by the
# next one).
DEFAULT_BATCH_LIMIT = 100
MAX_BATCH_LIMIT = 250
MAX_ROUNDS = 40

# The longest wait of a cleanup round for one lock (SEC-V1-04D-R4B), in
# milliseconds. A longer wait ends the round with SQLSTATE 55P03: the round is
# rolled back, the run ends as unavailable (never retried) and the next run
# continues. Background work yields to the auth writes that hold the rows.
CLEANUP_LOCK_TIMEOUT_MS = 5000

# The kinds of record that a run counts, in a fixed order.
CLEANUP_KINDS = (
    "sessions",
    "one_time_tokens",
    "account_activations",
    "invitations",
    "password_resets",
    "step_up_proofs",
)

# F36: the cap of each kind per round (the repositories never remove more,
# so one round stays below the transaction row limit of Aurora DSQL). A kind
# that reached its effective limit may have more rows for the next round.
KIND_CAPS = {
    "sessions": SESSION_LIMIT,
    "one_time_tokens": ONE_TIME_TOKEN_LIMIT,
    "account_activations": ACTIVATION_LIMIT,
    "invitations": INVITATION_LIMIT,
    "password_resets": PASSWORD_RESET_LIMIT,
    "step_up_proofs": STEP_UP_PROOF_LIMIT,
}

EXIT_REFUSED = 2
EXIT_UNAVAILABLE = 4

RESULT_DONE = "result=done"
RESULT_INVALID_ARGUMENT = "result=invalid-argument"
RESULT_UNAVAILABLE = "result=unavailable"

ARGUMENT_ERROR = "invalid lifecycle cleanup argument"


def run_lifecycle_cleanup(
    connect_auth_maintenance: Callable,
    batch_limit: int = DEFAULT_BATCH_LIMIT,
    lifecycle_policy: LifecyclePolicy = DEVELOPMENT_LIFECYCLE_POLICY,
    policy: SessionPolicy = DEVELOPMENT_POLICY,
    max_rounds: int = MAX_ROUNDS,
) -> dict:
    """Remove the expired lifecycle records. Returns the number of each kind.

    connect_auth_maintenance opens a connection of the "auth_maintenance"
    capability. batch_limit is the number of rows of each kind that one
    transaction removes (1 to MAX_BATCH_LIMIT). The run repeats while a
    transaction removed a full batch of any kind, at most max_rounds times
    (1 to MAX_ROUNDS). The result also has "rounds", the number of
    transactions that ran. In production and staging the lifecycle policy is
    not approved, so this raises ConfigurationError before any connection is
    made. A database failure, also a connection factory that fails (with a
    ConfigurationError too), raises SessionUnavailableError like every other
    transaction of the session services (what was removed before stays
    removed: every round is its own transaction).
    """
    _check_arguments(connect_auth_maintenance, batch_limit, policy, max_rounds)
    lifecycle = require_lifecycle_policy(lifecycle_policy)
    retention_seconds = int(lifecycle.lifecycle_retention.total_seconds())

    totals = {}
    for kind in CLEANUP_KINDS:
        totals[kind] = 0

    rounds = 0
    while rounds < max_rounds:
        rounds += 1
        counts = _run_one_round(
            connect_auth_maintenance, batch_limit, retention_seconds, policy
        )

        more = False
        for kind in CLEANUP_KINDS:
            totals[kind] = totals[kind] + counts[kind]
            if counts[kind] >= effective_limit(batch_limit, kind):
                more = True
        if not more:
            break

    totals["rounds"] = rounds
    return totals


def effective_limit(batch_limit: int, kind: str) -> int:
    """Return the most rows of a kind that one round can remove."""
    cap = KIND_CAPS[kind]
    if batch_limit < cap:
        return batch_limit
    return cap


def _run_one_round(
    connect_auth_maintenance: Callable,
    batch_limit: int,
    retention_seconds: int,
    policy: SessionPolicy,
) -> dict:
    # One short transaction with its own connection.
    def work(cursor: object) -> tuple:
        # Bounded wait (SEC-V1-04D-R4B): 55P03 -> rollback -> unavailable,
        # never retried.
        set_local_lock_timeout(cursor, CLEANUP_LOCK_TIMEOUT_MS)

        # The cutoff is read from the database clock inside the transaction
        # that uses it.
        cutoff = select_lifecycle_cutoff(cursor, retention_seconds)
        counts = {}

        # Sessions and one-time tokens end at their expiry time.
        ended = delete_expired_auth_records(cursor, batch_limit)
        counts["sessions"] = ended["sessions"]
        counts["one_time_tokens"] = ended["one_time_tokens"]

        # The lifecycle records go after their retention.
        old = delete_expired_lifecycle_records(cursor, cutoff, batch_limit)
        counts["account_activations"] = old["account_activations"]
        counts["invitations"] = old["invitations"]
        counts["password_resets"] = old["password_resets"]
        counts["step_up_proofs"] = old["step_up_proofs"]
        return (counts, True)

    return _run_with_retries(connect_auth_maintenance, work, policy.max_issue_attempts)


def _check_arguments(
    connect_auth_maintenance: object,
    batch_limit: object,
    policy: object,
    max_rounds: object,
) -> None:
    valid = True
    if not callable(connect_auth_maintenance):
        valid = False
    elif type(batch_limit) is not int:
        valid = False
    elif batch_limit < 1:
        valid = False
    elif batch_limit > MAX_BATCH_LIMIT:
        valid = False
    elif type(policy) is not SessionPolicy:
        valid = False
    elif type(max_rounds) is not int:
        valid = False
    elif max_rounds < 1:
        valid = False
    elif max_rounds > MAX_ROUNDS:
        valid = False

    # Raise here, outside of any except block.
    if not valid:
        raise ValueError(ARGUMENT_ERROR)


# THE COMMAND LINE


class _QuietParser(argparse.ArgumentParser):
    """An argument parser that never prints the value of a wrong argument."""

    def error(self, message: str) -> None:
        # The message of argparse can quote an argument, so it is dropped.
        raise _ArgumentProblem()


class _ArgumentProblem(Exception):
    """The arguments are not valid. It has no message on purpose."""


def build_parser() -> argparse.ArgumentParser:
    """Return the parser of the command."""
    parser = _QuietParser(
        prog="python -m carelog.security.lifecycle_maintenance",
        add_help=False,
        allow_abbrev=False,
    )
    commands = parser.add_subparsers(dest="command", parser_class=_QuietParser)
    cleanup = commands.add_parser(COMMAND_CLEANUP, add_help=False, allow_abbrev=False)
    cleanup.add_argument("--batch-limit", type=int, default=DEFAULT_BATCH_LIMIT)
    return parser


def build_cleanup_connect(environ: Mapping[str, str]) -> Callable:
    """Return a factory of connections of the maintenance account.

    The password is read from the environment at each connection and is not
    kept. The factory raises ConfigurationError if there is no password.
    """

    def connect() -> object:
        password = environ.get(CLEANUP_PASSWORD_VARIABLE)
        if type(password) is not str:
            raise ConfigurationError("the cleanup database password is missing")
        if len(password) == 0:
            raise ConfigurationError("the cleanup database password is missing")
        return get_postgres_connection(user=CLEANUP_ACCOUNT, password=password)

    return connect


def main(
    argv: list[str] | None = None,
    *,
    environ: Mapping[str, str] | None = None,
    connect: Callable | None = None,
    stdout: TextIO | None = None,
) -> int:
    """Run the cleanup command and return its exit code.

    environ, connect and stdout are for trusted code and tests. The command
    line itself passes none of them.
    """
    if argv is None:
        argv = sys.argv[1:]
    if environ is None:
        environ = os.environ
    if stdout is None:
        stdout = sys.stdout

    arguments = None
    try:
        arguments = build_parser().parse_args(argv)
    except _ArgumentProblem:
        arguments = None
    except SystemExit:
        arguments = None
    if arguments is None:
        return _finish(stdout, RESULT_INVALID_ARGUMENT, EXIT_REFUSED)
    if arguments.command != COMMAND_CLEANUP:
        return _finish(stdout, RESULT_INVALID_ARGUMENT, EXIT_REFUSED)
    if arguments.batch_limit < 1:
        return _finish(stdout, RESULT_INVALID_ARGUMENT, EXIT_REFUSED)
    if arguments.batch_limit > MAX_BATCH_LIMIT:
        return _finish(stdout, RESULT_INVALID_ARGUMENT, EXIT_REFUSED)

    # Production and staging refuse before anything is read or connected.
    if not _is_development_or_test(environ):
        return _finish(stdout, RESULT_UNAVAILABLE, EXIT_UNAVAILABLE)

    if connect is None:
        connect = build_cleanup_connect(environ)

    totals = None
    failed = False
    try:
        totals = run_lifecycle_cleanup(connect, arguments.batch_limit)
    except ConfigurationError:
        # No connection or no approved setting: a fixed answer, no detail.
        failed = True
    except SessionUnavailableError:
        failed = True
    if failed or totals is None:
        return _finish(stdout, RESULT_UNAVAILABLE, EXIT_UNAVAILABLE)

    line = _format_result(totals)
    LOGGER.info("lifecycle cleanup: %s", line)
    return _finish(stdout, line, 0)


def _format_result(totals: dict) -> str:
    # A fixed code and numbers only.
    parts = [RESULT_DONE]
    for kind in CLEANUP_KINDS:
        parts.append(kind + "=" + str(totals[kind]))
    parts.append("rounds=" + str(totals["rounds"]))
    return " ".join(parts)


def _is_development_or_test(environ: Mapping[str, str]) -> bool:
    mode = None
    failed = False
    try:
        mode = get_runtime_mode(environ)
    except ConfigurationError:
        failed = True
    # A mode that cannot be read is never treated as development.
    if failed:
        return False
    if is_production_mode(mode):
        return False
    return True


def _finish(stdout: TextIO, line: str, exit_code: int) -> int:
    stdout.write(line + "\n")
    return exit_code


if __name__ == "__main__":
    # The audit line of a run is an INFO line: show it on the error stream.
    logging.basicConfig(level=logging.INFO, format="%(message)s", stream=sys.stderr)
    sys.exit(main())
