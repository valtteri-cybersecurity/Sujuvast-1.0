import os
import stat

import pytest

from devtools import carelog_test
from devtools.carelog_test import main, secret_file, write_new_secret
from tests.database_safety import TEST_SERVER_MARKER
from tests.test_database_isolation import FakeServerConnection, clean_server_state


# Tests of the test runner and the server commands. No database and no
# docker: a fake system answers every command and connection.


class FakeCompleted:
    def __init__(self, returncode, stdout=""):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = ""


class FakeSystem:
    def __init__(self, label=None):
        # label: None when no container exists, otherwise its label value
        self.label = label
        self.docker_answers = True
        self.run_succeeds = True
        self.ready = True
        self.marked = True
        self.open = True
        self.server_state = clean_server_state()
        self.connect_error = None
        self.exit_code = 0
        self.commands = []
        self.streamed = []
        self.passwords = []

    def capture(self, arguments):
        self.commands.append(list(arguments))

        if arguments[1] == "version":
            if self.docker_answers:
                return FakeCompleted(0)

            return FakeCompleted(1)

        if arguments[1] == "container":
            if self.label is None:
                return FakeCompleted(1)

            return FakeCompleted(0, self.label + "\n")

        if arguments[1] == "run":
            if not self.run_succeeds:
                return FakeCompleted(125)

            self.label = "true"
            return FakeCompleted(0, "container-id\n")

        if arguments[1] == "stop":
            self.label = None
            return FakeCompleted(0)

        if "pg_isready" in arguments:
            if self.ready:
                return FakeCompleted(0)

            return FakeCompleted(2)

        if "psql" in arguments:
            if self.marked:
                return FakeCompleted(0)

            return FakeCompleted(1)

        raise AssertionError(f"Unexpected command: {arguments}")

    def stream(self, arguments, environment, directory):
        self.streamed.append((list(arguments), dict(environment), directory))
        return self.exit_code

    def sleep(self, seconds):
        pass

    def port_open(self, host, port):
        return self.open

    def connect(self, settings):
        self.passwords.append(str(settings["password"]))

        if self.connect_error is not None:
            raise self.connect_error

        return FakeServerConnection(self.server_state)


@pytest.fixture
def root(tmp_path):
    worktree = tmp_path / "CareLog-ALIAS-01"
    (worktree / "tests").mkdir(parents=True)
    (worktree / "tests" / "test_example.py").write_text("")
    return worktree


@pytest.fixture
def home(tmp_path):
    directory = tmp_path / "home"
    directory.mkdir()
    return directory


def read_secret(home):
    return secret_file(home, "alias").read_text().strip()


def run(arguments, root, home, system, parent_environment=None):
    if parent_environment is None:
        parent_environment = {"PATH": "/usr/bin"}

    return main(arguments, root, home, parent_environment, system)


def all_command_text(system):
    parts = []

    for command in system.commands:
        parts.append(" ".join(command))

    for command, environment, directory in system.streamed:
        parts.append(" ".join(command))

        for key in environment:
            parts.append(f"{key}={environment[key]}")

    return "\n".join(parts)


# Runner


def test_run_starts_pytest_with_the_secret_file_only(root, home, capsys):
    write_new_secret(home, "alias")
    system = FakeSystem("true")

    exit_code = run(["run", "--", "tests/test_example.py", "-q", "-x"], root, home, system)

    assert exit_code == 0
    command, environment, directory = system.streamed[0]
    assert command[1:] == ["-m", "pytest", "tests/test_example.py", "-q", "-x", "--tb=short"]
    assert directory == root
    assert environment["CARELOG_TEST_PG_HOST"] == "127.0.0.1"
    assert environment["CARELOG_TEST_PG_PORT"] == "5434"
    assert environment["CARELOG_TEST_PG_USER"] == "postgres"
    assert environment["CARELOG_TEST_PG_PASSWORD_FILE"] == str(secret_file(home, "alias"))
    assert "CARELOG_TEST_PG_PASSWORD" not in environment
    assert system.passwords == [read_secret(home)]

    output = capsys.readouterr()
    assert read_secret(home) not in all_command_text(system)
    assert read_secret(home) not in output.out + output.err


