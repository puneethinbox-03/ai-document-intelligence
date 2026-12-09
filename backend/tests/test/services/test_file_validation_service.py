
from pathlib import Path
import warnings
import zipfile

import pytest
from PIL import Image
from pypdf import PdfWriter

import app.services.file_validation_service as file_validation_service

from app.core.config import settings
from app.services.file_validation_service import (
    MAX_OFFICE_ENTRY_SIZE,
    PNG_SIGNATURE,
    JPEG_SIGNATURE,
    validate_document_file,
)


OFFICE_MIME = (
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
)


def write_file(
    tmp_path: Path,
    name: str,
    content: bytes,
) -> Path:
    path = tmp_path / name
    path.write_bytes(content)
    return path


def make_pdf(
    path: Path,
    page_count: int = 1,
    password: str | None = None,
) -> Path:
    writer = PdfWriter()

    for _ in range(page_count):
        writer.add_blank_page(width=72, height=72)

    if password:
        writer.encrypt(password)

    writer.write(str(path))
    return path


def make_office_archive(
    path: Path,
    extension: str = ".docx",
    *,
    entries: dict[str, bytes] | None = None,
    compression=zipfile.ZIP_DEFLATED,
):
    if entries is None:
        entries = {
            "[Content_Types].xml": b"<Types/>",
            (
                "word/document.xml"
                if extension == ".docx"
                else "ppt/presentation.xml"
            ): b"<document/>",
        }

    with zipfile.ZipFile(path, "w", compression=compression) as archive:
        for name, content in entries.items():
            archive.writestr(name, content)


@pytest.mark.parametrize(
    ("filename", "content", "mime", "expected"),
    [
        ("notes.txt", b"Hello world", "text/plain", "text/plain"),
        ("notes.md", b"# Heading", "text/markdown", "text/markdown"),
        ("data.csv", b"name,age\nAlice,23", "text/csv", "text/csv"),
        (
            "image.png",
            PNG_SIGNATURE + b"image-data",
            "image/png",
            "image/png",
        ),
        (
            "image.jpg",
            JPEG_SIGNATURE + b"image-data",
            "image/jpeg",
            "image/jpeg",
        ),
        (
            "image.jpeg",
            JPEG_SIGNATURE + b"image-data",
            "image/jpeg",
            "image/jpeg",
        ),
    ],
)
def test_valid_basic_file_formats(
    tmp_path,
    filename,
    content,
    mime,
    expected,
):
    path = tmp_path / filename

    if filename.lower().endswith((".png", ".jpg", ".jpeg")):
        image_format = (
            "PNG" if filename.lower().endswith(".png") else "JPEG"
        )
        Image.new("RGB", (2, 2)).save(path, format=image_format)
    else:
        path.write_bytes(content)

    assert validate_document_file(path, filename, mime) == expected


