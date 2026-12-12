"""A local file outbox for development and test (SEC-V1-04, design 11.2).

FileOutboxNotificationProvider writes every message to its own file in a local
directory, so a developer can read an invitation link without a mail service.
It is for the operator command line (bootstrap-platform-user) and for local
work only.

Rules:

- The provider id is "dev-outbox". The prefix "dev-" is never approved in
  production (require_production_notification_provider refuses it first).
- The provider cannot be built in production or staging, and also not when the
  runtime mode cannot be read. The startup gate of production refuses the
  setting CARELOG_LOCAL_OUTBOX_DIR as well (blocker dev-outbox-present).
- The directory comes from CARELOG_LOCAL_OUTBOX_DIR only. It must be an
  absolute, normalized path with no symbolic link in it, outside the
  repository, owned by the current user and not readable by anybody else. A
  missing last directory is created with mode 0700 (the parent must exist).
  A directory that is too open is refused and never changed.
- Every file is new (O_EXCL, no following of a link) and has mode 0600. The
  file name holds the time and the fixed kind of the message and nothing else.
- Nothing is logged: not the text, the link, the token, the address or the
  path. A failure raises NotificationUnavailableError with its fixed message.
"""

import os
import stat
import time
from collections.abc import Mapping
from pathlib import Path

from carelog.config.errors import ConfigurationError
from carelog.config.runtime_mode import get_runtime_mode
from carelog.config.runtime_mode import is_production_mode
from carelog.notifications.provider import LifecycleNotification
from carelog.notifications.provider import NotificationUnavailableError
from carelog.notifications.templates import render_message

OUTBOX_PROVIDER_ID = "dev-outbox"
OUTBOX_DIRECTORY_VARIABLE = "CARELOG_LOCAL_OUTBOX_DIR"

DIRECTORY_MODE = 0o700
FILE_MODE = 0o600
OTHERS_MASK = 0o077
MAX_DIRECTORY_LENGTH = 1024
FILE_NAME_ATTEMPTS = 100

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]

OUTBOX_DIRECTORY_ERROR = "CARELOG_LOCAL_OUTBOX_DIR is invalid"
OUTBOX_MODE_ERROR = "the development outbox is not available in this runtime mode"


def parse_outbox_directory(value: object) -> str:
    """Return the validated directory path, or raise ConfigurationError.

    The path is checked as text and on disk for symbolic links. The state of
    the last directory (owner and mode) is checked when it is opened.
    """
    valid = True

    if type(value) is not str:
        valid = False
    elif len(value) == 0:
        valid = False
    elif len(value) > MAX_DIRECTORY_LENGTH:
        valid = False
    elif not os.path.isabs(value):
        valid = False
    elif os.path.normpath(value) != value:
        valid = False

    if valid:
        for character in value:
            if not character.isprintable():
                valid = False

    if valid:
        if _is_inside_repository(value):
            valid = False

    if valid:
        if _contains_symbolic_link(value):
            valid = False

    # Raise here, outside of any except block, so no chain holds the value.
    if not valid:
        raise ConfigurationError(OUTBOX_DIRECTORY_ERROR)
    return value


def read_outbox_directory(environ: Mapping[str, str] | None = None) -> str | None:
    """Return the configured directory, or None if the setting is absent.

    The setting is refused (ConfigurationError) in production and staging, and
    when the runtime mode cannot be read.
    """
    if environ is None:
        environ = os.environ

    value = environ.get(OUTBOX_DIRECTORY_VARIABLE)
    if value is None:
        return None

    _require_development_mode(environ)
    return parse_outbox_directory(value)


def build_outbox_provider(
    environ: Mapping[str, str] | None = None,
) -> "FileOutboxNotificationProvider | None":
    """Return a provider for the configured directory, or None without one."""
    if environ is None:
        environ = os.environ

    directory = read_outbox_directory(environ)
    if directory is None:
        return None
    return FileOutboxNotificationProvider(directory, environ=environ)


