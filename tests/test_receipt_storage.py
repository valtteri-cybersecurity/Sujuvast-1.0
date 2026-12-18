# RECEIPT-02: tests of the receipt object storage adapters (R3, C6).

import os
import stat

import pytest

from carelog.config.errors import ConfigurationError
from carelog.services import receipt_storage
from carelog.services.receipt_storage import (
    LocalReceiptStorage,
    ReceiptObjectExistsError,
    ReceiptObjectMissingError,
    ReceiptStorageError,
    S3ReceiptStorage,
    check_storage_key,
    new_storage_key,
)


TEST_ENVIRONMENT = {"CARELOG_ENV": "test"}


@pytest.fixture
def storage_root(tmp_path):
    root = tmp_path / "receipts"
    root.mkdir(mode=0o700)
    os.chmod(root, 0o700)
    return root


@pytest.fixture
def storage(storage_root):
    return LocalReceiptStorage(storage_root, TEST_ENVIRONMENT)


def test_new_keys_are_random_lowercase_hex():
    first = new_storage_key()
    second = new_storage_key()
    assert first != second
    assert len(first) == 64
    assert check_storage_key(first) == first


@pytest.mark.parametrize(
    "key",
    [
        "",
        "a" * 63,
        "a" * 65,
        "A" * 64,
        "../" + "a" * 61,
        "a" * 62 + "/x",
        "a" * 63 + "\x00",
        "g" * 64,
        b"a" * 64,
        None,
        64,
    ],
)
def test_invalid_keys_are_refused(storage, key):
    with pytest.raises(ReceiptStorageError):
        check_storage_key(key)
    with pytest.raises(ReceiptStorageError):
        storage.read(key)
    with pytest.raises(ReceiptStorageError):
        storage.delete(key)


@pytest.mark.parametrize(
    "environ",
    [
        {"CARELOG_ENV": "production"},
        {"CARELOG_ENV": "staging"},
        {"CARELOG_ENV": "test", "AWS_LAMBDA_FUNCTION_NAME": "x"},
        {"CARELOG_ENV": "Production"},
        {},
    ],
)
def test_local_storage_refuses_production(storage_root, environ):
    with pytest.raises(ConfigurationError):
        LocalReceiptStorage(storage_root, environ)


def test_local_storage_accepts_development(storage_root):
    LocalReceiptStorage(storage_root, {"CARELOG_ENV": "development"})


def test_unsafe_root_is_refused(tmp_path, storage_root):
    with pytest.raises(ConfigurationError):
        LocalReceiptStorage("receipts", TEST_ENVIRONMENT)
    with pytest.raises(ConfigurationError):
        LocalReceiptStorage(tmp_path / "missing", TEST_ENVIRONMENT)

    open_root = tmp_path / "open"
    open_root.mkdir()
    os.chmod(open_root, 0o755)
    with pytest.raises(ConfigurationError):
        LocalReceiptStorage(open_root, TEST_ENVIRONMENT)

    link = tmp_path / "link"
    link.symlink_to(storage_root)
    with pytest.raises(ConfigurationError):
        LocalReceiptStorage(link, TEST_ENVIRONMENT)


def test_put_read_delete(storage, storage_root):
    key = new_storage_key()
    storage.put_new(key, b"encrypted bytes")
    assert storage.read(key) == b"encrypted bytes"

    path = storage_root / key[0:2] / key
    assert stat.S_IMODE(os.lstat(path).st_mode) == 0o600
    assert stat.S_IMODE(os.lstat(storage_root / key[0:2]).st_mode) == 0o700
    # No temporary file is left
    assert os.listdir(storage_root / key[0:2]) == [key]

    storage.delete(key)
    with pytest.raises(ReceiptObjectMissingError):
        storage.read(key)
    # A second delete is not an error
    storage.delete(key)


def test_existing_object_is_never_overwritten(storage):
    key = new_storage_key()
    storage.put_new(key, b"first")
    with pytest.raises(ReceiptObjectExistsError):
        storage.put_new(key, b"second")
    assert storage.read(key) == b"first"


