# RECEIPT-SEC-01: tests of the chunked AES-256-GCM payload format 2 of the
# receipt files. Synthetic keys and data only.

import secrets

import pytest

from carelog.security import chunked_aead
from carelog.security.errors import EncryptedDataError


SMALL_CHUNK = 16


def new_key():
    return secrets.token_bytes(32)


def new_aad():
    return secrets.token_bytes(111)


def seal(plaintext, chunk_size=SMALL_CHUNK, key=None, aad=None):
    if key is None:
        key = new_key()
    if aad is None:
        aad = new_aad()
    stored = chunked_aead.encrypt_chunked(key, plaintext, aad, chunk_size)
    return key, aad, stored


def open_all(key, stored, aad, plaintext_size, chunk_size=SMALL_CHUNK, digest=None):
    if digest is None:
        digest = chunked_aead.object_digest(stored)
    chunks = chunked_aead.open_chunked(
        key, stored, aad, plaintext_size=plaintext_size, chunk_size=chunk_size,
        expected_digest=digest,
    )
    parts = []
    for chunk in chunks:
        parts.append(chunk)
    return b"".join(parts)


def assert_rejected(key, stored, aad, plaintext_size, chunk_size=SMALL_CHUNK, digest=None):
    with pytest.raises(EncryptedDataError):
        open_all(key, stored, aad, plaintext_size, chunk_size, digest)


@pytest.mark.parametrize("size", [1, 15, 16, 17, 32, 100])
def test_round_trip_small_chunks(size):
    plaintext = secrets.token_bytes(size)
    key, aad, stored = seal(plaintext)
    assert len(stored) == chunked_aead.object_size(size, SMALL_CHUNK)
    assert open_all(key, stored, aad, size) == plaintext


@pytest.mark.parametrize("size", [65535, 65536, 3 * 65535 + 5])
def test_round_trip_default_chunks(size):
    plaintext = secrets.token_bytes(size)
    key = new_key()
    aad = new_aad()
    stored = chunked_aead.encrypt_chunked(key, plaintext, aad)
    assert open_all(key, stored, aad, size, chunked_aead.MAX_CHUNK_BYTE_LENGTH) == plaintext


def test_largest_file_has_161_chunks():
    assert chunked_aead.chunk_count(10485760, 65535) == 161
    assert chunked_aead.object_size(10485760, 65535) == 8 + 10485760 + 16 * 161


def test_object_layout():
    key, aad, stored = seal(b"x" * 40)
    assert stored[0] == 2
    # 3 chunks: 16 + 16 + 8 bytes, each with a 16-byte tag
    assert len(stored) == 8 + 40 + 3 * 16
    # The object holds no key material
    assert key not in stored


def test_prefix_is_new_for_every_file():
    key = new_key()
    aad = new_aad()
    first = chunked_aead.encrypt_chunked(key, b"same data", aad, SMALL_CHUNK)
    second = chunked_aead.encrypt_chunked(key, b"same data", aad, SMALL_CHUNK)
    assert first[1:8] != second[1:8]


def test_every_flipped_byte_is_rejected():
    plaintext = secrets.token_bytes(40)
    key, aad, stored = seal(plaintext)
    position = 0
    while position < len(stored):
        changed = bytearray(stored)
        changed[position] = changed[position] ^ 1
        changed = bytes(changed)
        # Also with a digest that matches the changed object, so the tags
        # and the format byte are the checks under test.
        assert_rejected(key, changed, aad, 40, digest=chunked_aead.object_digest(changed))
        position = position + 1


def test_swapped_chunks_are_rejected():
    key, aad, stored = seal(secrets.token_bytes(32))
    first = stored[8:40]
    second = stored[40:72]
    swapped = stored[:8] + second + first
    assert_rejected(key, swapped, aad, 32, digest=chunked_aead.object_digest(swapped))


def test_removed_chunk_is_rejected():
    key, aad, stored = seal(secrets.token_bytes(48))
    # Drop the last chunk and claim a shorter file: the new last chunk was
    # not sealed as final, and the size is part of every chunk's AAD.
    shorter = stored[:8 + 2 * 32]
    assert_rejected(key, shorter, aad, 32, digest=chunked_aead.object_digest(shorter))
    assert_rejected(key, shorter, aad, 48, digest=chunked_aead.object_digest(shorter))


def test_added_chunk_is_rejected():
    key, aad, stored = seal(secrets.token_bytes(32))
    longer = stored + stored[8:40]
    assert_rejected(key, longer, aad, 48, digest=chunked_aead.object_digest(longer))
    assert_rejected(key, longer, aad, 32, digest=chunked_aead.object_digest(longer))


