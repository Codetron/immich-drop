"""
Shared utility functions for immich-drop
"""

import hashlib
import os
import re
import unicodedata
from typing import BinaryIO

_BLOCK = 1024 * 1024  # 1 MiB
# The one rule for an address: no brackets or quotes, which would turn it into a display name in a header
EMAIL_RE = re.compile(r"^[^@\s,;<>\"]+@[^@\s,;<>\"]+\.[^@\s,;<>\"]+$")

# ISO/QuickTime box types at offset 4: MP4/MOV/M4V/3GP, HEIC/HEIF/AVIF, CR3, and QuickTime without ftyp
_BOX_TYPES = (b'ftyp', b'moov', b'mdat', b'wide', b'free', b'skip')

# (offset, magic) of photo and video containers that detect_file_type does not know
_MEDIA_SIGNATURES = (
    (0, b'\x1a\x45\xdf\xa3'),  # Matroska/WebM
    (0, b'\xff\x0a'),  # JPEG XL codestream
    (0, b'\x00\x00\x00\x0cJXL \r\n\x87\n'),  # JPEG XL container
    (0, b'\x00\x00\x00\x0cjP  \r\n\x87\n'),  # JPEG 2000
    (0, b'\x00\x00\x01\xba'),  # MPEG-PS
    (0, bytes.fromhex('3026b2758e66cf11a6d900aa0062ce6c')),  # WMV/ASF
    (0, b'FLV\x01'),
    (0, b'FUJIFILMCCD-RAW '),  # RAF
    (0, b'IIU\x00'),  # RW2
    (0, b'IIRO'), (0, b'IIRS'), (0, b'MMOR'),  # ORF
)


def _has_control_byte(box_size: bytes) -> bool:
    """True when a box size holds a control byte other than tab/LF/CR, which text never has."""
    return any(c < 32 and c not in (9, 10, 13) for c in box_size)


def file_size(file: BinaryIO) -> int:
    """Return the size of a seekable binary file."""
    return file.seek(0, os.SEEK_END)


def sha1_hex(file: BinaryIO) -> str:
    """Return the SHA-1 hex digest of a file, read in 1 MiB blocks."""
    file.seek(0)
    h = hashlib.sha1()
    while block := file.read(_BLOCK):
        h.update(block)
    return h.hexdigest()


def detect_file_type(data: bytes) -> tuple[str, str]:
    """
    Detect file type from magic bytes.
    Returns (extension, mime_type) or (None, None) if unknown.
    """
    if len(data) < 12:
        return None, None

    # JPEG: FF D8 FF
    if data[:3] == b'\xff\xd8\xff':
        return '.jpg', 'image/jpeg'

    # PNG: 89 50 4E 47 0D 0A 1A 0A
    if data[:8] == b'\x89PNG\r\n\x1a\n':
        return '.png', 'image/png'

    # GIF: GIF87a or GIF89a
    if data[:6] in (b'GIF87a', b'GIF89a'):
        return '.gif', 'image/gif'

    # WebP: RIFF....WEBP
    if data[:4] == b'RIFF' and data[8:12] == b'WEBP':
        return '.webp', 'image/webp'

    # HEIC/HEIF/AVIF: ftyp box with brand
    if data[4:8] == b'ftyp' and _has_control_byte(data[:4]):
        brand = data[8:12]
        if brand in (b'heic', b'heix', b'hevc', b'hevx', b'mif1'):
            return '.heic', 'image/heic'
        if brand == b'avif':
            return '.avif', 'image/avif'
        # MP4/MOV video formats
        if brand in (b'isom', b'iso2', b'mp41', b'mp42', b'M4V ', b'M4A '):
            return '.mp4', 'video/mp4'
        if brand == b'qt  ':
            return '.mov', 'video/quicktime'

    # BMP: BM, with the reserved header bytes zero (a bare "BM" also starts plain text)
    if data[:2] == b'BM' and not any(data[6:10]):
        return '.bmp', 'image/bmp'

    # TIFF: II or MM
    if data[:4] in (b'II*\x00', b'MM\x00*'):
        return '.tiff', 'image/tiff'

    return None, None


def is_media(head: bytes) -> bool:
    """True when the first bytes of a file look like a photo or video, whatever its name."""
    if detect_file_type(head)[0]:
        return True
    if _has_control_byte(head[:4]) and head[4:8] in _BOX_TYPES:
        return True
    if any(head[o:o + len(m)] == m for o, m in _MEDIA_SIGNATURES):
        return True
    if head[:4] == b'RIFF':  # AVI, but not WAV
        return head[8:12] == b'AVI '
    # MPEG-TS (188-byte packets) and M2TS (4-byte timestamp + packet): two sync bytes 0x47 apart
    return any(head[o:o + step + 1:step] == b'GG' for o, step in ((0, 188), (4, 192)))


def parse_emails(value) -> str:
    """Normalise a list or comma/space separated string to a sorted, lowercase comma list."""
    items = re.split(r"[\s,;]+", value) if isinstance(value, str) else [] if value is None else value
    if not isinstance(items, list) or not all(isinstance(e, str) for e in items):
        raise ValueError("invalid_emails")
    emails = {e.strip().lower() for e in items if e.strip()}
    if not emails:
        raise ValueError("emails_required")
    if not all(EMAIL_RE.match(e) for e in emails):
        raise ValueError("invalid_emails")
    return ",".join(sorted(emails))


def clean_text(value: str) -> str:
    """One line: whitespace collapsed, control characters dropped."""
    return "".join(c for c in " ".join(value.split()) if unicodedata.category(c) != "Cc")
