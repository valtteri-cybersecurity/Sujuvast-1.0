"""Command line of the operator commands (SEC-V1-04, design 11.1 and 5.14).

    python -m carelog.security.operator_cli <command> --operator-reference <ticket> [...]

This module only reads the arguments, builds the connection and prints the
result. The work is done by OperatorCommands (the "operator" database
capability). It lives in the security package, so no module outside the
package has to import a security name to run it. Nothing here touches an
authenticator: there is no command that resets, revokes or replaces one.

Rules:

- Output: ONE line "result=<fixed code>" followed by "name=<number>" pairs. Never
  an address, a token, a link, a verifier or a code, also not in an error. A
  wrong argument gives the fixed line "result=invalid-argument".
- Exit codes: 0 done, 2 refused by a guard or an invalid argument, 3 not found,
  4 unavailable or unknown commit.
- The commands run only in development and test mode. Production and staging
  refuse (exit 4): the approved workload credential provider and the approved
  lifecycle policy of those modes do not exist yet.
- The database account is "carelog_operator". Its password is read from the
  environment (CARELOG_OPERATOR_DB_PASSWORD) at the moment of each connection
  and is never kept, printed or logged. Tests inject a connection factory.
- The bootstrap invitation needs a notification provider. In development and
  test the command line uses the local file outbox when
  CARELOG_LOCAL_OUTBOX_DIR is set (carelog.notifications.outbox): the message
  is written to a private file of that directory, and the link is never
  printed or logged. Without the setting, and in production and staging,
  bootstrap-platform-user refuses with exit 4 unless the caller injects a
  notifier. Nothing is written in that case.
- No public endpoint calls this module.
"""

import argparse
import logging
import os
import sys
from collections.abc import Callable
from collections.abc import Mapping
from typing import TextIO

from carelog.config.errors import ConfigurationError
from carelog.config.public_base_url import read_public_base_url
from carelog.config.runtime_mode import get_runtime_mode
from carelog.config.runtime_mode import is_production_mode
from carelog.database.postgres_connection import get_postgres_connection
from carelog.notifications.delivery import LifecycleNotifier
from carelog.notifications.outbox import build_outbox_provider
from carelog.security.operator_commands import OperatorCommands

OPERATOR_ACCOUNT = "carelog_operator"
OPERATOR_PASSWORD_VARIABLE = "CARELOG_OPERATOR_DB_PASSWORD"

DEFAULT_PERMISSION = "organization-provisioning"

COMMAND_BOOTSTRAP = "bootstrap-platform-user"
COMMAND_INVITE_PLATFORM = "invite-platform-user"
COMMAND_RESEND_PLATFORM_INVITATION = "resend-platform-invitation"
COMMAND_STATUS_PLATFORM_INVITATION = "status-platform-invitation"
COMMAND_GRANT = "grant-platform-permission"
COMMAND_REVOKE_PERMISSION = "revoke-platform-permission"
COMMAND_DEACTIVATE = "deactivate-account"
COMMAND_REACTIVATE = "reactivate-account"
COMMAND_REVOKE_INVITATION = "revoke-invitation"
COMMAND_PROVISION_KEY = "provision-recovery-digest-key"
COMMAND_PROVISION_ALIAS_KEY = "provision-alias-lookup-key"
COMMAND_GRANT_ALIAS = "grant-alias-profile"
COMMAND_REVOKE_ALIAS = "revoke-alias-profile"
COMMAND_QUARANTINE = "quarantine-lifecycle-after-restore"

COMMANDS = (
    COMMAND_BOOTSTRAP,
    COMMAND_INVITE_PLATFORM,
    COMMAND_RESEND_PLATFORM_INVITATION,
    COMMAND_STATUS_PLATFORM_INVITATION,
    COMMAND_GRANT,
    COMMAND_REVOKE_PERMISSION,
    COMMAND_DEACTIVATE,
    COMMAND_REACTIVATE,
    COMMAND_REVOKE_INVITATION,
    COMMAND_PROVISION_KEY,
    COMMAND_PROVISION_ALIAS_KEY,
    COMMAND_GRANT_ALIAS,
    COMMAND_REVOKE_ALIAS,
    COMMAND_QUARANTINE,
)

