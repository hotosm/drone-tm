import struct
from io import BytesIO

import exifread
import pytest
from app.images.image_logic import blank_dji_makernote

PLACEHOLDER = b"DJI MakerNotes\x00"


def _dji_jpeg() -> bytes:
    """Minimal JPEG with the empty DJI MakerNote, followed by bytes that make
    exifread fail the same way as on real DJI M3E images (ianare/exif-py#254)."""
    exif_offset = 8 + 2 + 2 * 12 + 4
    note_offset = exif_offset + 2 + 12 + 4

    ifd0 = struct.pack("<H", 2)
    ifd0 += struct.pack("<HHI4s", 0x010F, 2, 4, b"DJI\x00")  # Make
    ifd0 += struct.pack("<HHII", 0x8769, 4, 1, exif_offset)  # EXIF IFD
    ifd0 += struct.pack("<I", 0)
    exif_ifd = struct.pack("<HHHII", 1, 0x927C, 7, len(PLACEHOLDER), note_offset)
    exif_ifd += struct.pack("<I", 0)
    # A DOUBLE entry pointing past the end of the file
    breaking_tail = b"\x09" + struct.pack("<HII", 12, 1, 0x7FFFFFF0)

    tiff = b"II" + struct.pack("<HI", 42, 8) + ifd0 + exif_ifd
    app1 = b"Exif\x00\x00" + tiff + PLACEHOLDER + breaking_tail
    return b"\xff\xd8\xff\xe1" + struct.pack(">H", len(app1) + 2) + app1 + b"\xff\xd9"


def _read_exif(image: bytes) -> dict:
    return exifread.process_file(BytesIO(image), details=True)


def test_blanking_dji_makernote_lets_exifread_read_the_image():
    image = _dji_jpeg()
    with pytest.raises(IndexError):
        _read_exif(image)

    tags = _read_exif(blank_dji_makernote(image))

    assert str(tags["Image Make"]) == "DJI"


def test_placeholder_past_the_exif_header_is_left_alone():
    image = bytes(128 * 1024) + PLACEHOLDER
    assert blank_dji_makernote(image) == image
