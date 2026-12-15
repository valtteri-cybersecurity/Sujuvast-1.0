# RECEIPT-02: tests of the receipt file checks and metadata removal (R2).
# The files are synthetic byte structures; nothing is decoded.

import struct
import zlib

import pytest

from carelog.services import receipt_files
from carelog.services.receipt_files import ReceiptFileError, clean_receipt_file


# Personal data that must never survive the cleaning
SECRET_TEXTS = (b"GPSLatitude 60.1699", b"Matti Meikalainen", b"Apteekki", b"2026:12:13 10:00")


def jpeg_segment(marker, payload):
    return bytes([0xFF, marker]) + struct.pack(">H", len(payload) + 2) + payload


def jpeg_frame(width=640, height=480, marker=0xC0):
    payload = bytes([8]) + struct.pack(">HH", height, width) + bytes([3, 1, 0x22, 0, 2, 0x11, 1, 3, 0x11, 1])
    return jpeg_segment(marker, payload)


def make_jpeg(width=640, height=480, extra_before=b"", extra_scan=b"", trailing=b"",
              frame_marker=0xC0, second_scan=b""):
    entropy = b"\x12\x34\xff\x00\x56\xff\xd0\x78" + extra_scan
    parts = [
        b"\xff\xd8",
        jpeg_segment(0xE0, b"JFIF\x00\x01\x01\x00\x00\x48\x00\x48\x00\x00"),
        jpeg_segment(0xE1, b"Exif\x00\x00" + SECRET_TEXTS[0] + SECRET_TEXTS[3]),
        jpeg_segment(0xE1, b"http://ns.adobe.com/xap/1.0/\x00" + SECRET_TEXTS[1]),
        jpeg_segment(0xED, b"Photoshop 3.0\x00" + SECRET_TEXTS[2]),
        jpeg_segment(0xFE, SECRET_TEXTS[1]),
        extra_before,
        jpeg_segment(0xDB, bytes(65)),
        jpeg_frame(width, height, frame_marker),
        jpeg_segment(0xC4, bytes(20)),
        jpeg_segment(0xDA, bytes([3, 1, 0, 2, 0x11, 3, 0x11, 0, 0x3F, 0])),
        entropy,
        second_scan,
        b"\xff\xd9",
        trailing,
    ]
    return b"".join(parts)


def png_chunk(chunk_type, body):
    crc = zlib.crc32(chunk_type + body)
    return struct.pack(">I", len(body)) + chunk_type + body + struct.pack(">I", crc)


def make_png(width=4, height=3, extra=(), trailing=b""):
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    rows = b""
    row = 0
    while row < height:
        rows = rows + b"\x00" + bytes(width * 3)
        row = row + 1
    parts = [receipt_files.PNG_SIGNATURE, png_chunk(b"IHDR", header)]
    for chunk in extra:
        parts.append(chunk)
    parts.append(png_chunk(b"IDAT", zlib.compress(rows)))
    parts.append(png_chunk(b"IEND", b""))
    parts.append(trailing)
    return b"".join(parts)


def metadata_chunks():
    return (
        png_chunk(b"tEXt", b"Author\x00" + SECRET_TEXTS[1]),
        png_chunk(b"iTXt", b"Location\x00\x00\x00\x00\x00" + SECRET_TEXTS[0]),
        png_chunk(b"zTXt", b"Comment\x00\x00" + zlib.compress(SECRET_TEXTS[2])),
        png_chunk(b"eXIf", b"MM\x00*" + SECRET_TEXTS[0]),
        png_chunk(b"tIME", b"\x07\xea\x0c\x0d\x0a\x00\x00"),
        png_chunk(b"iCCP", b"Matti profile\x00\x00" + zlib.compress(b"icc")),
        png_chunk(b"prVt", SECRET_TEXTS[2]),
        png_chunk(b"gAMA", struct.pack(">I", 45455)),
        png_chunk(b"pHYs", struct.pack(">IIB", 2835, 2835, 1)),
    )


def assert_refused(data, reason):
    with pytest.raises(ReceiptFileError) as error:
        clean_receipt_file(data)
    assert error.value.reason == reason
    for text in SECRET_TEXTS:
        assert text.decode("ascii", "replace") not in str(error.value)


def assert_no_secrets(data):
    for text in SECRET_TEXTS:
        assert text not in data


# Type and size