def test_stale_parent_variables_are_not_passed_on(root, home):
    write_new_secret(home, "alias")
    system = FakeSystem("true")
    parent = {
        "PATH": "/usr/bin",
        "CARELOG_TEST_PG_PASSWORD": "stale-password",
        "CARELOG_TEST_PG_PORT": "5433",
        "CARELOG_TEST_PG_HOST": "db.example.invalid",
        "PGPASSWORD": "stale-password",
        "PGHOST": "db.example.invalid",
        "PGPASSFILE": "/tmp/stale",
        "PYTEST_ADDOPTS": "-p stale_plugin",
    }

    assert run(["run"], root, home, system, parent) == 0

    command, environment, directory = system.streamed[0]
    assert command[1:] == ["-m", "pytest", "--tb=short"]
    assert environment["PATH"] == "/usr/bin"
    assert environment["CARELOG_TEST_PG_PORT"] == "5434"
    assert environment["CARELOG_TEST_PG_HOST"] == "127.0.0.1"

    for key in ("CARELOG_TEST_PG_PASSWORD", "PGPASSWORD", "PGHOST", "PGPASSFILE", "PYTEST_ADDOPTS"):
        assert key not in environment

    assert "stale-password" not in all_command_text(system)


def test_password_change_is_picked_up_on_the_next_run(root, home):
    write_new_secret(home, "alias")
    first = read_secret(home)
    system = FakeSystem("true")

    assert run(["run"], root, home, system) == 0

    write_new_secret(home, "alias")
    second = read_secret(home)

    assert run(["run"], root, home, system) == 0
    assert first != second
    assert system.passwords == [first, second]


def test_missing_secret_is_refused(root, home, capsys):
    system = FakeSystem("true")

    assert run(["run"], root, home, system) == 2

    assert "secret is missing or unsafe" in capsys.readouterr().err
    assert system.streamed == []
    assert system.passwords == []


def test_secret_directory_that_is_too_wide_is_refused(root, home, capsys):
    path = write_new_secret(home, "alias")
    os.chmod(path.parent, 0o750)
    system = FakeSystem("true")

    assert run(["run"], root, home, system) == 2

    assert "secret is missing or unsafe" in capsys.readouterr().err
    assert system.streamed == []


def test_secret_file_that_is_too_wide_is_refused(root, home, capsys):
    path = write_new_secret(home, "alias")
    os.chmod(path, 0o640)
    system = FakeSystem("true")

    assert run(["run"], root, home, system) == 2

    assert "secret is missing or unsafe" in capsys.readouterr().err
    assert system.streamed == []


def test_unreachable_server_is_reported(root, home, capsys):
    write_new_secret(home, "alias")
    system = FakeSystem("true")
    system.open = False

    assert run(["run"], root, home, system) == 2

    error = capsys.readouterr().err
    assert "not reachable" in error
    assert "server start" in error
    assert system.streamed == []


def test_rejected_password_never_shows_the_exception_text(root, home, capsys):
    write_new_secret(home, "alias")
    password = read_secret(home)
    system = FakeSystem("true")
    system.connect_error = RuntimeError(f"password authentication failed: {password}")

    assert run(["run"], root, home, system) == 2

    output = capsys.readouterr()
    assert "refused the sign-in" in output.err
    assert "server rotate" in output.err
    assert password not in output.out + output.err
    assert "authentication failed" not in output.err
    assert system.streamed == []


def test_server_without_disposable_marker_is_refused(root, home, capsys):
    write_new_secret(home, "alias")
    system = FakeSystem("true")
    system.server_state["marker"] = None

    assert run(["run"], root, home, system) == 2

    assert "not a marked disposable test server" in capsys.readouterr().err
    assert system.streamed == []


@pytest.mark.parametrize("child_exit_code, expected", [(1, 1), (5, 5), (-9, 137), (-15, 143)])
def test_pytest_exit_code_is_propagated(root, home, child_exit_code, expected):
    write_new_secret(home, "alias")
    system = FakeSystem("true")
    system.exit_code = child_exit_code

    assert run(["run"], root, home, system) == expected


def test_matching_environment_is_accepted(root, home):
    write_new_secret(home, "alias")

    assert run(["run", "--env", "alias"], root, home, FakeSystem("true")) == 0


