"""Chunked AES-256-GCM for receipt files: payload format 2 (RECEIPT-SEC-01).

A file is split into chunks of at most 65,535 bytes (the limit of aead.py)
and every chunk is encrypted with the same data key, which is new for every
file version and never used for anything else. The stored object has these
parts in this order and nothing else:

    payload format    1 byte, the value 2
    nonce prefix      7 random bytes
    chunk 0           ciphertext and its 16-byte tag
    ...
    chunk n - 1       the final chunk, the only one that may be shorter

The nonce of chunk i is prefix || i (4 bytes, big endian) || final flag
(1 byte: 1 for the last chunk, else 0). The data key is new for every file,
so a nonce never repeats under one key. The AAD of chunk i is the AAD of
version 2 of the field (111 bytes: organization, record and revision) ||
payload format (1 byte) || i (4 bytes) || final flag || plaintext size
(8 bytes). The format byte in the AAD binds the format to every tag and
separates format 2 from any later format. Changing, swapping,
removing, adding or truncating a chunk, moving the final flag, or using the
object for another receipt, version, organization or size makes the
decryption fail.

The object holds no key material: the wrapped data key, its KEK id and
version and the data key id are stored in the database row.

Reading checks everything before any plaintext is released: the SHA-256 of
the stored object, its exact size, its format byte and the tag of every
chunk. Only then the chunks are decrypted again, one at a time, so at most
one plaintext chunk is held in memory and a broken object never gives
partial content.

Performance: a read therefore runs AES-GCM twice over the file (a 10 MiB
file is about 2 x 10 MiB of AES-GCM, a few milliseconds) and asks the key
provider nothing more; that price is accepted (RECEIPT-SEC-01 L2).

This is a low-level building block of the Security Layer. It does not ask
the key provider for keys and does not open any write gate; the caller
gets the data key from the envelope code.
"""

import hashlib
import hmac
import secrets

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from carelog.security.aead import (
    AAD_V2_BYTE_LENGTH,
    KEY_BYTE_LENGTH,
    MAX_PLAINTEXT_BYTE_LENGTH,
    REJECTED_DATA_ERROR,
    TAG_BYTE_LENGTH,
)
from carelog.security.errors import EncryptedDataError


PAYLOAD_FORMAT = 2
PREFIX_BYTE_LENGTH = 7
HEADER_BYTE_LENGTH = 1 + PREFIX_BYTE_LENGTH
INDEX_BYTE_LENGTH = 4
SIZE_BYTE_LENGTH = 8
DIGEST_BYTE_LENGTH = 32

# Largest plaintext file (10 MiB) and largest chunk
MAX_FILE_BYTE_LENGTH = 10485760
MAX_CHUNK_BYTE_LENGTH = MAX_PLAINTEXT_BYTE_LENGTH

FINAL_FLAG = 1
NOT_FINAL_FLAG = 0

KEY_TYPE_ERROR = "key must be bytes"
PLAINTEXT_TYPE_ERROR = "plaintext must be bytes"
AAD_TYPE_ERROR = "aad must be bytes"
OBJECT_TYPE_ERROR = "stored object must be bytes"
DIGEST_TYPE_ERROR = "digest must be bytes"
SIZE_TYPE_ERROR = "size must be an integer"
KEY_LENGTH_ERROR = "invalid key length"
PLAINTEXT_LENGTH_ERROR = "invalid plaintext length"
AAD_LENGTH_ERROR = "invalid aad length"
CHUNK_SIZE_ERROR = "invalid chunk size"
DIGEST_LENGTH_ERROR = "invalid digest length"


def chunk_count(plaintext_size: int, chunk_size: int) -> int:
    """Return the number of chunks of a file of plaintext_size bytes."""
    _check_sizes(plaintext_size, chunk_size)
    return (plaintext_size + chunk_size - 1) // chunk_size


def object_size(plaintext_size: int, chunk_size: int) -> int:
    """Return the exact size of the stored object of a file."""
    count = chunk_count(plaintext_size, chunk_size)
    return HEADER_BYTE_LENGTH + plaintext_size + count * TAG_BYTE_LENGTH


def object_digest(stored: bytes) -> bytes:
    """Return the SHA-256 of a stored object (ciphertext_sha256 of its row)."""
    _check_bytes_type(stored, OBJECT_TYPE_ERROR)
    return hashlib.sha256(stored).digest()


def encrypt_chunked(key: bytes, plaintext: bytes, aad: bytes,
                    chunk_size: int = MAX_CHUNK_BYTE_LENGTH) -> bytes:
    """Encrypt a whole file and return the stored object.

    key must be a new data key of 32 bytes, used for this file only. aad is
    the 111-byte AAD of version 2 of the file's field.
    """
    _check_key(key)
    _check_bytes_type(plaintext, PLAINTEXT_TYPE_ERROR)
    _check_aad(aad)
    _check_sizes(len(plaintext), chunk_size)

    # The prefix is created here for every file, so a caller cannot choose
    # or repeat it.
    prefix = secrets.token_bytes(PREFIX_BYTE_LENGTH)
    cipher = AESGCM(key)
    parts = [bytes([PAYLOAD_FORMAT]), prefix]

    plaintext_size = len(plaintext)
    count = chunk_count(plaintext_size, chunk_size)
    index = 0
    while index < count:
        start = index * chunk_size
        end = start + chunk_size
        if end > plaintext_size:
            end = plaintext_size
        final = _final_flag(index, count)
        nonce = _nonce(prefix, index, final)
        chunk_aad = _chunk_aad(aad, index, final, plaintext_size)
        parts.append(cipher.encrypt(nonce, plaintext[start:end], chunk_aad))
        index = index + 1

    return b"".join(parts)


