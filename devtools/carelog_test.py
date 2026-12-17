import os
import secrets
import socket
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import psycopg

from tests.database_safety import (
    DEVELOPMENT_DATABASE_PORT,
    TEST_SERVER_MARKER,
    UnsafeTestServerError,
    read_application_target,
    read_test_server_settings,
    verify_test_server,
)


# An operator tool, not test code. Runs the test suite against the disposable PostgreSQL test server of
# this worktree, and lets the owner manage those servers with docker.
#
#   python -m devtools.carelog_test run [--env NAME] [-- PYTEST ARGUMENTS]
#   python -m devtools.carelog_test server start|stop|rotate|status [NAME ... | all]
#
# The password lives only in an owner-only secret file. No command takes
# it as an argument or prints it, and the pytest child gets only the path
# of the file.

USAGE = (
    "usage: python -m devtools.carelog_test run [--env NAME] [-- PYTEST ARGUMENTS]\n"
    "       python -m devtools.carelog_test server start|stop|rotate|status [NAME ... | all]"
)

# One disposable test server per worktree. Port 5433 is the real CareLog
# database and is never used here.
ENVIRONMENTS = {
    "alias": {"port": 5434, "container": "carelog-postgres-alias", "worktree": "CareLog-ALIAS-01"},
    "security": {"port": 5435, "container": "carelog-postgres-security", "worktree": "CareLog-DSQL-A"},
    # DSQL-LIVE-02 (agent B). 5436 is taken by another worktree's server.
    "live-b": {"port": 5437, "container": "carelog-postgres-live-b", "worktree": "CareLog-DSQL-LIVE-B"},
    "dsql-live-c": {"port": 5438, "container": "carelog-postgres-dsql-live-c", "worktree": "CareLog-DSQL-LIVE-C"},
    # APP-INT-01 (agent B): frontend-backend integration worktree.
    "app-int": {"port": 5439, "container": "carelog-postgres-app-int", "worktree": "CareLog-APP-INT"},
    "codex": {"port": 5440, "container": "carelog-postgres-codex", "worktree": "CareLog-CODEX"},
    "github-final": {"port": 5441, "container": "carelog-postgres-github-final", "worktree": "CareLog-GITHUB-FINAL"},
    "alias-mini": {"port": 5442, "container": "carelog-postgres-alias-mini", "worktree": "CareLog-ALIAS-MINI"},
}

TEST_HOST = "127.0.0.1"
TEST_USER = "postgres"
CONTAINER_PREFIX = "carelog-postgres-"
IMAGE = "postgres:16"
DISPOSABLE_LABEL = "carelog.disposable-test-server"
CONTAINER_SECRET_PATH = "/run/secrets/postgres_password"
READY_ATTEMPTS = 60
READY_DELAY_SECONDS = 1

# Flags that pytest may get through the runner. Anything else is refused.
ALLOWED_PYTEST_FLAGS = (
    "-q", "-v", "-x", "-rs", "-rf", "-rfE",
    "--tb=short", "--tb=no",
    "--collect-only", "--audit-test-server-leftovers",
)

# Variables that change what pytest runs, outside the allow list
PYTEST_OPTION_VARIABLES = ("PYTEST_ADDOPTS", "PYTEST_PLUGINS")

# Preflight results and what the owner can do about them
PREFLIGHT_MESSAGES = {
    "secret": "the test server secret is missing or unsafe",
    "settings": "the application settings (.env) could not be read",
    "unreachable": "the test server is not reachable",
    "password": "the test server refused the sign-in (wrong password or not ready yet)",
    "marker": "the server is not a marked disposable test server",
    "check": "the test server check failed",
}

PREFLIGHT_FIXES = {
    "secret": "server rotate",
    "settings": "server status",
    "unreachable": "server start",
    "password": "server rotate",
    "marker": "server status",
    "check": "server status",
}


class CommandError(Exception):
    # A refusal or failure with a message that holds no secret
    pass


class ConnectFailed(Exception):
    # The server did not accept the connection. Carries no text of the
    # original error, which may contain connection details.
    pass


class System:
    # Everything that touches the machine. Tests replace it with a fake.

    def capture(self, arguments):
        # Runs a command without a shell and returns the completed process
        return subprocess.run(
            arguments,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            check=False,
        )

    def stream(self, arguments, environment, directory):
        # Runs a command with the terminal as its output; returns the exit code
        completed = subprocess.run(arguments, env=environment, cwd=directory, check=False)
        return completed.returncode

    def sleep(self, seconds):
        time.sleep(seconds)

    def port_open(self, host, port):
        try:
            connection = socket.create_connection((host, port), timeout=3)
        except OSError:
            return False

        connection.close()
        return True

    def connect(self, settings):
        return psycopg.connect(
            host=settings["host"],
            port=settings["port"],
            dbname="postgres",
            user=settings["user"],
            password=settings["password"],
            autocommit=True,
            connect_timeout=5,
        )