def test_wrong_environment_for_the_worktree_is_refused(root, home, capsys):
    system = FakeSystem("true")

    assert run(["run", "--env", "security"], root, home, system) == 2

    assert "uses test environment alias" in capsys.readouterr().err
    assert system.streamed == []


def test_unknown_worktree_is_refused(tmp_path, home, capsys):
    system = FakeSystem("true")

    assert run(["run"], tmp_path, home, system) == 2

    assert "unknown worktree" in capsys.readouterr().err


def test_environment_on_the_development_port_is_refused(root, home, monkeypatch, capsys):
    environment = {"port": 5433, "container": "carelog-postgres-alias", "worktree": "CareLog-ALIAS-01"}
    monkeypatch.setitem(carelog_test.ENVIRONMENTS, "alias", environment)
    system = FakeSystem()

    assert run(["server", "start"], root, home, system) == 2

    assert "real CareLog database" in capsys.readouterr().err
    assert system.commands == []


@pytest.mark.parametrize(
    "arguments",
    [
        ["-q", "-v", "-x", "-rs", "-rf", "-rfE", "--tb=short", "--collect-only"],
        ["-k", "not slow", "-n", "4", "--tb=no"],
    ],
)
def test_allowed_pytest_arguments_are_passed_on(root, home, arguments):
    write_new_secret(home, "alias")
    system = FakeSystem("true")

    assert run(["run", "--"] + arguments, root, home, system) == 0

    assert system.streamed[0][0][3:] == arguments


@pytest.mark.parametrize(
    "arguments",
    [
        ["tests/test_example.py::test_one[a-b]", "tests"],
        ["tests/test_parallel_isolation.py", "--audit-test-server-leftovers"],
    ],
)
def test_short_traceback_is_the_default(root, home, arguments):
    write_new_secret(home, "alias")
    system = FakeSystem("true")

    assert run(["run", "--"] + arguments, root, home, system) == 0

    assert system.streamed[0][0][3:] == arguments + ["--tb=short"]


@pytest.mark.parametrize(
    "arguments",
    [
        ["-p", "no:cacheprovider"],
        ["-c", "other.ini"],
        ["--rootdir=/"],
        ["--confcutdir", "tests"],
        ["--tb=auto"],
        ["--tb=long"],
        ["-k"],
        ["-k", "-p"],
        ["-n", "auto"],
        ["/etc/passwd"],
        ["../other/tests"],
        ["tests/../../other"],
        ["carelog/app.py"],
        ["--", "tests"],
        ["-k", "@/etc/hostname"],
        ["@devtools/../tests/conftest.py"],
        ["tests", "@tests/args.txt"],
    ],
)
def test_other_pytest_arguments_are_refused(root, home, arguments, capsys):
    write_new_secret(home, "alias")
    system = FakeSystem("true")

    assert run(["run", "--"] + arguments, root, home, system) == 2

    assert system.streamed == []
    assert system.passwords == []


# Server commands


def test_start_creates_a_labelled_container_with_a_secret_file(root, home, capsys):
    system = FakeSystem()

    assert run(["server", "start"], root, home, system) == 0

    path = secret_file(home, "alias")
    password = read_secret(home)
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    assert stat.S_IMODE(os.stat(path.parent).st_mode) == 0o700

    assert system.commands[0] == ["docker", "version"]
    run_command = system.commands[2]
    assert run_command == [
        "docker", "run", "--rm", "-d",
        "--name", "carelog-postgres-alias",
        "--label", "carelog.disposable-test-server=true",
        "-p", "127.0.0.1:5434:5432",
        "--tmpfs", "/var/lib/postgresql/data",
        "--mount",
        f"type=bind,source={path},target=/run/secrets/postgres_password,readonly",
        "-e", "POSTGRES_PASSWORD_FILE=/run/secrets/postgres_password",
        "postgres:16",
    ]
    assert system.commands[3] == [
        "docker", "exec", "carelog-postgres-alias",
        "pg_isready", "-h", "127.0.0.1", "-U", "postgres",
    ]
    marking = system.commands[4]
    assert marking[:-1] == [
        "docker", "exec", "carelog-postgres-alias",
        "psql", "-U", "postgres", "-v", "ON_ERROR_STOP=1", "-c",
    ]
    assert marking[-1].endswith(f"'{TEST_SERVER_MARKER}'")

    output = capsys.readouterr()
    assert password not in all_command_text(system)
    assert password not in output.out + output.err
    assert "127.0.0.1:5434" in output.out


