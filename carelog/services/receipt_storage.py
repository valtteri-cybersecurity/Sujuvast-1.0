# RECEIPT-02: object storage of the encrypted receipt files (R3, C6).
#
# The stored objects are the chunked AEAD objects of
# carelog/security/chunked_aead.py: never plaintext, never key material.
# The database row (expense_attachments) holds everything else.
#
# Rules of every adapter:
#   - The storage key is made by the server (new_storage_key: 32 random
#     bytes as 64 lowercase hex characters). It holds no organization,
#     client, user or file name. Every key is checked before it is used, and
#     a path or object name is built from a checked key only.
#   - put_new never overwrites: an existing key is an error
#     (ReceiptObjectExistsError). A replacement is a new key.
#   - read refuses an object above the largest possible object size.
#   - delete of a missing key is not an error (the sweeper may run twice).
#   - list_keys gives keys in order, in bounded pages, and stored_at the
#     write time of an object, for the orphan sweep.
#   - Error messages are fixed and never hold a key, a path or content.
#
# LocalReceiptStorage is for development and tests only: it refuses to start
# unless CARELOG_ENV is development or test. S3ReceiptStorage is a skeleton
# without AWS calls and without a new dependency; the bucket, its policy and
# the IAM role are A's and the owner's decision.

import os
import secrets
import stat
from datetime import datetime, timezone
from pathlib import Path

from carelog.config.errors import ConfigurationError
from carelog.config.runtime_mode import NON_PRODUCTION_MODES, get_runtime_mode


STORAGE_KEY_BYTES = 32
STORAGE_KEY_LENGTH = 2 * STORAGE_KEY_BYTES
STORAGE_KEY_CHARACTERS = "0123456789abcdef"

# Largest stored object: a 10 MiB file in 161 chunks of at most 65,535
# bytes, with the 8-byte header and a 16-byte tag per chunk (payload format 2
# of the Security Layer, which only the security package may import).
MAX_OBJECT_BYTES = 8 + 10485760 + 16 * 161

MAX_LIST_LIMIT = 1000

LOCAL_MODE_ERROR = "the local receipt storage is allowed only in development and test"
LOCAL_ROOT_ERROR = "the local receipt storage directory is missing or unsafe"
STORAGE_KEY_ERROR = "invalid receipt storage key"
OBJECT_EXISTS_ERROR = "the receipt object already exists"
OBJECT_MISSING_ERROR = "the receipt object does not exist"
OBJECT_SIZE_ERROR = "invalid receipt object size"
OBJECT_TYPE_ERROR = "a receipt object must be bytes"
LIST_ARGUMENT_ERROR = "invalid receipt object list arguments"
S3_NOT_WIRED_ERROR = "the S3 receipt storage is not wired"
S3_SETTINGS_ERROR = "invalid S3 receipt storage settings"


class ReceiptStorageError(RuntimeError):
    # A failure of the object storage. The message is fixed.
    pass


class ReceiptObjectExistsError(ReceiptStorageError):
    pass


class ReceiptObjectMissingError(ReceiptStorageError):
    pass


def new_storage_key() -> str:
    """Return a new random storage key: 64 lowercase hexadecimal characters."""
    key = secrets.token_hex(STORAGE_KEY_BYTES)
    check_storage_key(key)
    return key


def check_storage_key(key) -> str:
    """Return the key if it is exactly 64 lowercase hexadecimal characters."""
    if type(key) is not str or len(key) != STORAGE_KEY_LENGTH:
        raise ReceiptStorageError(STORAGE_KEY_ERROR)
    for character in key:
        if character not in STORAGE_KEY_CHARACTERS:
            raise ReceiptStorageError(STORAGE_KEY_ERROR)
    return key


def check_object(data) -> bytes:
    if type(data) is not bytes:
        raise TypeError(OBJECT_TYPE_ERROR)
    if len(data) < 1 or len(data) > MAX_OBJECT_BYTES:
        raise ReceiptStorageError(OBJECT_SIZE_ERROR)
    return data


def check_list_arguments(after, limit):
    if after is not None:
        check_storage_key(after)
    if type(limit) is not int or limit < 1 or limit > MAX_LIST_LIMIT:
        raise ReceiptStorageError(LIST_ARGUMENT_ERROR)