def test_object_size_limits(storage, storage_root):
    key = new_storage_key()
    with pytest.raises(ReceiptStorageError):
        storage.put_new(key, b"")
    with pytest.raises(ReceiptStorageError):
        storage.put_new(key, bytes(receipt_storage.MAX_OBJECT_BYTES + 1))
    with pytest.raises(TypeError):
        storage.put_new(key, bytearray(b"x"))

    # A file that grew too large on disk is not read
    storage.put_new(key, b"x")
    path = storage_root / key[0:2] / key
    os.truncate(path, receipt_storage.MAX_OBJECT_BYTES + 1)
    with pytest.raises(ReceiptStorageError):
        storage.read(key)


def test_largest_object_size():
    from carelog.security import chunked_aead

    assert receipt_storage.MAX_OBJECT_BYTES == chunked_aead.object_size(
        chunked_aead.MAX_FILE_BYTE_LENGTH, chunked_aead.MAX_CHUNK_BYTE_LENGTH
    )


def test_symbolic_links_are_not_followed(storage, storage_root, tmp_path):
    key = new_storage_key()
    outside = tmp_path / "outside"
    outside.write_bytes(b"secret outside the storage")
    directory = storage_root / key[0:2]
    directory.mkdir(mode=0o700)
    (directory / key).symlink_to(outside)

    with pytest.raises(ReceiptStorageError):
        storage.read(key)
    with pytest.raises(ReceiptObjectExistsError):
        storage.put_new(key, b"x")
    assert outside.read_bytes() == b"secret outside the storage"


def test_linked_key_directory_is_refused(storage, storage_root, tmp_path):
    key = new_storage_key()
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir(mode=0o700)
    (storage_root / key[0:2]).symlink_to(elsewhere)

    with pytest.raises(ReceiptStorageError):
        storage.put_new(key, b"x")
    assert os.listdir(elsewhere) == []


def test_list_keys_in_pages(storage, storage_root):
    keys = []
    index = 0
    while index < 5:
        key = new_storage_key()
        storage.put_new(key, b"x")
        keys.append(key)
        index = index + 1
    keys.sort()
    # Files that are not keys are ignored
    (storage_root / "notes.txt").write_bytes(b"x")

    assert storage.list_keys(limit=1000) == keys
    assert storage.list_keys(limit=2) == keys[0:2]
    assert storage.list_keys(after=keys[1], limit=2) == keys[2:4]
    assert storage.list_keys(after=keys[4], limit=10) == []

    for limit in (0, 1001, "5", True):
        with pytest.raises(ReceiptStorageError):
            storage.list_keys(limit=limit)
    with pytest.raises(ReceiptStorageError):
        storage.list_keys(after="../x", limit=5)


def test_missing_object_is_reported(storage):
    with pytest.raises(ReceiptObjectMissingError):
        storage.read(new_storage_key())


def test_errors_hold_no_key_or_path(storage, storage_root):
    key = new_storage_key()
    with pytest.raises(ReceiptStorageError) as error:
        storage.read(key)
    assert key not in str(error.value)
    assert str(storage_root) not in str(error.value)


def test_s3_skeleton_makes_no_calls():
    adapter = S3ReceiptStorage("carelog-receipts-dev", "receipts/")
    key = new_storage_key()
    assert adapter.object_name(key) == "receipts/" + key
    with pytest.raises(ReceiptStorageError):
        adapter.put_new(key, b"x")
    with pytest.raises(ReceiptStorageError):
        adapter.read(key)
    with pytest.raises(ReceiptStorageError):
        adapter.delete(key)
    with pytest.raises(ReceiptStorageError):
        adapter.list_keys()
    with pytest.raises(ReceiptStorageError):
        adapter.read("../" + key[3:])


@pytest.mark.parametrize(
    "bucket, prefix",
    [("ab", ""), ("Bucket", ""), ("bucket", "../x"), ("bucket", "/root"), ("bucket", "a b")],
)
def test_s3_settings_are_checked(bucket, prefix):
    with pytest.raises(ConfigurationError):
        S3ReceiptStorage(bucket, prefix)


def test_storage_module_imports_no_aws_library():
    source = open(receipt_storage.__file__, encoding="utf-8").read()
    for word in ("boto3", "botocore", "import requests", "urllib"):
        assert word not in source