def test_start_never_touches_an_unlabelled_container(root, home, capsys):
    system = FakeSystem("")

    assert run(["server", "start"], root, home, system) == 2

    assert "Remove it by hand" in capsys.readouterr().err
    assert len(system.commands) == 2
    assert not secret_file(home, "alias").exists()


def test_start_keeps_a_healthy_labelled_container(root, home, capsys):
    write_new_secret(home, "alias")
    password = read_secret(home)
    system = FakeSystem("true")

    assert run(["server", "start"], root, home, system) == 0

    assert "already running and healthy" in capsys.readouterr().out
    for command in system.commands[1:]:
        assert command[1] == "container"
    assert read_secret(home) == password


def test_start_with_password_mismatch_asks_for_rotate(root, home, capsys):
    write_new_secret(home, "alias")
    system = FakeSystem("true")
    system.connect_error = RuntimeError("password authentication failed")

    assert run(["server", "start"], root, home, system) == 2

    error = capsys.readouterr().err
    assert "password mismatch" in error
    assert "server rotate alias" in error


def test_failed_start_stops_the_container_and_removes_the_secret(root, home, capsys):
    system = FakeSystem()
    system.ready = False

    assert run(["server", "start"], root, home, system) == 2

    assert system.commands[-1] == ["docker", "stop", "carelog-postgres-alias"]
    assert not secret_file(home, "alias").exists()


def test_failed_marking_stops_the_container(root, home):
    system = FakeSystem()
    system.marked = False

    assert run(["server", "start"], root, home, system) == 2

    assert system.commands[-1] == ["docker", "stop", "carelog-postgres-alias"]
    assert not secret_file(home, "alias").exists()


def test_failed_docker_run_removes_the_secret(root, home):
    system = FakeSystem()
    system.run_succeeds = False

    assert run(["server", "start"], root, home, system) == 2

    assert not secret_file(home, "alias").exists()


def test_start_refuses_a_secret_directory_that_is_too_wide(root, home, capsys):
    directory = secret_file(home, "alias").parent
    os.makedirs(directory)
    os.chmod(directory, 0o755)
    system = FakeSystem()

    assert run(["server", "start"], root, home, system) == 2

    assert "mode 0700" in capsys.readouterr().err
    assert len(system.commands) == 2


def test_rotate_replaces_the_password_of_a_labelled_container(root, home):
    write_new_secret(home, "alias")
    old_password = read_secret(home)
    system = FakeSystem("true")

    assert run(["server", "rotate"], root, home, system) == 0

    assert ["docker", "stop", "carelog-postgres-alias"] in system.commands
    assert read_secret(home) != old_password
    assert old_password not in all_command_text(system)


def test_rotate_never_touches_an_unlabelled_container(root, home):
    system = FakeSystem("<no value>")

    assert run(["server", "rotate"], root, home, system) == 2

    assert len(system.commands) == 2


def test_stop_removes_a_labelled_container_and_its_secret(root, home):
    write_new_secret(home, "alias")
    system = FakeSystem("true")

    assert run(["server", "stop"], root, home, system) == 0

    assert system.commands[-1] == ["docker", "stop", "carelog-postgres-alias"]
    assert not secret_file(home, "alias").exists()


def test_stop_never_touches_an_unlabelled_container(root, home):
    write_new_secret(home, "alias")
    system = FakeSystem("")

    assert run(["server", "stop"], root, home, system) == 2

    assert len(system.commands) == 2
    assert secret_file(home, "alias").exists()


@pytest.mark.parametrize(
    "label, change, expected",
    [
        (None, None, "alias: absent"),
        ("", None, "alias: unlabelled"),
        ("true", None, "alias: healthy"),
        ("true", "password", "alias: password mismatch"),
        ("true", "marker", "alias: marker missing"),
        ("true", "closed", "alias: unreachable"),
    ],
)
def test_status(root, home, capsys, label, change, expected):
    write_new_secret(home, "alias")
    system = FakeSystem(label)

    if change == "password":
        system.connect_error = RuntimeError("password authentication failed")

    if change == "marker":
        system.server_state["marker"] = None

    if change == "closed":
        system.open = False

    assert run(["server", "status"], root, home, system) == 0

    assert capsys.readouterr().out.strip() == expected