def test_moved_final_flag_is_rejected():
    # Two files of one key cannot be mixed: the final chunk of a 16-byte
    # file put in place of the first chunk of a 32-byte file fails.
    key = new_key()
    aad = new_aad()
    long_object = chunked_aead.encrypt_chunked(key, secrets.token_bytes(32), aad, SMALL_CHUNK)
    short_object = chunked_aead.encrypt_chunked(key, secrets.token_bytes(16), aad, SMALL_CHUNK)
    mixed = long_object[:8] + short_object[8:40] + long_object[40:]
    assert_rejected(key, mixed, aad, 32, digest=chunked_aead.object_digest(mixed))


def test_wrong_key_is_rejected():
    key, aad, stored = seal(secrets.token_bytes(20))
    assert_rejected(new_key(), stored, aad, 20)


def test_wrong_aad_is_rejected():
    # Another organization, receipt, version or field gives another AAD
    key, aad, stored = seal(secrets.token_bytes(20))
    changed = bytearray(aad)
    changed[50] = changed[50] ^ 1
    assert_rejected(key, stored, bytes(changed), 20)


def test_wrong_plaintext_size_is_rejected():
    key, aad, stored = seal(secrets.token_bytes(20))
    assert_rejected(key, stored, aad, 19)
    assert_rejected(key, stored, aad, 21)


def test_wrong_chunk_size_is_rejected():
    key, aad, stored = seal(secrets.token_bytes(40))
    assert_rejected(key, stored, aad, 40, chunk_size=20)


def test_digest_mismatch_is_rejected():
    key, aad, stored = seal(secrets.token_bytes(20))
    assert_rejected(key, stored, aad, 20, digest=secrets.token_bytes(32))


def test_unknown_format_is_rejected():
    key, aad, stored = seal(secrets.token_bytes(20))
    for value in (0, 1, 3, 255):
        changed = bytes([value]) + stored[1:]
        assert_rejected(key, changed, aad, 20, digest=chunked_aead.object_digest(changed))


def test_format_byte_is_authenticated(monkeypatch):
    # L1: with the format check of open_chunked bypassed, an object whose
    # format byte was changed still fails, because the format byte is part
    # of every chunk's AAD.
    key, aad, stored = seal(secrets.token_bytes(40))
    changed = bytes([3]) + stored[1:]
    monkeypatch.setattr(chunked_aead, "PAYLOAD_FORMAT", 3)
    assert_rejected(key, changed, aad, 40, digest=chunked_aead.object_digest(changed))


def test_broken_last_chunk_releases_nothing():
    # The error comes from open_chunked itself, before any chunk is given
    # out, so a caller never streams partial content.
    key, aad, stored = seal(secrets.token_bytes(64))
    changed = bytearray(stored)
    changed[len(changed) - 1] = changed[len(changed) - 1] ^ 1
    changed = bytes(changed)
    with pytest.raises(EncryptedDataError):
        chunked_aead.open_chunked(
            key, changed, aad, plaintext_size=64, chunk_size=SMALL_CHUNK,
            expected_digest=chunked_aead.object_digest(changed),
        )


def test_chunks_are_given_one_at_a_time():
    plaintext = secrets.token_bytes(40)
    key, aad, stored = seal(plaintext)
    chunks = chunked_aead.open_chunked(
        key, stored, aad, plaintext_size=40, chunk_size=SMALL_CHUNK,
        expected_digest=chunked_aead.object_digest(stored),
    )
    sizes = []
    for chunk in chunks:
        sizes.append(len(chunk))
    assert sizes == [16, 16, 8]


@pytest.mark.parametrize(
    "size, chunk_size, error",
    [
        (0, 16, ValueError),
        (10485761, 65535, ValueError),
        (10, 0, ValueError),
        (10, 65536, ValueError),
        (True, 16, TypeError),
        (10, 16.0, TypeError),
    ],
)
def test_invalid_sizes_are_refused(size, chunk_size, error):
    with pytest.raises(error):
        chunked_aead.object_size(size, chunk_size)


def test_invalid_inputs_are_refused():
    aad = new_aad()
    with pytest.raises(ValueError):
        chunked_aead.encrypt_chunked(secrets.token_bytes(16), b"x", aad)
    with pytest.raises(TypeError):
        chunked_aead.encrypt_chunked(bytearray(32), b"x", aad)
    with pytest.raises(ValueError):
        # Version 1 AAD (61 bytes) is never accepted for files
        chunked_aead.encrypt_chunked(new_key(), b"x", secrets.token_bytes(61))
    with pytest.raises(ValueError):
        chunked_aead.encrypt_chunked(new_key(), b"", aad)
    with pytest.raises(TypeError):
        chunked_aead.encrypt_chunked(new_key(), bytearray(b"x"), aad)

    key, aad, stored = seal(b"abc")
    with pytest.raises(ValueError):
        chunked_aead.open_chunked(
            key, stored, aad, plaintext_size=3, chunk_size=SMALL_CHUNK,
            expected_digest=secrets.token_bytes(31),
        )