def open_chunked(key: bytes, stored: bytes, aad: bytes, *, plaintext_size: int,
                 chunk_size: int, expected_digest: bytes):
    """Verify a stored object completely and return an iterator of its chunks.

    Every check runs before this function returns, so an object that is
    not authentic raises EncryptedDataError here and no plaintext is ever
    released. The returned iterator decrypts one chunk at a time.
    """
    _check_key(key)
    _check_aad(aad)
    check_stored_object(
        stored,
        plaintext_size=plaintext_size,
        chunk_size=chunk_size,
        expected_digest=expected_digest,
    )

    # Every tag is checked before the first chunk is given out. The
    # plaintext of this pass is dropped at once.
    for chunk in _decrypt_chunks(key, stored, aad, plaintext_size, chunk_size):
        del chunk

    return _decrypt_chunks(key, stored, aad, plaintext_size, chunk_size)


def check_stored_object(stored: bytes, *, plaintext_size: int, chunk_size: int,
                        expected_digest: bytes) -> None:
    """Check a stored object without any key: digest, exact size and format.

    Passing this check does not prove that the object is authentic; only the
    tags do. It lets a caller refuse a damaged or swapped object before it
    asks the key provider for the data key.
    """
    _check_bytes_type(stored, OBJECT_TYPE_ERROR)
    _check_sizes(plaintext_size, chunk_size)
    _check_bytes_type(expected_digest, DIGEST_TYPE_ERROR)
    if len(expected_digest) != DIGEST_BYTE_LENGTH:
        raise ValueError(DIGEST_LENGTH_ERROR)

    # Integrity of the whole object first
    if not hmac.compare_digest(object_digest(stored), expected_digest):
        raise EncryptedDataError(REJECTED_DATA_ERROR)
    if len(stored) != object_size(plaintext_size, chunk_size):
        raise EncryptedDataError(REJECTED_DATA_ERROR)
    if stored[0] != PAYLOAD_FORMAT:
        raise EncryptedDataError(REJECTED_DATA_ERROR)


def _decrypt_chunks(key, stored, aad, plaintext_size, chunk_size):
    # A generator: decrypts and yields one chunk at a time.
    cipher = AESGCM(key)
    prefix = stored[1:HEADER_BYTE_LENGTH]
    count = chunk_count(plaintext_size, chunk_size)
    position = HEADER_BYTE_LENGTH
    index = 0
    while index < count:
        length = chunk_size
        if index == count - 1:
            length = plaintext_size - index * chunk_size
        end = position + length + TAG_BYTE_LENGTH
        final = _final_flag(index, count)
        nonce = _nonce(prefix, index, final)
        chunk_aad = _chunk_aad(aad, index, final, plaintext_size)

        plaintext = None
        try:
            plaintext = cipher.decrypt(nonce, stored[position:end], chunk_aad)
        except InvalidTag:
            # Raised below, outside this block, so the library error is not
            # attached to the new error.
            pass
        if plaintext is None:
            raise EncryptedDataError(REJECTED_DATA_ERROR)

        yield plaintext
        position = end
        index = index + 1


def _final_flag(index, count):
    if index == count - 1:
        return FINAL_FLAG
    return NOT_FINAL_FLAG


def _nonce(prefix, index, final):
    return prefix + index.to_bytes(INDEX_BYTE_LENGTH, "big") + bytes([final])


def _chunk_aad(aad, index, final, plaintext_size):
    return (
        aad
        + bytes([PAYLOAD_FORMAT])
        + index.to_bytes(INDEX_BYTE_LENGTH, "big")
        + bytes([final])
        + plaintext_size.to_bytes(SIZE_BYTE_LENGTH, "big")
    )


def _check_bytes_type(value, error_message):
    # The exact type: bytearray, memoryview and subclasses are refused.
    if type(value) is not bytes:
        raise TypeError(error_message)


def _check_key(key):
    _check_bytes_type(key, KEY_TYPE_ERROR)
    if len(key) != KEY_BYTE_LENGTH:
        raise ValueError(KEY_LENGTH_ERROR)


def _check_aad(aad):
    # Only the AAD of version 2: an object is always bound to its
    # organization.
    _check_bytes_type(aad, AAD_TYPE_ERROR)
    if len(aad) != AAD_V2_BYTE_LENGTH:
        raise ValueError(AAD_LENGTH_ERROR)


def _check_sizes(plaintext_size, chunk_size):
    if type(plaintext_size) is not int or type(chunk_size) is not int:
        raise TypeError(SIZE_TYPE_ERROR)
    if plaintext_size < 1 or plaintext_size > MAX_FILE_BYTE_LENGTH:
        raise ValueError(PLAINTEXT_LENGTH_ERROR)
    if chunk_size < 1 or chunk_size > MAX_CHUNK_BYTE_LENGTH:
        raise ValueError(CHUNK_SIZE_ERROR)
