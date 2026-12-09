
import codecs
import stat
import warnings
import zipfile
import zlib
from pathlib import Path

from PIL import Image
from pypdf import PdfReader

from app.core.config import settings


MAX_OFFICE_ARCHIVE_ENTRIES = 1000
MAX_OFFICE_ENTRY_SIZE = 25 * 1024 * 1024
MAX_OFFICE_TOTAL_SIZE = 100 * 1024 * 1024
MAX_OFFICE_COMPRESSION_RATIO = 100

TEXT_READ_CHUNK_SIZE = 1024 * 1024

MAX_IMAGE_PIXELS = 40_000_000
MAX_IMAGE_DIMENSION = 12_000

MAX_PDF_PAGES = 500

EXPECTED_MIME_TYPES = {
    ".pdf": {"application/pdf"},
    ".docx": {
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    },
    ".pptx": {
        "application/vnd.openxmlformats-officedocument.presentationml.presentation"
    },
    ".txt": {"text/plain"},
    ".csv": {
        "text/csv",
        "application/csv",
        "application/vnd.ms-excel",
        "text/plain",
    },
    ".md": {"text/markdown", "text/plain"},
    ".png": {"image/png"},
    ".jpg": {"image/jpeg"},
    ".jpeg": {"image/jpeg"},
}

GENERIC_MIME_TYPES = {"application/octet-stream"}

PDF_SIGNATURE = b"%PDF-"
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
JPEG_SIGNATURE = b"\xff\xd8\xff"


def _validate_mime_type(
    extension: str,
    declared_content_type: str | None,
) -> None:
    content_type = (
        (declared_content_type or "application/octet-stream")
        .split(";", 1)[0]
        .strip()
        .lower()
    )

    if content_type in GENERIC_MIME_TYPES:
        return

    if content_type not in EXPECTED_MIME_TYPES.get(extension, set()):
        raise ValueError("File content type does not match its extension.")


def _validate_text_file(path: Path) -> None:
    """Validate UTF-8 incrementally without splitting multibyte characters."""

    decoder = codecs.getincrementaldecoder("utf-8")(errors="strict")

    try:
        with path.open("rb") as source:
            while True:
                chunk = source.read(TEXT_READ_CHUNK_SIZE)

                if not chunk:
                    break

                text = decoder.decode(chunk, final=False)

                if "\x00" in text:
                    raise ValueError("Binary content is not allowed.")

                for character in text:
                    codepoint = ord(character)

                    if (
                        codepoint < 32
                        and character not in "\t\n\r\f"
                    ):
                        raise ValueError("Binary content is not allowed.")

            remaining = decoder.decode(b"", final=True)

            if "\x00" in remaining:
                raise ValueError("Binary content is not allowed.")

            for character in remaining:
                codepoint = ord(character)

                if (
                    codepoint < 32
                    and character not in "\t\n\r\f"
                ):
                    raise ValueError("Binary content is not allowed.")

    except UnicodeDecodeError:
        raise ValueError("Document must contain valid UTF-8 text.") from None


def _validate_pdf_file(path: Path) -> None:
    """
    Validate PDF structure using pypdf.

    This checks structural readability, encryption and page limits.
    It does not extract text or perform OCR.
    """

    try:
        with path.open("rb") as source:
            reader = PdfReader(source, strict=True)

            if reader.is_encrypted:
                raise ValueError(
                    "Encrypted PDF documents are not allowed."
                )

            page_count = len(reader.pages)

    except ValueError as exc:
        if str(exc) == "Encrypted PDF documents are not allowed.":
            raise

        raise ValueError(
            "Invalid or corrupted PDF document."
        ) from None

    except Exception:
        # Never expose parser internals or document contents.
        raise ValueError(
            "Invalid or corrupted PDF document."
        ) from None

    if page_count <= 0:
        raise ValueError("PDF document contains no pages.")

    if page_count > MAX_PDF_PAGES:
        raise ValueError(
            "PDF document exceeds the maximum page limit."
        )