@pytest.mark.parametrize(
    "data",
    [
        b"<svg xmlns='http://www.w3.org/2000/svg'><script>alert(1)</script></svg>",
        b"<!DOCTYPE html><html><script>alert(1)</script></html>",
        b"GIF89a\x01\x00\x01\x00",
        b"\x00\x00\x00\x18ftypheic",
        b"II*\x00\x08\x00\x00\x00",
        b"plain text",
        b"\xff\xd8",
    ],
)
def test_other_types_are_refused(data):
    assert_refused(data, "type")


def test_empty_and_too_large_files_are_refused():
    assert_refused(b"", "size")
    too_large = b"%PDF-1.7\n" + bytes(receipt_files.MAX_FILE_BYTES)
    assert_refused(too_large, "size")


def test_only_bytes_are_accepted():
    with pytest.raises(TypeError):
        clean_receipt_file(bytearray(make_png()))


# JPEG


def test_jpeg_metadata_is_removed():
    cleaned = clean_receipt_file(make_jpeg(trailing=b"Samsung trailer " + SECRET_TEXTS[0]))
    assert cleaned.content_type_code == receipt_files.CONTENT_TYPE_JPEG
    assert cleaned.media_type == "image/jpeg"
    assert (cleaned.width, cleaned.height) == (640, 480)
    assert_no_secrets(cleaned.data)
    assert b"JFIF" not in cleaned.data
    assert b"Exif" not in cleaned.data
    assert cleaned.data.startswith(b"\xff\xd8\xff\xdb")
    assert cleaned.data.endswith(b"\xff\xd9")
    # The scan data with its stuffed byte and restart marker is unchanged
    assert b"\x12\x34\xff\x00\x56\xff\xd0\x78" in cleaned.data


def test_jpeg_cleaning_is_stable():
    once = clean_receipt_file(make_jpeg()).data
    twice = clean_receipt_file(once).data
    assert once == twice


def test_jpeg_adobe_segment_is_kept():
    adobe = jpeg_segment(0xEE, b"Adobe\x00\x64\x00\x00\x00\x00\x01")
    cleaned = clean_receipt_file(make_jpeg(extra_before=adobe))
    assert adobe in cleaned.data

    long_adobe = jpeg_segment(0xEE, b"Adobe" + SECRET_TEXTS[1])
    cleaned = clean_receipt_file(make_jpeg(extra_before=long_adobe))
    assert_no_secrets(cleaned.data)


def test_jpeg_metadata_between_progressive_scans_is_removed():
    second_scan = (
        jpeg_segment(0xE1, b"Exif\x00\x00" + SECRET_TEXTS[0])
        + jpeg_segment(0xC4, bytes(20))
        + jpeg_segment(0xDA, bytes([3, 1, 0, 2, 0x11, 3, 0x11, 0, 0x3F, 0]))
        + b"\x9a\xbc"
    )
    cleaned = clean_receipt_file(make_jpeg(frame_marker=0xC2, second_scan=second_scan))
    assert_no_secrets(cleaned.data)
    assert cleaned.data.count(b"\xff\xda") == 2


@pytest.mark.parametrize("marker", [0xC3, 0xC5, 0xC9, 0xCB, 0xF7])
def test_unsupported_jpeg_frames_are_refused(marker):
    assert_refused(make_jpeg(frame_marker=marker), "structure")


def test_jpeg_without_frame_or_scan_is_refused():
    data = b"\xff\xd8" + jpeg_segment(0xDB, bytes(65)) + b"\xff\xd9"
    assert_refused(data, "structure")
    data = b"\xff\xd8" + jpeg_segment(0xDB, bytes(65)) + jpeg_frame() + b"\xff\xd9"
    assert_refused(data, "structure")


def test_jpeg_with_two_frames_is_refused():
    assert_refused(make_jpeg(extra_before=jpeg_frame()), "structure")


@pytest.mark.parametrize(
    "data",
    [
        # Cut inside a segment, inside the scan, before the end marker
        make_jpeg()[:30],
        make_jpeg()[:-4],
        make_jpeg()[:-2],
        # A length that points past the end
        b"\xff\xd8\xff\xe1\xff\xff" + bytes(10),
        # A length below 2
        b"\xff\xd8\xff\xdb\x00\x01" + bytes(10),
        # A restart marker outside the scan, a second start marker
        b"\xff\xd8\xff\xd0" + make_jpeg()[2:],
        b"\xff\xd8\xff\xd8" + make_jpeg()[2:],
        # A byte that is not a marker between segments
        make_jpeg(extra_before=b"\x00"),
    ],
)
def test_broken_jpeg_is_refused(data):
    assert_refused(data, "structure")


@pytest.mark.parametrize("width, height", [(0, 480), (640, 0)])
def test_jpeg_without_dimensions_is_refused(width, height):
    assert_refused(make_jpeg(width=width, height=height), "structure")