def check_environment_table():
    # A guard against a careless edit of ENVIRONMENTS
    for name in ENVIRONMENTS:
        environment = ENVIRONMENTS[name]

        if environment["port"] == DEVELOPMENT_DATABASE_PORT:
            raise CommandError(f"environment {name} uses the port of the real CareLog database")

        if not environment["container"].startswith(CONTAINER_PREFIX):
            raise CommandError(f"environment {name} has a container name without {CONTAINER_PREFIX}")


def worktree_environment(root):
    # The environment of the worktree, from the name of its directory
    for name in ENVIRONMENTS:
        if ENVIRONMENTS[name]["worktree"] == root.name:
            return name

    raise CommandError(f"unknown worktree {root.name}; no test environment belongs to it")


def secret_directory(home):
    return home / ".config" / "carelog" / "test-secrets"


def secret_file(home, name):
    return secret_directory(home) / f"{name}.password"


def check_secret_directory(directory):
    # The directory must be a real directory of the user with mode 0700
    try:
        directory_status = os.lstat(directory)
    except FileNotFoundError:
        raise CommandError(f"secret directory {directory} does not exist") from None

    if not stat.S_ISDIR(directory_status.st_mode):
        raise CommandError(f"{directory} is not a directory")

    if directory_status.st_uid != os.geteuid():
        raise CommandError(f"{directory} is not owned by the current user")

    if directory_status.st_mode & 0o077:
        raise CommandError(f"{directory} must have mode 0700")


def write_new_secret(home, name):
    # Writes a new random password atomically into an owner-only file
    directory = secret_directory(home)
    os.makedirs(directory, mode=0o700, exist_ok=True)
    check_secret_directory(directory)

    path = secret_file(home, name)

    # The path is part of the docker --mount value, a comma separated list
    if "," in str(path) or '"' in str(path):
        raise CommandError("the secret file path must not contain a comma or a quote")

    password = secrets.token_urlsafe(32)
    descriptor, temporary_path = tempfile.mkstemp(dir=directory, prefix=".", suffix=".tmp")

    try:
        os.fchmod(descriptor, 0o600)
        content = (password + "\n").encode("utf-8")

        while content:
            written = os.write(descriptor, content)
            content = content[written:]

        os.fsync(descriptor)
        os.close(descriptor)
        descriptor = None
        os.replace(temporary_path, path)
    except BaseException:
        if descriptor is not None:
            os.close(descriptor)

        Path(temporary_path).unlink(missing_ok=True)
        raise

    return path


def child_environment(parent_environment, name, home):
    # The environment of the pytest child. Stale CARELOG_TEST_PG_* and
    # PG* values of the parent must never reach it.
    environment = {}

    for key in parent_environment:
        if key.startswith("CARELOG_TEST_PG_"):
            continue

        if key.startswith("PG"):
            continue

        if key in PYTEST_OPTION_VARIABLES:
            continue

        environment[key] = parent_environment[key]

    environment["CARELOG_TEST_PG_HOST"] = TEST_HOST
    environment["CARELOG_TEST_PG_PORT"] = str(ENVIRONMENTS[name]["port"])
    environment["CARELOG_TEST_PG_USER"] = TEST_USER
    environment["CARELOG_TEST_PG_PASSWORD_FILE"] = str(secret_file(home, name))
    return environment


def preflight(environment, root, system):
    # Checks the secret, the connection and the disposable marker the
    # same way as the test suite. Returns "ok" or a category of
    # PREFLIGHT_MESSAGES; never the text of an exception.
    password_file = Path(environment["CARELOG_TEST_PG_PASSWORD_FILE"])

    try:
        check_secret_directory(password_file.parent)
        settings = read_test_server_settings(environment)
    except (CommandError, UnsafeTestServerError):
        return "secret"

    try:
        application_target = read_application_target(root / ".env")
    except (OSError, ValueError):
        return "settings"

    if not system.port_open(settings["host"], settings["port"]):
        return "unreachable"

    def connect(connect_settings):
        try:
            return system.connect(connect_settings)
        except Exception:
            raise ConnectFailed() from None

    try:
        verify_test_server(settings, application_target, connect)
    except ConnectFailed:
        return "password"
    except UnsafeTestServerError:
        return "marker"
    except Exception:
        return "check"

    return "ok"


def preflight_problem(category, name):
    return (
        f"Test environment {name}: {PREFLIGHT_MESSAGES[category]}. "
        f"Owner fix: python -m devtools.carelog_test {PREFLIGHT_FIXES[category]} {name}"
    )