def _validate_office_archive(
    path: Path,
    extension: str,
) -> None:
    """Validate Office ZIP metadata and contents without extracting files."""

    required_entries = {
        ".docx": {
            "[Content_Types].xml",
            "word/document.xml",
        },
        ".pptx": {
            "[Content_Types].xml",
            "ppt/presentation.xml",
        },
    }

    try:
        with zipfile.ZipFile(path, "r") as archive:
            entries = archive.infolist()

            if not entries or len(entries) > MAX_OFFICE_ARCHIVE_ENTRIES:
                raise ValueError("Invalid Office document structure.")

            names = set()
            total_uncompressed_size = 0

            for entry in entries:
                name = entry.filename

                # Reject absolute paths, backslashes, NUL bytes and
                # Windows drive/alternate-stream syntax.
                if (
                    not name
                    or name.startswith(("/", "\\"))
                    or "\\" in name
                    or "\x00" in name
                    or ":" in name
                ):
                    raise ValueError("Invalid Office document structure.")

                normalized_name = name.rstrip("/")
                parts = normalized_name.split("/")

                if any(part in {"", ".", ".."} for part in parts):
                    raise ValueError("Invalid Office document structure.")

                if normalized_name in names:
                    raise ValueError("Duplicate Office archive entry.")

                if entry.compress_type not in {
                    zipfile.ZIP_STORED,
                    zipfile.ZIP_DEFLATED,
                }:
                    raise ValueError(
                        "Unsupported Office archive compression."
                    )

                names.add(normalized_name)

                unix_mode = entry.external_attr >> 16

                if stat.S_ISLNK(unix_mode):
                    raise ValueError("Invalid Office document structure.")

                if entry.flag_bits & 0x1:
                    raise ValueError(
                        "Encrypted Office documents are not allowed."
                    )

                if (
                    entry.file_size < 0
                    or entry.compress_size < 0
                    or entry.file_size > MAX_OFFICE_ENTRY_SIZE
                ):
                    raise ValueError(
                        "Office document contains an oversized or invalid entry."
                    )

                total_uncompressed_size += entry.file_size

                if total_uncompressed_size > MAX_OFFICE_TOTAL_SIZE:
                    raise ValueError(
                        "Office document exceeds the expanded size limit."
                    )

                if entry.file_size > 0:
                    if entry.compress_size == 0:
                        raise ValueError(
                            "Invalid Office document compression metadata."
                        )

                    ratio = entry.file_size / entry.compress_size

                    if ratio > MAX_OFFICE_COMPRESSION_RATIO:
                        raise ValueError(
                            "Office document compression ratio is too high."
                        )

            if not required_entries[extension].issubset(names):
                raise ValueError("Invalid Office document structure.")

            if any(
                name.lower().endswith("vbaproject.bin")
                for name in names
            ):
                raise ValueError(
                    "Macro-enabled documents are not allowed."
                )

            # Read every file to EOF. This verifies CRCs and enforces limits
            # against actual decompressed bytes, not only ZIP metadata.
            actual_total_size = 0

            for entry in entries:
                if entry.is_dir():
                    continue

                actual_entry_size = 0

                with archive.open(entry, "r") as extracted:
                    while True:
                        chunk = extracted.read(TEXT_READ_CHUNK_SIZE)

                        if not chunk:
                            break

                        actual_entry_size += len(chunk)
                        actual_total_size += len(chunk)

                        if actual_entry_size > MAX_OFFICE_ENTRY_SIZE:
                            raise ValueError(
                                "Office document contains an oversized entry."
                            )

                        if actual_total_size > MAX_OFFICE_TOTAL_SIZE:
                            raise ValueError(
                                "Office document exceeds the expanded size limit."
                            )

                if actual_entry_size != entry.file_size:
                    raise ValueError(
                        "Office document entry size does not match its metadata."
                    )

    except (
        zipfile.BadZipFile,
        RuntimeError,
        EOFError,
        OSError,
        zlib.error,
    ):
        raise ValueError(
            "Invalid or corrupted Office document archive."
        ) from None


def _validate_image_file(path: Path, extension: str) -> None:
    """Verify image structure, format, complete decoding and resource limits."""

    expected_format = {
        ".png": "PNG",
        ".jpg": "JPEG",
        ".jpeg": "JPEG",
    }[extension]

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)

            # First pass: verify the image structure.
            with Image.open(path) as image:
                if image.format != expected_format:
                    raise ValueError(
                        "Image content does not match its extension."
                    )

                width, height = image.size

                if (
                    width <= 0
                    or height <= 0
                    or width > MAX_IMAGE_DIMENSION
                    or height > MAX_IMAGE_DIMENSION
                    or width * height > MAX_IMAGE_PIXELS
                ):
                    raise ValueError(
                        "Image dimensions exceed the safety limits."
                    )

                image.verify()

            # Second pass: fully decode the image data.
            with Image.open(path) as image:
                image.load()

    except ValueError as exc:
        if str(exc) in {
            "Image content does not match its extension.",
            "Image dimensions exceed the safety limits.",
        }:
            raise

        raise ValueError(
            "Invalid or unsafe image document."
        ) from None

    except (
        OSError,
        SyntaxError,
        EOFError,
        Image.DecompressionBombError,
        Image.DecompressionBombWarning,
    ):
        raise ValueError(
            "Invalid or unsafe image document."
        ) from None


def validate_document_file(
    path: Path,
    filename: str,
    declared_content_type: str | None,
) -> str:
    """
    Perform initial server-side file-format validation.

    This is not a malware scan or complete parser validation.
    """

    try:
        if path.is_symlink():
            raise ValueError("Symbolic links are not allowed.")

        if not path.is_file():
            raise ValueError("Document file is unavailable.")

        file_size = path.stat().st_size

    except OSError:
        raise ValueError("Document file is unavailable.") from None

    if file_size <= 0:
        raise ValueError("Document file is empty.")

    max_file_size = settings.max_file_size_mb * 1024 * 1024

    if file_size > max_file_size:
        raise ValueError(
            "Document exceeds the maximum allowed size."
        )

    extension = Path(filename).suffix.lower()

    if extension not in EXPECTED_MIME_TYPES:
        raise ValueError("Unsupported document file type.")

    _validate_mime_type(extension, declared_content_type)

    with path.open("rb") as source:
        header = source.read(16)

    if extension == ".pdf":
        if not header.startswith(PDF_SIGNATURE):
            raise ValueError(
                "File content does not match PDF format."
            )

        _validate_pdf_file(path)

    elif extension in {".png", ".jpg", ".jpeg"}:
        _validate_image_file(path, extension)

    elif extension in {".docx", ".pptx"}:
        if not zipfile.is_zipfile(path):
            raise ValueError(
                "Invalid Office document structure."
            )

        _validate_office_archive(path, extension)

    elif extension in {".txt", ".csv", ".md"}:
        _validate_text_file(path)

    return {
        ".pdf": "application/pdf",
        ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        ".txt": "text/plain",
        ".csv": "text/csv",
        ".md": "text/markdown",
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
    }[extension]