@pytest.mark.parametrize(
    ("extension", "mime"),
    [
        (
            ".docx",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        ),
        (
            ".pptx",
            "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        ),
    ],
)
def test_valid_office_archive(tmp_path, extension, mime):
    filename = f"document{extension}"
    path = tmp_path / filename
    make_office_archive(path, extension)

    assert validate_document_file(path, filename, mime) == mime


def test_valid_pdf_structure(tmp_path):
    path = make_pdf(tmp_path / "report.pdf")

    assert validate_document_file(
        path,
        "report.pdf",
        "application/pdf",
    ) == "application/pdf"


def test_accepts_generic_mime_for_valid_pdf(tmp_path):
    path = make_pdf(tmp_path / "report.pdf")

    assert validate_document_file(
        path,
        "report.pdf",
        "application/octet-stream",
    ) == "application/pdf"


def test_rejects_encrypted_pdf(tmp_path):
    path = make_pdf(
        tmp_path / "encrypted.pdf",
        password="test-password",
    )

    with pytest.raises(
        ValueError,
        match="Encrypted PDF",
    ):
        validate_document_file(
            path,
            "encrypted.pdf",
            "application/pdf",
        )


def test_rejects_pdf_exceeding_page_limit(tmp_path, monkeypatch):
    monkeypatch.setattr(
        file_validation_service,
        "MAX_PDF_PAGES",
        1,
    )

    path = make_pdf(
        tmp_path / "too-many-pages.pdf",
        page_count=2,
    )

    with pytest.raises(
        ValueError,
        match="maximum page limit",
    ):
        validate_document_file(
            path,
            "too-many-pages.pdf",
            "application/pdf",
        )


def test_rejects_pdf_with_zero_pages(tmp_path):
    writer = PdfWriter()
    path = tmp_path / "zero-pages.pdf"
    writer.write(str(path))

    with pytest.raises(
        ValueError,
        match="no pages",
    ):
        validate_document_file(
            path,
            "zero-pages.pdf",
            "application/pdf",
        )


def test_rejects_mime_mismatch(tmp_path):
    path = write_file(
        tmp_path,
        "report.pdf",
        b"%PDF-1.7\n%%EOF",
    )

    with pytest.raises(
        ValueError,
        match="does not match its extension",
    ):
        validate_document_file(
            path,
            "report.pdf",
            "image/png",
        )


@pytest.mark.parametrize(
    ("filename", "content", "mime", "message"),
    [
        (
            "fake.pdf",
            b"MZ executable content",
            "application/pdf",
            "does not match PDF format",
        ),
        (
            "incomplete.pdf",
            b"%PDF-1.7\nmissing end marker",
            "application/pdf",
            "Invalid or corrupted PDF",
        ),
        (
            "fake-structure.pdf",
            b"%PDF-1.7\nsample text\n%%EOF",
            "application/pdf",
            "Invalid or corrupted PDF",
        ),
        (
            "fake.png",
            b"not a PNG",
            "image/png",
            "Invalid or unsafe image",
        ),
        (
            "fake.jpg",
            b"not a JPEG",
            "image/jpeg",
            "Invalid or unsafe image",
        ),
        (
            "invalid.txt",
            b"\xff\xfe\xfa",
            "text/plain",
            "valid UTF-8",
        ),
        (
            "binary.txt",
            b"hello\x00world",
            "text/plain",
            "Binary content",
        ),
    ],
)
def test_rejects_invalid_file_contents(
    tmp_path,
    filename,
    content,
    mime,
    message,
):
    path = write_file(tmp_path, filename, content)

    with pytest.raises(ValueError, match=message):
        validate_document_file(path, filename, mime)


def test_valid_multibyte_utf8_across_read_boundary(tmp_path):
    content = b"a" * (1024 * 1024 - 1) + "€".encode("utf-8")
    path = write_file(tmp_path, "boundary.txt", content)

    assert validate_document_file(
        path,
        "boundary.txt",
        "text/plain",
    ) == "text/plain"


def test_rejects_missing_file(tmp_path):
    with pytest.raises(ValueError, match="unavailable"):
        validate_document_file(
            tmp_path / "missing.txt",
            "missing.txt",
            "text/plain",
        )


def test_rejects_unsupported_extension(tmp_path):
    path = write_file(tmp_path, "malware.exe", b"MZ")

    with pytest.raises(ValueError, match="Unsupported"):
        validate_document_file(
            path,
            "malware.exe",
            "application/octet-stream",
        )


def test_rejects_invalid_office_archive(tmp_path):
    path = tmp_path / "invalid.docx"
    path.write_bytes(b"not a zip archive")

    with pytest.raises(ValueError, match="Invalid Office"):
        validate_document_file(
            path,
            "invalid.docx",
            OFFICE_MIME,
        )


def test_rejects_office_archive_missing_required_entry(tmp_path):
    path = tmp_path / "missing-entry.docx"

    make_office_archive(
        path,
        ".docx",
        entries={
            "[Content_Types].xml": b"<Types/>",
            "word/styles.xml": b"<styles/>",
        },
    )

    with pytest.raises(ValueError, match="Invalid Office"):
        validate_document_file(
            path,
            "missing-entry.docx",
            OFFICE_MIME,
        )


def test_rejects_office_archive_with_oversized_entry(tmp_path):
    path = tmp_path / "oversized.docx"

    make_office_archive(
        path,
        ".docx",
        entries={
            "[Content_Types].xml": b"<Types/>",
            "word/document.xml": b"x" * (MAX_OFFICE_ENTRY_SIZE + 1),
        },
        compression=zipfile.ZIP_STORED,
    )

    with pytest.raises(ValueError, match="oversized"):
        validate_document_file(
            path,
            "oversized.docx",
            OFFICE_MIME,
        )


def test_rejects_office_archive_with_traversal_path(tmp_path):
    path = tmp_path / "traversal.docx"

    make_office_archive(
        path,
        ".docx",
        entries={
            "[Content_Types].xml": b"<Types/>",
            "word/document.xml": b"<document/>",
            "../outside.txt": b"unexpected",
        },
    )

    with pytest.raises(ValueError, match="Invalid Office"):
        validate_document_file(
            path,
            "traversal.docx",
            OFFICE_MIME,
        )


def test_rejects_macro_enabled_office_document(tmp_path):
    path = tmp_path / "macro.docx"

    make_office_archive(
        path,
        ".docx",
        entries={
            "[Content_Types].xml": b"<Types/>",
            "word/document.xml": b"<document/>",
            "word/vbaProject.bin": b"macro",
        },
    )

    with pytest.raises(ValueError, match="Macro-enabled"):
        validate_document_file(
            path,
            "macro.docx",
            OFFICE_MIME,
        )


def test_rejects_office_archive_with_encrypted_entry(monkeypatch):
    class FakeArchive:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc_value, traceback):
            return False

        def infolist(self):
            content_types = zipfile.ZipInfo("[Content_Types].xml")
            document = zipfile.ZipInfo("word/document.xml")

            document.flag_bits |= 0x1

            return [content_types, document]

    monkeypatch.setattr(
        file_validation_service.zipfile,
        "ZipFile",
        lambda *args, **kwargs: FakeArchive(),
    )

    with pytest.raises(ValueError, match="Encrypted Office"):
        file_validation_service._validate_office_archive(
            Path("simulated-encrypted.docx"),
            ".docx",
        )