class FileOutboxNotificationProvider:
    """Writes each message to a new file of a private local directory."""

    provider_id = OUTBOX_PROVIDER_ID

    __slots__ = ("_directory",)

    def __init__(
        self, directory: object, *, environ: Mapping[str, str] | None = None
    ) -> None:
        if environ is None:
            environ = os.environ
        _require_development_mode(environ)
        path = parse_outbox_directory(directory)
        _prepare_directory(path)
        object.__setattr__(self, "_directory", path)

    def __setattr__(self, name: str, value: object) -> None:
        raise AttributeError("a provider cannot be changed")

    def __delattr__(self, name: str) -> None:
        raise AttributeError("a provider cannot be changed")

    def __repr__(self) -> str:
        # The path is not shown.
        return "FileOutboxNotificationProvider(<hidden>)"

    def send(self, notification: LifecycleNotification) -> None:
        """Write the message to a new file, or raise NotificationUnavailableError."""
        if type(notification) is not LifecycleNotification:
            raise TypeError("invalid notification")

        rendered = render_message(notification)
        content = "To: " + notification.recipient + "\n"
        content = content + "Subject: " + rendered.subject + "\n\n"
        content = content + rendered.text + "\n"

        written = _write_message(self._directory, notification.kind, content.encode("utf-8"))

        # Raise here, outside of any except block, with a fixed message.
        if not written:
            raise NotificationUnavailableError()


def _require_development_mode(environ: Mapping[str, str]) -> None:
    allowed = True
    try:
        mode = get_runtime_mode(environ)
        if is_production_mode(mode):
            allowed = False
    except ConfigurationError:
        # A mode that cannot be read is never treated as development.
        allowed = False

    # Raise here, outside of any except block.
    if not allowed:
        raise ConfigurationError(OUTBOX_MODE_ERROR)


def _is_inside_repository(path: str) -> bool:
    resolved = Path(os.path.realpath(path))
    if resolved == REPOSITORY_ROOT:
        return True
    if REPOSITORY_ROOT in resolved.parents:
        return True
    return False


def _contains_symbolic_link(path: str) -> bool:
    # Every existing part of the path is looked at without following a link.
    current = os.sep
    for part in Path(path).parts[1:]:
        current = os.path.join(current, part)
        try:
            status = os.lstat(current)
        except FileNotFoundError:
            return False
        except OSError:
            return True
        if stat.S_ISLNK(status.st_mode):
            return True
    return False


def _prepare_directory(path: str) -> None:
    """Create the last directory if it is missing, then check it."""
    created = False
    failed = False
    try:
        os.mkdir(path, DIRECTORY_MODE)
        created = True
    except FileExistsError:
        created = False
    except OSError:
        failed = True

    directory_fd = None
    if not failed:
        directory_fd = _open_directory(path, created)

    # Raise here, outside of any except block, so no chain holds the path.
    if directory_fd is None:
        raise ConfigurationError(OUTBOX_DIRECTORY_ERROR)
    os.close(directory_fd)


def _open_directory(path: str, tighten: bool = False) -> int | None:
    """Open the directory without following a link and check its state.

    Returns the descriptor, or None if the directory is not a directory of the
    current user that is closed to everybody else. A directory that this
    process has just created (tighten is True) is set to 0700 first, because
    the umask can only have made it stricter and never more open.
    """
    directory_fd = None
    try:
        directory_fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError:
        return None

    accepted = True
    try:
        if tighten:
            os.fchmod(directory_fd, DIRECTORY_MODE)
        status = os.fstat(directory_fd)
        if not stat.S_ISDIR(status.st_mode):
            accepted = False
        elif status.st_uid != os.getuid():
            accepted = False
        elif stat.S_IMODE(status.st_mode) & OTHERS_MASK != 0:
            accepted = False
    except OSError:
        accepted = False

    if not accepted:
        os.close(directory_fd)
        return None
    return directory_fd


def _remove_partial_file(directory_fd: int, name: str) -> None:
    # A file that could not be written completely is removed, so no half
    # message stays in the outbox. A failure to remove it changes nothing.
    try:
        os.unlink(name, dir_fd=directory_fd)
    except OSError:
        return None


def _write_message(directory: str, kind: str, data: bytes) -> bool:
    """Write the data to a new 0600 file. Returns True if it was written."""
    directory_fd = _open_directory(directory)
    if directory_fd is None:
        return False

    written = False
    stamp = time.time_ns()
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW

    try:
        for attempt in range(FILE_NAME_ATTEMPTS):
            name = str(stamp) + "-" + str(attempt) + "-" + kind + ".txt"
            file_fd = None
            try:
                file_fd = os.open(name, flags, FILE_MODE, dir_fd=directory_fd)
            except FileExistsError:
                continue
            except OSError:
                break

            try:
                os.fchmod(file_fd, FILE_MODE)
                view = memoryview(data)
                while len(view) > 0:
                    count = os.write(file_fd, view)
                    view = view[count:]
                written = True
            except OSError:
                written = False
            finally:
                os.close(file_fd)

            if not written:
                _remove_partial_file(directory_fd, name)
            break
    finally:
        os.close(directory_fd)

    return written