EXIT_REFUSED = 2
EXIT_UNAVAILABLE = 4

RESULT_INVALID_ARGUMENT = "result=invalid-argument"
RESULT_UNAVAILABLE = "result=unavailable"


class _QuietParser(argparse.ArgumentParser):
    """An argument parser that never prints the value of a wrong argument."""

    def error(self, message: str) -> None:
        # The message of argparse can quote an argument (an address or a
        # token pasted by mistake), so it is dropped.
        raise _ArgumentProblem()


class _ArgumentProblem(Exception):
    """The arguments are not valid. It has no message on purpose."""


def build_parser() -> argparse.ArgumentParser:
    """Return the parser of the commands."""
    parser = _QuietParser(
        prog="python -m carelog.security.operator_cli",
        add_help=False,
        allow_abbrev=False,
    )
    commands = parser.add_subparsers(dest="command", parser_class=_QuietParser)

    _add_command(commands, COMMAND_BOOTSTRAP, email=True)
    _add_command(commands, COMMAND_INVITE_PLATFORM, email=True)

    resend_platform = _add_command(commands, COMMAND_RESEND_PLATFORM_INVITATION)
    resend_platform.add_argument("--invitation-id", type=int, required=True)
    status_platform = _add_command(commands, COMMAND_STATUS_PLATFORM_INVITATION)
    status_platform.add_argument("--invitation-id", type=int, required=True)
    _add_command(commands, COMMAND_GRANT, email=True, permission=True)
    _add_command(commands, COMMAND_REVOKE_PERMISSION, email=True, permission=True)
    _add_command(commands, COMMAND_DEACTIVATE, email=True)
    _add_command(commands, COMMAND_REACTIVATE, email=True)

    revoke_invitation = _add_command(commands, COMMAND_REVOKE_INVITATION)
    revoke_invitation.add_argument("--invitation-id", type=int, required=True)

    provision_key = _add_command(commands, COMMAND_PROVISION_KEY)
    provision_key.add_argument("--new-material", action="store_true")

    for name in (COMMAND_PROVISION_ALIAS_KEY, COMMAND_GRANT_ALIAS, COMMAND_REVOKE_ALIAS):
        profile_command = _add_command(commands, name)
        profile_command.add_argument("--organization-id", type=int, required=True)

    _add_command(commands, COMMAND_QUARANTINE)
    return parser


def _add_command(
    commands: object, name: str, email: bool = False, permission: bool = False
) -> argparse.ArgumentParser:
    parser = commands.add_parser(name, add_help=False, allow_abbrev=False)
    parser.add_argument("--operator-reference", required=True)
    if email:
        parser.add_argument("--email", required=True)
    if permission:
        parser.add_argument("--permission", default=DEFAULT_PERMISSION)
    return parser


def build_operator_connect(environ: Mapping[str, str]) -> Callable:
    """Return a factory of connections of the operator account.

    The password is read from the environment at each connection and is not
    kept. The factory raises ConfigurationError if there is no password.
    """

    def connect() -> object:
        password = environ.get(OPERATOR_PASSWORD_VARIABLE)
        if type(password) is not str:
            raise ConfigurationError("the operator database password is missing")
        if len(password) == 0:
            raise ConfigurationError("the operator database password is missing")
        return get_postgres_connection(user=OPERATOR_ACCOUNT, password=password)

    return connect


def build_development_notifier(environ: Mapping[str, str]) -> LifecycleNotifier | None:
    """Return the notifier of the local file outbox, or None without a setting.

    Only development and test call this (main checks the mode first, and the
    outbox refuses production again). A bad directory or a bad
    CARELOG_PUBLIC_BASE_URL raises ConfigurationError with a fixed message.
    """
    provider = build_outbox_provider(environ)
    if provider is None:
        return None
    base_url = read_public_base_url(environ)
    return LifecycleNotifier(provider, base_url)