def test_rejects_image_with_valid_signature_but_invalid_structure(tmp_path):
    path = write_file(
        tmp_path,
        "broken.png",
        PNG_SIGNATURE + b"not-a-real-image",
    )

    with pytest.raises(ValueError, match="Invalid or unsafe image"):
        validate_document_file(path, "broken.png", "image/png")


def test_rejects_image_with_wrong_internal_format(tmp_path):
    path = tmp_path / "wrong-format.png"
    Image.new("RGB", (2, 2)).save(path, format="JPEG")

    with pytest.raises(ValueError, match="does not match its extension"):
        validate_document_file(
            path,
            "wrong-format.png",
            "image/png",
        )


def test_rejects_image_exceeding_pixel_limit(tmp_path, monkeypatch):
    path = tmp_path / "large.png"
    Image.new("RGB", (10, 10)).save(path, format="PNG")

    monkeypatch.setattr(
        file_validation_service,
        "MAX_IMAGE_PIXELS",
        50,
    )

    with pytest.raises(ValueError, match="dimensions exceed"):
        validate_document_file(path, "large.png", "image/png")


def test_rejects_empty_document_file(tmp_path):
    path = tmp_path / "empty.txt"
    path.write_bytes(b"")

    with pytest.raises(ValueError, match="empty"):
        validate_document_file(
            path,
            "empty.txt",
            "text/plain",
        )


def test_rejects_file_exceeding_configured_size_limit(
    tmp_path,
    monkeypatch,
):
    path = tmp_path / "oversized.txt"
    path.write_bytes(b"x" * 100)

    monkeypatch.setattr(
        settings,
        "max_file_size_mb",
        0.00005,
    )

    with pytest.raises(ValueError, match="maximum allowed size"):
        validate_document_file(
            path,
            "oversized.txt",
            "text/plain",
        )


@pytest.mark.skipif(
    not hasattr(Path, "symlink_to"),
    reason="Symbolic links are not supported on this platform.",
)
def test_rejects_symbolic_link_to_valid_document(tmp_path):
    target = tmp_path / "target.txt"
    target.write_text("Valid document", encoding="utf-8")

    link = tmp_path / "linked.txt"

    try:
        link.symlink_to(target)
    except (OSError, NotImplementedError):
        pytest.skip("Creating symbolic links is not permitted.")

    with pytest.raises(ValueError, match="Symbolic links"):
        validate_document_file(
            link,
            "linked.txt",
            "text/plain",
        )


def test_rejects_duplicate_office_archive_entries(tmp_path):
    path = tmp_path / "duplicate.docx"

    with warnings.catch_warnings():
        warnings.simplefilter("ignore", UserWarning)

        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("[Content_Types].xml", b"<Types/>")
            archive.writestr("word/document.xml", b"<document/>")
            archive.writestr("word/document.xml", b"<other/>")

    with pytest.raises(ValueError, match="Duplicate"):
        validate_document_file(
            path,
            "duplicate.docx",
            OFFICE_MIME,
        )


@pytest.mark.parametrize(
    "unsafe_name",
    [
        "C:/outside.txt",
        "word/document.xml:stream",
        "folder/C:/outside.txt",
    ],
)
def test_rejects_unsafe_office_archive_paths(tmp_path, unsafe_name):
    path = tmp_path / "unsafe-path.docx"

    make_office_archive(
        path,
        ".docx",
        entries={
            "[Content_Types].xml": b"<Types/>",
            "word/document.xml": b"<document/>",
            unsafe_name: b"unsafe",
        },
    )

    with pytest.raises(ValueError, match="Invalid Office"):
        validate_document_file(
            path,
            "unsafe-path.docx",
            OFFICE_MIME,
        )