class LocalReceiptStorage:
    """Encrypted receipt objects as files of one private directory.

    Development and tests only. Files have mode 0600 and directories 0700;
    a file is written under a temporary name and linked to its final name,
    so a crash never leaves a partial object and an existing object is never
    replaced. Symbolic links are never followed.
    """

    def __init__(self, root, environ=None):
        mode = get_runtime_mode(environ)
        if mode not in NON_PRODUCTION_MODES:
            raise ConfigurationError(LOCAL_MODE_ERROR)

        root = Path(root)
        if not root.is_absolute():
            raise ConfigurationError(LOCAL_ROOT_ERROR)
        check_private_directory(root)
        self.root = root

    def put_new(self, key: str, data: bytes) -> None:
        check_storage_key(key)
        check_object(data)
        directory = self._directory(key, create=True)
        final_path = directory / key
        temporary_path = directory / (".tmp-" + secrets.token_hex(16))

        descriptor = os.open(
            temporary_path,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
            0o600,
        )
        try:
            try:
                remaining = data
                while remaining:
                    written = os.write(descriptor, remaining)
                    remaining = remaining[written:]
                os.fsync(descriptor)
            finally:
                os.close(descriptor)

            try:
                # link fails when the final name exists: no overwrite
                os.link(temporary_path, final_path, follow_symlinks=False)
            except FileExistsError:
                raise ReceiptObjectExistsError(OBJECT_EXISTS_ERROR) from None
        finally:
            temporary_path.unlink(missing_ok=True)

        sync_directory(directory)

    def read(self, key: str) -> bytes:
        check_storage_key(key)
        path = self._directory(key, create=False) / key
        try:
            descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
        except FileNotFoundError:
            raise ReceiptObjectMissingError(OBJECT_MISSING_ERROR) from None
        except OSError:
            # A symbolic link or any other unexpected file
            raise ReceiptStorageError(OBJECT_MISSING_ERROR) from None

        try:
            status = os.fstat(descriptor)
            if not stat.S_ISREG(status.st_mode):
                raise ReceiptStorageError(OBJECT_MISSING_ERROR)
            if status.st_size < 1 or status.st_size > MAX_OBJECT_BYTES:
                raise ReceiptStorageError(OBJECT_SIZE_ERROR)
            parts = []
            total = 0
            while True:
                part = os.read(descriptor, 1048576)
                if not part:
                    break
                total = total + len(part)
                if total > MAX_OBJECT_BYTES:
                    raise ReceiptStorageError(OBJECT_SIZE_ERROR)
                parts.append(part)
        finally:
            os.close(descriptor)

        return b"".join(parts)

    def delete(self, key: str) -> None:
        check_storage_key(key)
        directory = self._directory(key, create=False)
        try:
            os.unlink(directory / key)
        except FileNotFoundError:
            return
        sync_directory(directory)

    def stored_at(self, key: str) -> datetime:
        """Return when the object was written (UTC, without a time zone)."""
        check_storage_key(key)
        path = self._directory(key, create=False) / key
        try:
            status = os.lstat(path)
        except FileNotFoundError:
            raise ReceiptObjectMissingError(OBJECT_MISSING_ERROR) from None
        if not stat.S_ISREG(status.st_mode):
            raise ReceiptStorageError(OBJECT_MISSING_ERROR)
        return datetime.fromtimestamp(status.st_mtime, timezone.utc).replace(tzinfo=None)

    def list_keys(self, after: str | None = None, limit: int = 100) -> list[str]:
        """Return up to limit stored keys greater than after, in order."""
        check_list_arguments(after, limit)
        keys = []
        for prefix in sorted(os.listdir(self.root)):
            if not is_key_prefix(prefix):
                continue
            if after is not None and prefix < after[0:2]:
                continue
            directory = self.root / prefix
            if not is_private_directory(directory):
                continue
            for name in sorted(os.listdir(directory)):
                if not is_storage_key(name) or name[0:2] != prefix:
                    continue
                if after is not None and name <= after:
                    continue
                keys.append(name)
                if len(keys) == limit:
                    return keys
        return keys

    def _directory(self, key, create):
        # The path comes from the checked key only: root / key[0:2]
        directory = self.root / key[0:2]
        if create:
            try:
                os.mkdir(directory, 0o700)
            except FileExistsError:
                pass
        if not is_private_directory(directory):
            if not create and not os.path.lexists(directory):
                raise ReceiptObjectMissingError(OBJECT_MISSING_ERROR)
            raise ReceiptStorageError(LOCAL_ROOT_ERROR)
        return directory