def main(
    argv: list[str] | None = None,
    *,
    environ: Mapping[str, str] | None = None,
    connect: Callable | None = None,
    notifier: object = None,
    key_provider: object = None,
    scope_id: bytes | None = None,
    stdout: TextIO | None = None,
) -> int:
    """Run one command and return its exit code.

    environ, connect, notifier, key_provider, scope_id and stdout are for
    trusted code and tests. The command line itself passes none of them.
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
    if arguments.command is None:
        return _finish(stdout, RESULT_INVALID_ARGUMENT, EXIT_REFUSED)

    # Production and staging refuse before anything is read or connected.
    if not _is_development_or_test(environ):
        return _finish(stdout, RESULT_UNAVAILABLE, EXIT_UNAVAILABLE)

    if connect is None:
        connect = build_operator_connect(environ)

    # The local file outbox delivers the link of the bootstrap invitation. It
    # is used only when no notifier was injected and the setting is present.
    failed = False
    if notifier is None:
        try:
            notifier = build_development_notifier(environ)
        except ConfigurationError:
            failed = True
    if failed:
        return _finish(stdout, RESULT_UNAVAILABLE, EXIT_UNAVAILABLE)

    commands = None
    try:
        commands = OperatorCommands(
            connect,
            notifier=notifier,
            key_provider=key_provider,
            scope_id=scope_id,
        )
    except ConfigurationError:
        commands = None
    if commands is None:
        return _finish(stdout, RESULT_UNAVAILABLE, EXIT_UNAVAILABLE)

    result = None
    failed = False
    try:
        result = _dispatch(commands, arguments)
    except ConfigurationError:
        # No connection or no approved setting: a fixed answer, no detail.
        failed = True
    if failed or result is None:
        return _finish(stdout, RESULT_UNAVAILABLE, EXIT_UNAVAILABLE)

    commands.log_result(arguments.command, arguments.operator_reference, result)
    return _finish(stdout, _format_result(result), result.exit_code)


def _dispatch(commands: object, arguments: argparse.Namespace) -> object:
    command = arguments.command
    reference = arguments.operator_reference

    if command == COMMAND_BOOTSTRAP:
        return commands.bootstrap_platform_user(reference, arguments.email)
    if command == COMMAND_INVITE_PLATFORM:
        return commands.invite_platform_user(reference, arguments.email)
    if command == COMMAND_RESEND_PLATFORM_INVITATION:
        return commands.resend_platform_invitation(reference, arguments.invitation_id)
    if command == COMMAND_STATUS_PLATFORM_INVITATION:
        return commands.status_platform_invitation(reference, arguments.invitation_id)
    if command == COMMAND_GRANT:
        return commands.grant_platform_permission(
            reference, arguments.email, arguments.permission
        )
    if command == COMMAND_REVOKE_PERMISSION:
        return commands.revoke_platform_permission(
            reference, arguments.email, arguments.permission
        )
    if command == COMMAND_DEACTIVATE:
        return commands.deactivate_account(reference, arguments.email)
    if command == COMMAND_REACTIVATE:
        return commands.reactivate_account(reference, arguments.email)
    if command == COMMAND_REVOKE_INVITATION:
        return commands.revoke_invitation(reference, arguments.invitation_id)
    if command == COMMAND_PROVISION_KEY:
        return commands.provision_recovery_digest_key(reference, arguments.new_material)
    if command == COMMAND_PROVISION_ALIAS_KEY:
        return commands.provision_alias_lookup_key(reference, arguments.organization_id)
    if command == COMMAND_GRANT_ALIAS:
        return commands.grant_alias_profile(reference, arguments.organization_id)
    if command == COMMAND_REVOKE_ALIAS:
        return commands.revoke_alias_profile(reference, arguments.organization_id)
    if command == COMMAND_QUARANTINE:
        return commands.quarantine_lifecycle_after_restore(reference)
    return None


def _format_result(result: object) -> str:
    # A fixed code and numbers only.
    parts = ["result=" + result.code]
    for name, number in result.ids:
        parts.append(name + "=" + str(number))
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
    # The audit line of a command is an INFO line: show it on the error stream.
    logging.basicConfig(level=logging.INFO, format="%(message)s", stream=sys.stderr)
    sys.exit(main())