def is_test_path(argument, root):
    # A path under tests/, optionally with a ::node id
    path_text = argument.split("::", 1)[0]

    if not path_text or os.path.isabs(path_text):
        return False

    tests_directory = (root / "tests").resolve()
    candidate = (root / path_text).resolve()

    if candidate == tests_directory:
        return True

    return tests_directory in candidate.parents


def check_pytest_arguments(arguments, root):
    # pytest reads more arguments from a file named after "@", also in the
    # place of an option value
    for argument in arguments:
        if argument.startswith("@"):
            raise CommandError(f"pytest argument not allowed: {argument}")

    index = 0

    while index < len(arguments):
        argument = arguments[index]

        if argument in ALLOWED_PYTEST_FLAGS:
            index = index + 1
            continue

        if argument == "-k" or argument == "-n":
            if index + 1 >= len(arguments):
                raise CommandError(f"pytest option {argument} needs a value")

            value = arguments[index + 1]

            if argument == "-k" and (not value or value.startswith("-")):
                raise CommandError("pytest option -k needs an expression")

            if argument == "-n" and not value.isdigit():
                raise CommandError("pytest option -n needs a number")

            index = index + 2
            continue

        if not argument.startswith("-") and is_test_path(argument, root):
            index = index + 1
            continue

        raise CommandError(f"pytest argument not allowed: {argument}")


def run_tests(arguments, root, home, parent_environment, system):
    requested = None
    pytest_arguments = []
    index = 0

    while index < len(arguments):
        argument = arguments[index]

        if argument == "--":
            pytest_arguments = arguments[index + 1:]
            break

        if argument == "--env" and index + 1 < len(arguments):
            requested = arguments[index + 1]
            index = index + 2
            continue

        raise CommandError(f"unknown run argument: {argument}")

    name = worktree_environment(root)

    if requested is not None and requested != name:
        raise CommandError(f"this worktree uses test environment {name}, not {requested}")

    check_pytest_arguments(pytest_arguments, root)

    environment = child_environment(parent_environment, name, home)
    category = preflight(environment, root, system)

    if category != "ok":
        raise CommandError(preflight_problem(category, name))

    command = [sys.executable, "-m", "pytest"]
    traceback_given = False

    for argument in pytest_arguments:
        command.append(argument)

        if argument.startswith("--tb="):
            traceback_given = True

    # A long traceback shows more frame locals
    if not traceback_given:
        command.append("--tb=short")

    exit_code = system.stream(command, environment, root)

    # A child killed by a signal: the usual shell exit code 128 + n
    if exit_code < 0:
        return 128 - exit_code

    return exit_code


def container_label(name, system):
    # Returns "absent", "labelled" or "unlabelled"
    container = ENVIRONMENTS[name]["container"]
    completed = system.capture([
        "docker", "container", "inspect", "--format",
        '{{index .Config.Labels "' + DISPOSABLE_LABEL + '"}}',
        container,
    ])

    if completed.returncode != 0:
        return "absent"

    if completed.stdout.strip() == "true":
        return "labelled"

    return "unlabelled"


def server_status(name, root, home, system):
    label = container_label(name, system)

    if label != "labelled":
        return label

    environment = child_environment({}, name, home)
    category = preflight(environment, root, system)

    if category == "ok":
        return "healthy"

    if category == "password":
        return "password mismatch"

    if category == "marker":
        return "marker missing"

    if category == "unreachable":
        return "unreachable"

    return PREFLIGHT_MESSAGES[category]


def unlabelled_refusal(name):
    container = ENVIRONMENTS[name]["container"]
    return (
        f"container {container} exists without the label {DISPOSABLE_LABEL}; "
        f"it is never touched here. Remove it by hand: docker rm -f {container}"
    )


def stop_container(name, system):
    container = ENVIRONMENTS[name]["container"]
    completed = system.capture(["docker", "stop", container])
    return completed.returncode == 0


def wait_until_removed(name, system):
    # The container runs with --rm, so docker removes it after the stop
    for attempt in range(READY_ATTEMPTS):
        if container_label(name, system) == "absent":
            return

        system.sleep(READY_DELAY_SECONDS)

    raise CommandError(f"container {ENVIRONMENTS[name]['container']} was not removed in time")