class UnavailableReceiptStorage:
    """The storage of a process without a configured receipt storage.

    Every operation refuses, so receipts without files keep working and a
    file operation fails closed.
    """

    def put_new(self, key: str, data: bytes) -> None:
        raise ReceiptStorageError(S3_NOT_WIRED_ERROR)

    def read(self, key: str) -> bytes:
        raise ReceiptStorageError(S3_NOT_WIRED_ERROR)

    def delete(self, key: str) -> None:
        raise ReceiptStorageError(S3_NOT_WIRED_ERROR)

    def stored_at(self, key: str) -> datetime:
        raise ReceiptStorageError(S3_NOT_WIRED_ERROR)

    def list_keys(self, after: str | None = None, limit: int = 100) -> list[str]:
        raise ReceiptStorageError(S3_NOT_WIRED_ERROR)


class S3ReceiptStorage:
    """Skeleton of the S3 adapter. Not wired: every operation refuses.

    The intended calls, for A's and the owner's bucket decision:
        put_new  PutObject with IfNoneMatch "*" (no overwrite) and
                 ServerSideEncryption AES256 (SSE-S3), content type
                 application/octet-stream, object name prefix + key;
        read     GetObject, refused above MAX_OBJECT_BYTES;
        delete   DeleteObject;
        list     ListObjectsV2 with StartAfter and MaxKeys.
    No presigned URL is ever given to a browser; the server streams.
    """

    def __init__(self, bucket: str, prefix: str):
        if type(bucket) is not str or len(bucket) < 3 or len(bucket) > 63:
            raise ConfigurationError(S3_SETTINGS_ERROR)
        if type(prefix) is not str or len(prefix) > 64:
            raise ConfigurationError(S3_SETTINGS_ERROR)
        for character in bucket + prefix:
            if character not in "abcdefghijklmnopqrstuvwxyz0123456789-./":
                raise ConfigurationError(S3_SETTINGS_ERROR)
        if ".." in prefix or prefix.startswith("/"):
            raise ConfigurationError(S3_SETTINGS_ERROR)
        self.bucket = bucket
        self.prefix = prefix

    def object_name(self, key: str) -> str:
        return self.prefix + check_storage_key(key)

    def put_new(self, key: str, data: bytes) -> None:
        check_storage_key(key)
        check_object(data)
        raise ReceiptStorageError(S3_NOT_WIRED_ERROR)

    def read(self, key: str) -> bytes:
        check_storage_key(key)
        raise ReceiptStorageError(S3_NOT_WIRED_ERROR)

    def delete(self, key: str) -> None:
        check_storage_key(key)
        raise ReceiptStorageError(S3_NOT_WIRED_ERROR)

    def stored_at(self, key: str) -> datetime:
        # HeadObject LastModified when wired
        check_storage_key(key)
        raise ReceiptStorageError(S3_NOT_WIRED_ERROR)

    def list_keys(self, after: str | None = None, limit: int = 100) -> list[str]:
        check_list_arguments(after, limit)
        raise ReceiptStorageError(S3_NOT_WIRED_ERROR)


def is_storage_key(name):
    try:
        check_storage_key(name)
    except ReceiptStorageError:
        return False
    return True


def is_key_prefix(name):
    if len(name) != 2:
        return False
    for character in name:
        if character not in STORAGE_KEY_CHARACTERS:
            return False
    return True


def is_private_directory(path):
    # A real directory (not a link) of the current user with mode 0700
    try:
        status = os.lstat(path)
    except FileNotFoundError:
        return False
    if not stat.S_ISDIR(status.st_mode):
        return False
    if status.st_uid != os.geteuid():
        return False
    if status.st_mode & 0o077:
        return False
    return True


def check_private_directory(path):
    if not is_private_directory(path):
        raise ConfigurationError(LOCAL_ROOT_ERROR)


def sync_directory(directory):
    descriptor = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)