def test_status_of_all_environments(root, home, capsys):
    system = FakeSystem()

    assert run(["server", "status", "all"], root, home, system) == 0

    assert capsys.readouterr().out.split("\n")[:2] == ["alias: absent", "security: absent"]
    assert system.commands[2][-1] == "carelog-postgres-security"


def test_unknown_environment_name_is_refused(root, home, capsys):
    system = FakeSystem()

    assert run(["server", "stop", "carelog-postgres"], root, home, system) == 2

    assert system.commands == []


@pytest.mark.parametrize("action", ["start", "stop", "rotate", "status"])
def test_server_commands_need_an_answer_from_docker(root, home, capsys, action):
    path = write_new_secret(home, "alias")
    content = path.read_bytes()
    modified = os.stat(path).st_mtime_ns
    system = FakeSystem()
    system.docker_answers = False

    assert run(["server", action], root, home, system) == 2

    assert "docker is not available" in capsys.readouterr().err
    assert system.commands == [["docker", "version"]]
    assert path.read_bytes() == content
    assert os.stat(path).st_mtime_ns == modified


@pytest.mark.parametrize("action", ["start", "stop", "rotate", "status"])
def test_server_commands_refuse_root(root, home, monkeypatch, capsys, action):
    path = write_new_secret(home, "alias")
    content = path.read_bytes()

    def fake_geteuid():
        return 0

    monkeypatch.setattr(carelog_test.os, "geteuid", fake_geteuid)
    system = FakeSystem("true")

    assert run(["server", action], root, home, system) == 2

    assert "must not run as root" in capsys.readouterr().err
    assert system.commands == []
    assert path.read_bytes() == content


def test_every_worktree_has_its_own_port_and_container():
    # Two worktrees must never share a disposable test server, and none may
    # use the real CareLog database port.
    ports = set()
    containers = set()
    worktrees = set()
    for name in carelog_test.ENVIRONMENTS:
        environment = carelog_test.ENVIRONMENTS[name]
        assert environment["port"] not in ports
        assert environment["container"] not in containers
        assert environment["worktree"] not in worktrees
        ports.add(environment["port"])
        containers.add(environment["container"])
        worktrees.add(environment["worktree"])

    assert 5433 not in ports
    carelog_test.check_environment_table()


def test_the_dsql_live_b_worktree_has_its_own_test_server(tmp_path):
    root = tmp_path / "CareLog-DSQL-LIVE-B"
    root.mkdir()

    assert carelog_test.worktree_environment(root) == "live-b"
    assert carelog_test.ENVIRONMENTS["live-b"]["port"] == 5437


def test_the_dsql_live_c_worktree_has_its_own_test_server():
    # DSQL-LIVE-03R: the security worktree runs its PostgreSQL tests on its
    # own disposable server; 5436 and 5437 belong to other worktrees.
    environment = carelog_test.ENVIRONMENTS["dsql-live-c"]
    assert environment["port"] == 5438
    assert environment["container"] == "carelog-postgres-dsql-live-c"
    assert environment["worktree"] == "CareLog-DSQL-LIVE-C"
    for name in carelog_test.ENVIRONMENTS:
        if name != "dsql-live-c":
            assert carelog_test.ENVIRONMENTS[name]["port"] != 5438
            assert carelog_test.ENVIRONMENTS[name]["worktree"] != "CareLog-DSQL-LIVE-C"


def test_the_app_int_worktree_has_its_own_test_server(tmp_path):
    # APP-INT-01B: the integration worktree runs its PostgreSQL tests on its
    # own disposable server on 5439; no other worktree shares the port.
    root = tmp_path / "CareLog-APP-INT"
    root.mkdir()

    assert carelog_test.worktree_environment(root) == "app-int"
    environment = carelog_test.ENVIRONMENTS["app-int"]
    assert environment["port"] == 5439
    assert environment["container"] == "carelog-postgres-app-int"
    for name in carelog_test.ENVIRONMENTS:
        if name != "app-int":
            assert carelog_test.ENVIRONMENTS[name]["port"] != 5439
            assert carelog_test.ENVIRONMENTS[name]["worktree"] != "CareLog-APP-INT"
