"""The local file outbox of development and test (SEC-V1-04, design 11.2).

No database and no network. The outbox writes each message to a private file
of a local directory. The tests check the file modes, the refusal of an unsafe
directory, the refusal in production, and that nothing is logged. Every address
and token is synthetic.
"""

import ast
import logging
import os
import stat
from datetime import datetime
from datetime import timezone
from pathlib import Path

import pytest

from carelog.config.errors import ConfigurationError
from carelog.notifications import outbox
from carelog.notifications.outbox import FileOutboxNotificationProvider
from carelog.notifications.outbox import build_outbox_provider
from carelog.notifications.outbox import read_outbox_directory
from carelog.notifications.provider import KIND_INVITATION_BOOTSTRAP
from carelog.notifications.provider import KIND_SECURITY_PASSWORD_CHANGED
from carelog.notifications.provider import LifecycleNotification
from carelog.notifications.provider import NotificationUnavailableError
from carelog.notifications.provider import require_production_notification_provider
from carelog.security.tokens import generate_token

BASE_URL = "https://app.carelog.example"
RECIPIENT = "outbox.person@example.com"
EXPIRES_AT = datetime(2030, 1, 2, 3, 4, tzinfo=timezone.utc)
DEVELOPMENT = {"CARELOG_ENV": "development"}

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def make_notification(token=None):
    if token is None:
        token = generate_token()
    return LifecycleNotification(
        kind=KIND_INVITATION_BOOTSTRAP,
        recipient=RECIPIENT,
        link_token=token,
        organization_name=None,
        expires_at=EXPIRES_AT,
        public_base_url=BASE_URL,
    )


def make_provider(directory):
    return FileOutboxNotificationProvider(str(directory), environ=DEVELOPMENT)


# THE FILES


def test_a_message_is_written_to_a_new_private_file_in_a_private_directory(tmp_path):
    directory = tmp_path / "outbox"
    token = generate_token()
    provider = make_provider(directory)

    provider.send(make_notification(token))

    files = list(directory.iterdir())
    assert len(files) == 1
    assert stat.S_IMODE(os.stat(directory).st_mode) == 0o700
    assert stat.S_IMODE(os.stat(files[0]).st_mode) == 0o600
    text = files[0].read_text(encoding="utf-8")
    assert "To: " + RECIPIENT in text
    assert BASE_URL + "/kutsu#t=" + token in text


def test_the_modes_do_not_depend_on_the_umask(tmp_path):
    directory = tmp_path / "outbox"
    previous = os.umask(0)
    try:
        provider = make_provider(directory)
        provider.send(make_notification())
    finally:
        os.umask(previous)

    files = list(directory.iterdir())
    assert stat.S_IMODE(os.stat(directory).st_mode) == 0o700
    assert stat.S_IMODE(os.stat(files[0]).st_mode) == 0o600


def test_every_message_is_a_new_file_and_the_name_holds_no_secret(tmp_path):
    directory = tmp_path / "outbox"
    token = generate_token()
    provider = make_provider(directory)

    provider.send(make_notification(token))
    provider.send(make_notification(token))
    provider.send(
        LifecycleNotification(
            kind=KIND_SECURITY_PASSWORD_CHANGED,
            recipient=RECIPIENT,
            link_token=None,
            organization_name=None,
            expires_at=None,
        )
    )

    names = sorted(os.listdir(directory))
    assert len(names) == 3
    for name in names:
        assert token not in name
        assert "example.com" not in name
        assert name.endswith(".txt")
    bootstrap_names = []
    for name in names:
        if name.endswith("-" + KIND_INVITATION_BOOTSTRAP + ".txt"):
            bootstrap_names.append(name)
    assert len(bootstrap_names) == 2


def test_an_existing_private_directory_is_used_and_not_changed(tmp_path):
    directory = tmp_path / "existing"
    directory.mkdir(mode=0o700)
    os.chmod(directory, 0o700)

    provider = make_provider(directory)
    provider.send(make_notification())

    assert stat.S_IMODE(os.stat(directory).st_mode) == 0o700
    assert len(list(directory.iterdir())) == 1


def test_the_provider_logs_nothing_and_hides_itself(tmp_path, caplog):
    directory = tmp_path / "outbox"
    token = generate_token()
    caplog.set_level(logging.DEBUG)

    provider = make_provider(directory)
    provider.send(make_notification(token))

    assert caplog.records == []
    assert token not in caplog.text
    assert RECIPIENT not in caplog.text
    assert repr(provider) == "FileOutboxNotificationProvider(<hidden>)"


def test_a_provider_cannot_be_changed(tmp_path):
    provider = make_provider(tmp_path / "outbox")

    with pytest.raises(AttributeError):
        provider._directory = "/elsewhere"
    with pytest.raises(AttributeError):
        provider.provider_id = "prod-mail"


def test_a_send_refuses_a_value_that_is_no_notification(tmp_path):
    provider = make_provider(tmp_path / "outbox")

    with pytest.raises(TypeError):
        provider.send("not a notification")

    assert list((tmp_path / "outbox").iterdir()) == []


# THE DIRECTORY