def test_jpeg_image_bomb_is_refused():
    # 65,535 x 65,535 pixels, a few hundred bytes of file
    assert_refused(make_jpeg(width=65535, height=65535), "dimensions")
    clean_receipt_file(make_jpeg(width=8000, height=5000))
    assert_refused(make_jpeg(width=8000, height=5001), "dimensions")


# PNG


def test_png_metadata_is_removed():
    cleaned = clean_receipt_file(make_png(extra=metadata_chunks(), trailing=SECRET_TEXTS[1]))
    assert cleaned.content_type_code == receipt_files.CONTENT_TYPE_PNG
    assert cleaned.media_type == "image/png"
    assert (cleaned.width, cleaned.height) == (4, 3)
    assert_no_secrets(cleaned.data)
    for chunk_type in (b"tEXt", b"iTXt", b"zTXt", b"eXIf", b"tIME", b"iCCP", b"prVt"):
        assert chunk_type not in cleaned.data
    # Display chunks stay
    assert b"gAMA" in cleaned.data
    assert b"pHYs" in cleaned.data
    assert cleaned.data.endswith(png_chunk(b"IEND", b""))


def test_png_without_metadata_is_unchanged():
    data = make_png()
    assert clean_receipt_file(data).data == data


def test_png_with_wrong_crc_is_refused():
    data = bytearray(make_png(extra=metadata_chunks()))
    # The CRC of the IHDR chunk ends at byte 8 + 4 + 4 + 13 + 4 = 33
    data[32] = data[32] ^ 1
    assert_refused(bytes(data), "structure")

    # A broken CRC in a chunk that would be removed is refused too
    broken = png_chunk(b"tEXt", b"x")[:-1] + b"\x00"
    assert_refused(make_png(extra=(broken,)), "structure")


@pytest.mark.parametrize(
    "data",
    [
        # IHDR not first, twice, or with the wrong length
        receipt_files.PNG_SIGNATURE + png_chunk(b"gAMA", bytes(4)) + make_png()[8:],
        make_png(extra=(png_chunk(b"IHDR", struct.pack(">IIBBBBB", 4, 3, 8, 2, 0, 0, 0)),)),
        receipt_files.PNG_SIGNATURE + png_chunk(b"IHDR", bytes(12)),
        # Unknown critical chunk
        make_png(extra=(png_chunk(b"ABCD", b"x"),)),
        # Invalid chunk type characters
        make_png(extra=(png_chunk(b"te1t", b"x"),)),
        # Cut, no IEND, no IDAT, IEND with data
        make_png()[:-6],
        make_png()[:-12],
        receipt_files.PNG_SIGNATURE + png_chunk(b"IHDR", struct.pack(">IIBBBBB", 4, 3, 8, 2, 0, 0, 0))
        + png_chunk(b"IEND", b""),
        make_png()[:-12] + png_chunk(b"IEND", b"x"),
        # A length that points past the end
        receipt_files.PNG_SIGNATURE + b"\x7f\xff\xff\xffIHDR" + bytes(17),
    ],
)
def test_broken_png_is_refused(data):
    assert_refused(data, "structure")


def test_png_image_bomb_is_refused():
    header = struct.pack(">IIBBBBB", 100000, 100000, 8, 2, 0, 0, 0)
    data = receipt_files.PNG_SIGNATURE + png_chunk(b"IHDR", header) + png_chunk(b"IDAT", b"x")
    data = data + png_chunk(b"IEND", b"")
    assert_refused(data, "dimensions")


@pytest.mark.parametrize("width, height", [(0, 3), (4, 0)])
def test_png_without_dimensions_is_refused(width, height):
    assert_refused(make_png(width=width, height=height), "structure")


# PDF


def test_pdf_is_accepted_as_is():
    data = b"%PDF-1.7\n1 0 obj\n<< /Type /Catalog >>\nendobj\ntrailer\n%%EOF\n"
    cleaned = clean_receipt_file(data)
    assert cleaned.content_type_code == receipt_files.CONTENT_TYPE_PDF
    assert cleaned.media_type == "application/pdf"
    assert cleaned.data == data
    assert cleaned.width is None


def test_pdf_without_end_marker_is_refused():
    assert_refused(b"%PDF-1.7\n1 0 obj\nendobj\n", "structure")
    # The end marker must be near the end
    data = b"%PDF-1.7\n%%EOF\n" + bytes(2000)
    assert_refused(data, "structure")


def test_file_bytes_are_not_in_repr():
    cleaned = clean_receipt_file(make_png())
    assert "IDAT" not in repr(cleaned)