def create_server(name, home, system):
    # Starts a new container with a new password and marks it disposable
    container = ENVIRONMENTS[name]["container"]
    port = ENVIRONMENTS[name]["port"]
    path = write_new_secret(home, name)

    completed = system.capture([
        "docker", "run", "--rm", "-d",
        "--name", container,
        "--label", f"{DISPOSABLE_LABEL}=true",
        "-p", f"{TEST_HOST}:{port}:5432",
        "--tmpfs", "/var/lib/postgresql/data",
        "--mount", f"type=bind,source={path},target={CONTAINER_SECRET_PATH},readonly",
        "-e", f"POSTGRES_PASSWORD_FILE={CONTAINER_SECRET_PATH}",
        IMAGE,
    ])

    if completed.returncode != 0:
        path.unlink(missing_ok=True)
        raise CommandError(f"docker run failed for {container} (exit code {completed.returncode})")

    # TCP, so the temporary server of the image's first start does not count
    ready = False

    for attempt in range(READY_ATTEMPTS):
        completed = system.capture([
            "docker", "exec", container, "pg_isready", "-h", "127.0.0.1", "-U", TEST_USER,
        ])

        if completed.returncode == 0:
            ready = True
            break

        system.sleep(READY_DELAY_SECONDS)

    marked = False

    if ready:
        completed = system.capture([
            "docker", "exec", container, "psql", "-U", TEST_USER, "-v", "ON_ERROR_STOP=1",
            "-c", f"COMMENT ON DATABASE postgres IS '{TEST_SERVER_MARKER}'",
        ])
        marked = completed.returncode == 0

    if not marked:
        stop_container(name, system)
        path.unlink(missing_ok=True)
        raise CommandError(f"{container} did not become ready or could not be marked; it was stopped")

    print(f"Started {container} on {TEST_HOST}:{port}")
    print(f"Secret file: {path}")
    print("Run the tests with: python -m devtools.carelog_test run")


def start_server(name, root, home, system):
    label = container_label(name, system)

    if label == "unlabelled":
        raise CommandError(unlabelled_refusal(name))

    if label == "absent":
        create_server(name, home, system)
        return

    status = server_status(name, root, home, system)

    if status != "healthy":
        raise CommandError(
            f"{ENVIRONMENTS[name]['container']} exists but is not healthy ({status}). "
            f"Run: python -m devtools.carelog_test server rotate {name}"
        )

    print(f"{ENVIRONMENTS[name]['container']} is already running and healthy")


def rotate_server(name, home, system):
    label = container_label(name, system)

    if label == "unlabelled":
        raise CommandError(unlabelled_refusal(name))

    if label == "labelled":
        if not stop_container(name, system):
            raise CommandError(f"docker stop failed for {ENVIRONMENTS[name]['container']}")

        wait_until_removed(name, system)

    create_server(name, home, system)


def stop_server(name, home, system):
    container = ENVIRONMENTS[name]["container"]
    label = container_label(name, system)

    if label == "unlabelled":
        raise CommandError(unlabelled_refusal(name))

    if label == "absent":
        print(f"{container} is not running")
        return

    if not stop_container(name, system):
        raise CommandError(f"docker stop failed for {container}")

    path = secret_file(home, name)
    path.unlink(missing_ok=True)
    print(f"Stopped {container} and removed {path}")


def server_command(arguments, root, home, system):
    if not arguments:
        raise CommandError(USAGE)

    action = arguments[0]
    names = []

    for argument in arguments[1:]:
        if argument == "all":
            for name in ENVIRONMENTS:
                names.append(name)
        elif argument in ENVIRONMENTS:
            names.append(argument)
        else:
            raise CommandError(f"unknown test environment: {argument}")

    if not names:
        names.append(worktree_environment(root))

    if action not in ("start", "stop", "rotate", "status"):
        raise CommandError(USAGE)

    # Under sudo the secret would go to the home of root
    if os.geteuid() == 0:
        raise CommandError("server commands must not run as root")

    # Without an answer from docker, a failed inspect would look like an
    # absent container, and a running server could lose its secret
    completed = system.capture(["docker", "version"])

    if completed.returncode != 0:
        raise CommandError("docker is not available; nothing was changed")

    for name in names:
        if action == "start":
            start_server(name, root, home, system)
        elif action == "stop":
            stop_server(name, home, system)
        elif action == "rotate":
            rotate_server(name, home, system)
        else:
            print(f"{name}: {server_status(name, root, home, system)}")

    return 0


def main(arguments, root=None, home=None, parent_environment=None, system=None):
    if root is None:
        root = Path(__file__).resolve().parent.parent

    if home is None:
        home = Path.home()

    if parent_environment is None:
        parent_environment = os.environ

    if system is None:
        system = System()

    try:
        check_environment_table()

        if arguments and arguments[0] == "run":
            return run_tests(arguments[1:], root, home, parent_environment, system)

        if arguments and arguments[0] == "server":
            return server_command(arguments[1:], root, home, system)

        raise CommandError(USAGE)
    except CommandError as error:
        print(f"carelog_test: {error}", file=sys.stderr)
        return 2
    except OSError as error:
        # strerror only: no file content and no command line
        print(f"carelog_test: system error: {error.strerror}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