@pytest.mark.parametrize(
    "value",
    [
        None,
        7,
        "",
        "relative/outbox",
        "outbox",
        "/tmp/../tmp/outbox",
        "/tmp//outbox",
        "/tmp/outbox/",
        "/tmp/out\nbox",
        "/tmp/" + "x" * 2000,
    ],
)
def test_a_path_that_is_not_absolute_and_normalized_is_refused(value):
    with pytest.raises(ConfigurationError) as excinfo:
        FileOutboxNotificationProvider(value, environ=DEVELOPMENT)

    assert "outbox" not in str(excinfo.value).replace("CARELOG_LOCAL_OUTBOX_DIR", "")


def test_a_symbolic_link_as_the_directory_is_refused(tmp_path):
    real = tmp_path / "real"
    real.mkdir(mode=0o700)
    link = tmp_path / "link"
    link.symlink_to(real)

    with pytest.raises(ConfigurationError):
        make_provider(link)

    assert list(real.iterdir()) == []


def test_a_symbolic_link_in_the_path_is_refused(tmp_path):
    real = tmp_path / "real"
    real.mkdir(mode=0o700)
    link = tmp_path / "link"
    link.symlink_to(real)

    with pytest.raises(ConfigurationError):
        make_provider(link / "outbox")

    assert list(real.iterdir()) == []


def test_a_missing_parent_directory_is_not_created(tmp_path):
    with pytest.raises(ConfigurationError):
        make_provider(tmp_path / "missing" / "outbox")

    assert not (tmp_path / "missing").exists()


def test_a_directory_that_others_can_read_is_refused_and_not_changed(tmp_path):
    directory = tmp_path / "open"
    directory.mkdir()
    os.chmod(directory, 0o755)

    with pytest.raises(ConfigurationError):
        make_provider(directory)

    assert stat.S_IMODE(os.stat(directory).st_mode) == 0o755
    assert list(directory.iterdir()) == []


def test_a_file_as_the_directory_is_refused(tmp_path):
    path = tmp_path / "file"
    path.write_text("x", encoding="utf-8")

    with pytest.raises(ConfigurationError):
        make_provider(path)


def test_a_directory_inside_the_repository_is_refused_and_not_created():
    inside = PROJECT_ROOT / "outbox-must-not-exist"

    with pytest.raises(ConfigurationError):
        make_provider(inside)

    assert not inside.exists()


def test_a_directory_that_changes_after_the_start_is_refused_when_sending(tmp_path):
    directory = tmp_path / "outbox"
    provider = make_provider(directory)
    os.chmod(directory, 0o755)

    with pytest.raises(NotificationUnavailableError):
        provider.send(make_notification())

    assert list(directory.iterdir()) == []


def test_a_directory_that_is_removed_after_the_start_fails_with_the_fixed_error(tmp_path):
    directory = tmp_path / "outbox"
    provider = make_provider(directory)
    directory.rmdir()

    with pytest.raises(NotificationUnavailableError) as excinfo:
        provider.send(make_notification())

    assert RECIPIENT not in str(excinfo.value)
    assert str(directory) not in str(excinfo.value)


# THE MODE OF THE PROCESS


@pytest.mark.parametrize(
    "environ",
    [{"CARELOG_ENV": "production"}, {"CARELOG_ENV": "staging"}, {}, {"CARELOG_ENV": "other"}],
)
def test_the_outbox_cannot_be_built_in_production_staging_or_an_unreadable_mode(
    tmp_path, environ
):
    directory = tmp_path / "outbox"

    with pytest.raises(ConfigurationError):
        FileOutboxNotificationProvider(str(directory), environ=environ)

    assert not directory.exists()


@pytest.mark.parametrize("mode", ["production", "staging"])
def test_the_setting_is_refused_in_production_and_staging(tmp_path, mode):
    directory = tmp_path / "outbox"
    environ = {"CARELOG_ENV": mode, "CARELOG_LOCAL_OUTBOX_DIR": str(directory)}

    with pytest.raises(ConfigurationError):
        read_outbox_directory(environ)
    with pytest.raises(ConfigurationError):
        build_outbox_provider(environ)

    assert not directory.exists()


def test_an_absent_setting_gives_no_provider():
    assert read_outbox_directory(DEVELOPMENT) is None
    assert build_outbox_provider(DEVELOPMENT) is None


def test_the_setting_gives_a_provider_in_development_and_test(tmp_path):
    for mode in ("development", "test"):
        directory = tmp_path / mode
        environ = {"CARELOG_ENV": mode, "CARELOG_LOCAL_OUTBOX_DIR": str(directory)}

        provider = build_outbox_provider(environ)

        assert type(provider) is FileOutboxNotificationProvider
        assert directory.is_dir()


def test_the_provider_id_is_never_approved_for_production(tmp_path):
    provider = make_provider(tmp_path / "outbox")

    assert provider.provider_id == "dev-outbox"
    with pytest.raises(NotificationUnavailableError):
        require_production_notification_provider(provider)
    with pytest.raises(NotificationUnavailableError):
        require_production_notification_provider(
            provider, approved_providers={"dev-outbox": FileOutboxNotificationProvider}
        )


# THE CODE


def test_the_outbox_module_does_not_log_or_print():
    path = PROJECT_ROOT / "carelog" / "notifications" / "outbox.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))

    violations = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            if node.id in ("print", "logging", "LOGGER"):
                violations.append(node.id)
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            names = []
            if isinstance(node, ast.ImportFrom) and node.module is not None:
                names.append(node.module)
            for alias in node.names:
                names.append(alias.name)
            for name in names:
                if name.split(".")[0] == "logging":
                    violations.append(name)

    assert violations == []
    assert outbox.OUTBOX_PROVIDER_ID.startswith("dev-")