def test_rejects_unsupported_office_compression(tmp_path):
    path = tmp_path / "unsupported-compression.docx"

    make_office_archive(
        path,
        ".docx",
        entries={
            "[Content_Types].xml": b"<Types/>",
            "word/document.xml": b"<document/>",
        },
        compression=zipfile.ZIP_BZIP2,
    )

    with pytest.raises(
        ValueError,
        match="Unsupported Office archive compression",
    ):
        validate_document_file(
            path,
            "unsupported-compression.docx",
            OFFICE_MIME,
        )


def test_rejects_image_when_full_decoding_fails(tmp_path, monkeypatch):
    path = tmp_path / "decoder-failure.png"
    Image.new("RGB", (2, 2)).save(path, format="PNG")

    def fail_during_decode(self):
        raise OSError("Simulated image decoder failure")

    monkeypatch.setattr(Image.Image, "load", fail_during_decode)

    with pytest.raises(ValueError, match="Invalid or unsafe image"):
        validate_document_file(
            path,
            "decoder-failure.png",
            "image/png",
        )


def test_rejects_corrupted_office_archive_entry(tmp_path):
    path = tmp_path / "corrupted.docx"

    make_office_archive(
        path,
        ".docx",
        entries={
            "[Content_Types].xml": b"<Types/>",
            "word/document.xml": b"<document/>",
        },
        compression=zipfile.ZIP_STORED,
    )

    archive_bytes = path.read_bytes()
    original_payload = b"<document/>"
    corrupted_payload = b"<documenX/>"

    assert original_payload in archive_bytes

    path.write_bytes(
        archive_bytes.replace(original_payload, corrupted_payload, 1)
    )

    with pytest.raises(ValueError, match="corrupted Office"):
        validate_document_file(
            path,
            "corrupted.docx",
            OFFICE_MIME,
        )


def test_rejects_office_entry_size_mismatch(tmp_path, monkeypatch):
    import io

    content_types = zipfile.ZipInfo("[Content_Types].xml")
    content_types.file_size = 8
    content_types.compress_size = 8
    content_types.compress_type = zipfile.ZIP_STORED

    document = zipfile.ZipInfo("word/document.xml")
    document.file_size = 8
    document.compress_size = 8
    document.compress_type = zipfile.ZIP_STORED

    class FakeArchive:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc_value, traceback):
            return False

        def infolist(self):
            return [content_types, document]

        def open(self, entry, mode):
            if entry.filename == "[Content_Types].xml":
                return io.BytesIO(b"<Types/>")

            return io.BytesIO(b"<document/>")

    monkeypatch.setattr(
        file_validation_service.zipfile,
        "ZipFile",
        lambda *args, **kwargs: FakeArchive(),
    )

    with pytest.raises(ValueError, match="size does not match"):
        file_validation_service._validate_office_archive(
            tmp_path / "simulated.docx",
            ".docx",
        )

@pytest.mark.parametrize(
    "unsafe_name",
    [
        "..\\outside.txt",
        "word\\..\\outside.txt",
        "\\outside.txt",
        "\\\\server\\share\\outside.txt",
    ],
)
def test_rejects_office_archive_backslash_paths(
    tmp_path,
    unsafe_name,
):
    path = tmp_path / "backslash-path.docx"

    make_office_archive(
        path,
        ".docx",
        entries={
            "[Content_Types].xml": b"<Types/>",
            "word/document.xml": b"<document/>",
            unsafe_name: b"unsafe content",
        },
    )

    with pytest.raises(ValueError, match="Invalid Office"):
        validate_document_file(
            path,
            "backslash-path.docx",
            OFFICE_MIME,
        )

def test_rejects_raw_backslash_office_entry(tmp_path, monkeypatch):
    from types import SimpleNamespace

    path = tmp_path / "raw-backslash.docx"
    path.write_bytes(b"test")

    unsafe_entry = SimpleNamespace(
        filename="word\\document.xml",
        compress_type=zipfile.ZIP_STORED,
        external_attr=0,
        flag_bits=0,
        file_size=0,
        compress_size=0,
    )

    class FakeArchive:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc_value, traceback):
            return False

        def infolist(self):
            return [unsafe_entry]

    monkeypatch.setattr(
        file_validation_service.zipfile,
        "ZipFile",
        lambda *args, **kwargs: FakeArchive(),
    )

    with pytest.raises(ValueError, match="Invalid Office"):
        file_validation_service._validate_office_archive(
            path,
            ".docx",
        )
