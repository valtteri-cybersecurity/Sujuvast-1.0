# RECEIPT-02: checks and metadata removal of an uploaded receipt file (R2).
#
# Pure functions without a database, a key or a network: the upload route
# reads the body (with its own size limit), then clean_receipt_file()
# decides the type from the content, checks the structure and the image
# dimensions, and removes metadata. Nothing is decoded or re-encoded, and no
# image library is used: the work is done on the byte structure only.
#
#   JPEG  markers are walked; APPn segments (EXIF, XMP, IPTC, ICC, JFIF and
#         its thumbnails) and comments are removed, except the Adobe APP14
#         segment, which tells how the colors are encoded and holds no user
#         data. Only baseline and progressive frames are accepted. Bytes
#         after the end marker are dropped.
#   PNG   every chunk's CRC is checked; eXIf, tEXt, iTXt, zTXt, tIME, iCCP
#         and every other ancillary chunk outside a short display list are
#         removed; an unknown critical chunk is refused. Bytes after IEND
#         are dropped.
#   PDF   only the header and the end marker are checked. PDF metadata stays
#         in the file: a residual risk accepted in RECEIPT-SEC-01. A PDF is
#         always downloaded as an attachment, never shown inline.
#
# Any other type (SVG, HTML, GIF, HEIC, TIFF, ...) is refused. The error
# messages are fixed and never contain file content.

import zlib
from dataclasses import dataclass
from dataclasses import field as dataclass_field

from carelog.services.exceptions import InputValidationError


CONTENT_TYPE_JPEG = 1
CONTENT_TYPE_PNG = 2
CONTENT_TYPE_PDF = 3

MEDIA_TYPES = {
    CONTENT_TYPE_JPEG: "image/jpeg",
    CONTENT_TYPE_PNG: "image/png",
    CONTENT_TYPE_PDF: "application/pdf",
}

MAX_FILE_BYTES = 10485760
# An image with more pixels is refused without decoding (image bomb).
MAX_PIXELS = 40000000

JPEG_START = b"\xff\xd8\xff"
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
PDF_START = b"%PDF-"
PDF_END_MARKER = b"%%EOF"
# The end marker must be in the last bytes of a PDF
PDF_END_WINDOW = 1024

# JPEG markers
JPEG_SOI = 0xD8
JPEG_EOI = 0xD9
JPEG_SOS = 0xDA
JPEG_DQT = 0xDB
JPEG_DRI = 0xDD
JPEG_DHT = 0xC4
JPEG_APP14 = 0xEE
JPEG_COM = 0xFE
JPEG_FRAMES = (0xC0, 0xC1, 0xC2)
JPEG_APP_FIRST = 0xE0
JPEG_APP_LAST = 0xEF
JPEG_RST_FIRST = 0xD0
JPEG_RST_LAST = 0xD7
ADOBE_IDENTIFIER = b"Adobe"
ADOBE_PAYLOAD_LENGTH = 12

# PNG chunks
PNG_HEADER = b"IHDR"
PNG_PALETTE = b"PLTE"
PNG_DATA = b"IDAT"
PNG_END = b"IEND"
PNG_CRITICAL_CHUNKS = (PNG_HEADER, PNG_PALETTE, PNG_DATA, PNG_END)
# Ancillary chunks that only change how the image is shown
PNG_KEPT_ANCILLARY_CHUNKS = (b"tRNS", b"gAMA", b"cHRM", b"sRGB", b"sBIT", b"bKGD", b"pHYs")
PNG_HEADER_LENGTH = 13
PNG_MAX_CHUNK_LENGTH = 2147483647

FILE_SIZE_ERROR = "Kuitin tiedosto on liian suuri tai tyhjä."
FILE_TYPE_ERROR = "Kuitin tiedoston pitää olla JPEG-, PNG- tai PDF-tiedosto."
FILE_STRUCTURE_ERROR = "Kuitin tiedosto on vioittunut."
FILE_DIMENSIONS_ERROR = "Kuitin kuva on liian suuri."


class ReceiptFileError(InputValidationError):
    # A refused receipt file. reason is one of "size", "type", "structure",
    # "dimensions"; the message is fixed and holds no file content.
    def __init__(self, reason, message):
        super().__init__(message)
        self.reason = reason


@dataclass(frozen=True)
class CleanReceiptFile:
    content_type_code: int
    # File bytes are kept out of logs.
    data: bytes = dataclass_field(repr=False)
    width: int | None = None
    height: int | None = None

    @property
    def media_type(self):
        return MEDIA_TYPES[self.content_type_code]


def clean_receipt_file(data: bytes) -> CleanReceiptFile:
    """Return the checked file without metadata, or raise ReceiptFileError."""
    if type(data) is not bytes:
        raise TypeError("data must be bytes")
    if len(data) < 1 or len(data) > MAX_FILE_BYTES:
        raise ReceiptFileError("size", FILE_SIZE_ERROR)

    if data.startswith(JPEG_START):
        return clean_jpeg(data)
    if data.startswith(PNG_SIGNATURE):
        return clean_png(data)
    if data.startswith(PDF_START):
        return check_pdf(data)
    raise ReceiptFileError("type", FILE_TYPE_ERROR)


def check_dimensions(width, height):
    if width < 1 or height < 1:
        raise ReceiptFileError("structure", FILE_STRUCTURE_ERROR)
    if width * height > MAX_PIXELS:
        raise ReceiptFileError("dimensions", FILE_DIMENSIONS_ERROR)


def structure_error():
    return ReceiptFileError("structure", FILE_STRUCTURE_ERROR)


# JPEG


def clean_jpeg(data: bytes) -> CleanReceiptFile:
    size = len(data)
    parts = [bytes([0xFF, JPEG_SOI])]
    position = 2
    width = None
    height = None
    scan_seen = False

    while True:
        if position >= size or data[position] != 0xFF:
            raise structure_error()

        # Fill bytes: any number of 0xFF before a marker
        while position < size and data[position] == 0xFF:
            position = position + 1
        if position >= size:
            raise structure_error()

        marker = data[position]
        position = position + 1

        if marker == JPEG_EOI:
            parts.append(bytes([0xFF, JPEG_EOI]))
            break

        if is_jpeg_restart(marker):
            # A restart marker belongs inside scan data only
            raise structure_error()

        if position + 2 > size:
            raise structure_error()
        length = int.from_bytes(data[position:position + 2], "big")
        if length < 2:
            raise structure_error()
        end = position + length
        if end > size:
            raise structure_error()
        payload = data[position + 2:end]

        if marker in JPEG_FRAMES:
            if width is not None:
                raise structure_error()
            if len(payload) < 6:
                raise structure_error()
            height = int.from_bytes(payload[1:3], "big")
            width = int.from_bytes(payload[3:5], "big")
            check_dimensions(width, height)
            parts.append(data[position - 2:end])
        elif marker == JPEG_DQT or marker == JPEG_DHT or marker == JPEG_DRI:
            parts.append(data[position - 2:end])
        elif marker == JPEG_SOS:
            if width is None:
                raise structure_error()
            parts.append(data[position - 2:end])
            scan_end = find_jpeg_scan_end(data, end)
            parts.append(data[end:scan_end])
            scan_seen = True
            end = scan_end
        elif is_jpeg_app(marker) or marker == JPEG_COM:
            if marker == JPEG_APP14 and is_adobe_segment(payload):
                parts.append(data[position - 2:end])
        else:
            # Arithmetic, lossless and hierarchical frames, a second SOI
            # and every reserved marker are refused.
            raise structure_error()

        position = end

    if not scan_seen:
        raise structure_error()

    return CleanReceiptFile(CONTENT_TYPE_JPEG, b"".join(parts), width, height)


def find_jpeg_scan_end(data, start):
    # Returns the position of the first marker after the entropy-coded data
    # of a scan. Inside the data, 0xFF is followed by 0x00 (a stuffed byte)
    # or by a restart marker.
    size = len(data)
    position = start
    while True:
        position = data.find(b"\xff", position)
        if position < 0 or position + 1 >= size:
            raise structure_error()
        following = data[position + 1]
        if following == 0x00 or is_jpeg_restart(following):
            position = position + 2
            continue
        return position


def is_jpeg_restart(marker):
    return marker >= JPEG_RST_FIRST and marker <= JPEG_RST_LAST


def is_jpeg_app(marker):
    return marker >= JPEG_APP_FIRST and marker <= JPEG_APP_LAST


def is_adobe_segment(payload):
    return len(payload) == ADOBE_PAYLOAD_LENGTH and payload.startswith(ADOBE_IDENTIFIER)


# PNG


def clean_png(data: bytes) -> CleanReceiptFile:
    size = len(data)
    parts = [PNG_SIGNATURE]
    position = len(PNG_SIGNATURE)
    width = None
    height = None
    data_seen = False
    end_seen = False

    while position < size:
        if position + 12 > size:
            raise structure_error()
        length = int.from_bytes(data[position:position + 4], "big")
        if length > PNG_MAX_CHUNK_LENGTH:
            raise structure_error()
        chunk_type = data[position + 4:position + 8]
        if not is_png_chunk_type(chunk_type):
            raise structure_error()
        body_end = position + 8 + length
        end = body_end + 4
        if end > size:
            raise structure_error()
        body = data[position + 8:body_end]
        checksum = int.from_bytes(data[body_end:end], "big")
        if zlib.crc32(chunk_type + body) != checksum:
            raise structure_error()

        if width is None:
            # IHDR must come first, once
            if chunk_type != PNG_HEADER or length != PNG_HEADER_LENGTH:
                raise structure_error()
            width = int.from_bytes(body[0:4], "big")
            height = int.from_bytes(body[4:8], "big")
            check_dimensions(width, height)
        elif chunk_type == PNG_HEADER:
            raise structure_error()

        if chunk_type in PNG_CRITICAL_CHUNKS:
            parts.append(data[position:end])
        elif is_png_critical(chunk_type):
            raise structure_error()
        elif chunk_type in PNG_KEPT_ANCILLARY_CHUNKS:
            parts.append(data[position:end])

        if chunk_type == PNG_DATA:
            data_seen = True

        if chunk_type == PNG_END:
            if length != 0:
                raise structure_error()
            end_seen = True
            break

        position = end

    if not end_seen or not data_seen:
        raise structure_error()

    return CleanReceiptFile(CONTENT_TYPE_PNG, b"".join(parts), width, height)


def is_png_chunk_type(chunk_type):
    for value in chunk_type:
        is_upper = value >= 0x41 and value <= 0x5A
        is_lower = value >= 0x61 and value <= 0x7A
        if not is_upper and not is_lower:
            return False
    return True


def is_png_critical(chunk_type):
    # Bit 5 of the first byte is 0 (an uppercase letter) in a critical chunk
    return chunk_type[0] & 0x20 == 0


# PDF


def check_pdf(data: bytes) -> CleanReceiptFile:
    window_start = len(data) - PDF_END_WINDOW
    if window_start < 0:
        window_start = 0
    if data.find(PDF_END_MARKER, window_start) < 0:
        raise structure_error()
    return CleanReceiptFile(CONTENT_TYPE_PDF, data)
