
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import pytest
from fastapi import UploadFile
from pypdf import PdfWriter

from app.services.document_storage_service import (
    DocumentStorageService,
)


@pytest.fixture
def storage(tmp_path: Path) -> DocumentStorageService:
    return DocumentStorageService(
        original_dir=tmp_path / "original",
        sanitized_dir=tmp_path / "sanitized",
        max_file_size_bytes=1024,
    )


def make_pdf_bytes() -> bytes:
    """Generate a genuine, structurally valid PDF for tests."""
    writer = PdfWriter()
    writer.add_blank_page(width=72, height=72)

    output = BytesIO()
    writer.write(output)

    return output.getvalue()


def make_upload(
    filename: str,
    content: bytes,
    content_type: str = "application/pdf",
) -> UploadFile:
    return UploadFile(
        filename=filename,
        file=BytesIO(content),
        headers={"content-type": content_type},
    )


@pytest.mark.anyio
async def test_save_original_success(storage):
    content = make_pdf_bytes()
    upload = make_upload("report.pdf", content)

    stored = await storage.save_original(upload)

    saved_path = storage.get_original_path(stored.storage_key)

    assert saved_path.exists()
    assert saved_path.read_bytes() == content
    assert stored.original_filename == "report.pdf"
    assert stored.content_type == "application/pdf"
    assert stored.file_size_bytes == len(content)
    assert stored.sha256_hash == sha256(content).hexdigest()
    assert stored.storage_key.endswith(".pdf")
    assert stored.storage_key != "report.pdf"


@pytest.mark.anyio
async def test_save_original_strips_client_path(storage):
    upload = make_upload(
        r"C:\private\folder\report.pdf",
        make_pdf_bytes(),
    )

    stored = await storage.save_original(upload)

    assert stored.original_filename == "report.pdf"


@pytest.mark.anyio
async def test_save_original_rejects_missing_filename(storage):
    upload = make_upload("", b"document")

    with pytest.raises(ValueError, match="valid filename"):
        await storage.save_original(upload)


@pytest.mark.anyio
async def test_save_original_rejects_unsupported_extension(storage):
    upload = make_upload("malware.exe", b"content")

    with pytest.raises(ValueError, match="Unsupported document file type"):
        await storage.save_original(upload)


@pytest.mark.anyio
async def test_save_original_rejects_empty_file(storage):
    upload = make_upload("empty.pdf", b"")

    with pytest.raises(ValueError, match="empty"):
        await storage.save_original(upload)


@pytest.mark.anyio
async def test_save_original_rejects_oversized_file(storage):
    upload = make_upload("large.pdf", b"x" * 1025)

    with pytest.raises(ValueError, match="maximum allowed file size"):
        await storage.save_original(upload)

    assert list(storage.original_dir.glob("*.uploading")) == []


def test_storage_rejects_invalid_storage_key(storage):
    invalid_keys = [
        "",
        ".",
        "..",
        "../outside.pdf",
        r"..\outside.pdf",
        "folder/file.pdf",
    ]

    for key in invalid_keys:
        with pytest.raises(ValueError, match="Invalid storage key"):
            storage.get_original_path(key)


def test_original_and_sanitized_directories_are_separate(storage):
    assert storage.original_dir != storage.sanitized_dir
    assert storage.original_dir.parent == storage.sanitized_dir.parent


def test_delete_original(storage):
    storage.original_dir.mkdir(parents=True, exist_ok=True)
    path = storage.original_dir / "original.pdf"
    path.write_bytes(b"original")

    assert storage.delete_original("original.pdf") is True
    assert not path.exists()
    assert storage.delete_original("original.pdf") is False


def test_delete_sanitized(storage):
    storage.sanitized_dir.mkdir(parents=True, exist_ok=True)
    path = storage.sanitized_dir / "sanitized.txt"
    path.write_bytes(b"sanitized")

    assert storage.delete_sanitized("sanitized.txt") is True
    assert not path.exists()
    assert storage.delete_sanitized("sanitized.txt") is False


def test_storage_rejects_unsupported_backend(tmp_path):
    with pytest.raises(RuntimeError, match="not supported"):
        DocumentStorageService(
            original_dir=tmp_path / "original",
            sanitized_dir=tmp_path / "sanitized",
            storage_backend="cloud",
        )


def test_storage_rejects_invalid_maximum_file_size(tmp_path):
    with pytest.raises(ValueError, match="greater than zero"):
        DocumentStorageService(
            original_dir=tmp_path / "original",
            sanitized_dir=tmp_path / "sanitized",
            max_file_size_bytes=0,
        )


@pytest.mark.anyio
async def test_save_original_closes_upload_after_success(storage):
    upload = make_upload("report.txt", b"document", "text/plain")

    await storage.save_original(upload)

    assert upload.file.closed is True


@pytest.mark.anyio
async def test_save_original_closes_upload_after_failure(storage):
    upload = make_upload("invalid.exe", b"document")

    with pytest.raises(ValueError):
        await storage.save_original(upload)

    assert upload.file.closed is True


@pytest.mark.anyio
async def test_save_original_removes_temporary_file_after_write_failure(storage):
    upload = make_upload("report.txt", b"document", "text/plain")

    original_open = Path.open

    def failing_open(path, *args, **kwargs):
        if path.name.endswith(".uploading"):
            raise OSError("Simulated storage write failure")

        return original_open(path, *args, **kwargs)

    with patch.object(Path, "open", failing_open):
        with pytest.raises(OSError, match="Simulated storage write failure"):
            await storage.save_original(upload)

    assert upload.file.closed is True
    assert list(storage.original_dir.glob("*.uploading")) == []
    assert list(storage.original_dir.glob("*.pdf")) == []


@pytest.mark.anyio
async def test_save_original_rejects_file_signature_mismatch(storage):
    upload = make_upload(
        "fake.pdf",
        b"This is not a PDF document.",
        "application/pdf",
    )

    with pytest.raises(ValueError, match="does not match PDF format"):
        await storage.save_original(upload)

    assert upload.file.closed is True
    assert list(storage.original_dir.glob("*.pdf")) == []
    assert list(storage.original_dir.glob(".*.uploading")) == []


@pytest.mark.anyio
async def test_save_original_rejects_mime_mismatch(storage):
    upload = make_upload(
        "report.pdf",
        make_pdf_bytes(),
        "image/png",
    )

    with pytest.raises(ValueError, match="does not match its extension"):
        await storage.save_original(upload)

    assert upload.file.closed is True
    assert list(storage.original_dir.glob("*.pdf")) == []
    assert list(storage.original_dir.glob(".*.uploading")) == []


@pytest.mark.anyio
async def test_save_original_stores_server_detected_mime_type(storage):
    upload = make_upload(
        "report.txt",
        b"Valid text document",
        "application/octet-stream",
    )

    stored = await storage.save_original(upload)

    assert stored.content_type == "text/plain"
    assert storage.get_original_path(stored.storage_key).is_file()


@pytest.mark.anyio
async def test_save_original_never_overwrites_existing_storage_file(
    storage,
    monkeypatch,
):
    existing_key = f"{uuid4().hex}.txt"
    existing_path = storage.original_dir / existing_key

    storage.original_dir.mkdir(parents=True, exist_ok=True)
    existing_path.write_bytes(b"existing protected content")

    # Simulate a stale existence check.
    # The destination exists, but Path.exists() reports that it does not.
    original_exists = Path.exists

    def stale_exists(path):
        if path == existing_path:
            return False

        return original_exists(path)

    monkeypatch.setattr(Path, "exists", stale_exists)

    monkeypatch.setattr(
        "app.services.document_storage_service.uuid4",
        lambda: type("FixedUUID", (), {"hex": existing_key[:-4]})(),
    )

    upload = make_upload(
        "report.txt",
        b"new document content",
        "text/plain",
    )

    with pytest.raises(FileExistsError):
        await storage.save_original(upload)

    # The existing file must never be overwritten.
    assert existing_path.read_bytes() == b"existing protected content"

    # No temporary upload files should remain.
    assert list(storage.original_dir.glob(".*.uploading")) == []


@pytest.mark.anyio
async def test_save_original_preserves_write_error_if_cleanup_fails(
    storage,
    monkeypatch,
):
    upload = make_upload(
        "report.txt",
        b"document",
        "text/plain",
    )

    original_open = Path.open

    def failing_open(path, *args, **kwargs):
        if path.name.endswith(".uploading"):
            raise OSError("Original simulated write failure")

        return original_open(path, *args, **kwargs)

    def failing_unlink(*args, **kwargs):
        raise PermissionError("Simulated cleanup failure")

    monkeypatch.setattr(Path, "open", failing_open)
    monkeypatch.setattr(Path, "unlink", failing_unlink)

    with pytest.raises(
        OSError,
        match="Original simulated write failure",
    ):
        await storage.save_original(upload)

    assert upload.file.closed is True


@pytest.mark.anyio
async def test_save_original_closes_upload_before_permanent_storage(
    storage,
    monkeypatch,
):
    upload = make_upload(
        "report.txt",
        b"document",
        "text/plain",
    )

    original_close = upload.close

    async def failing_close():
        raise OSError("Simulated upload close failure")

    monkeypatch.setattr(upload, "close", failing_close)

    with pytest.raises(OSError, match="Simulated upload close failure"):
        await storage.save_original(upload)

    assert list(storage.original_dir.glob("*.txt")) == []
    assert list(storage.original_dir.glob(".*.uploading")) == []

    monkeypatch.setattr(upload, "close", original_close)
    await upload.close()


def test_save_sanitized_content_success(storage):
    sanitized_text = (
        "Customer: Puneeth\n"
        "Account: XXXX XXXX 1234\n"
        "Password: [REDACTED_PASSWORD]"
    )

    stored = storage.save_sanitized_content(sanitized_text)

    saved_path = storage.get_sanitized_path(stored.storage_key)

    assert saved_path.is_file()
    assert saved_path.read_text(encoding="utf-8") == sanitized_text
    assert stored.storage_key.endswith(".txt")
    assert stored.file_size_bytes == len(sanitized_text.encode("utf-8"))
    assert stored.sha256_hash == sha256(
        sanitized_text.encode("utf-8")
    ).hexdigest()
    assert storage.get_original_path(stored.storage_key).parent == (
        storage.original_dir
    )


def test_save_sanitized_content_supports_unicode(storage):
    sanitized_text = "Name: ग्राहक\nStatus: सुरक्षित"

    stored = storage.save_sanitized_content(sanitized_text)

    saved_path = storage.get_sanitized_path(stored.storage_key)

    assert saved_path.read_text(encoding="utf-8") == sanitized_text
    assert stored.sha256_hash == sha256(
        sanitized_text.encode("utf-8")
    ).hexdigest()
def test_read_sanitized_content_success(storage):
    sanitized_text = "Customer: [REDACTED]\nStatus: Verified"

    stored = storage.save_sanitized_content(sanitized_text)

    result = storage.read_sanitized_content(
        stored.storage_key,
        stored.sha256_hash,
    )

    assert result == sanitized_text


def test_read_sanitized_content_supports_unicode(storage):
    sanitized_text = "Name: ग्राहक\nStatus: सुरक्षित"

    stored = storage.save_sanitized_content(sanitized_text)

    result = storage.read_sanitized_content(
        stored.storage_key,
        stored.sha256_hash,
    )

    assert result == sanitized_text


def test_read_sanitized_content_rejects_modified_content(storage):
    stored = storage.save_sanitized_content("Original sanitized text")

    path = storage.get_sanitized_path(stored.storage_key)

    # Simulate an artifact being modified after it was stored.
    path.write_text(
        "Modified content",
        encoding="utf-8",
    )

    with pytest.raises(
        ValueError,
        match="integrity verification failed",
    ):
        storage.read_sanitized_content(
            stored.storage_key,
            stored.sha256_hash,
        )


def test_read_sanitized_content_rejects_incorrect_expected_hash(storage):
    stored = storage.save_sanitized_content("Verified sanitized text")

    with pytest.raises(
        ValueError,
        match="integrity verification failed",
    ):
        storage.read_sanitized_content(
            stored.storage_key,
            "0" * 64,
        )


@pytest.mark.parametrize(
    "invalid_hash",
    [
        "",
        "invalid",
        "A" * 64,
        "g" * 64,
    ],
)
def test_read_sanitized_content_rejects_invalid_hash(
    storage,
    invalid_hash,
):
    stored = storage.save_sanitized_content("Verified sanitized text")

    with pytest.raises(
        ValueError,
        match="integrity verification failed",
    ):
        storage.read_sanitized_content(
            stored.storage_key,
            invalid_hash,
        )


def test_read_sanitized_content_rejects_invalid_utf8(storage):
    stored = storage.save_sanitized_content("Original text")

    path = storage.get_sanitized_path(stored.storage_key)
    path.write_bytes(b"\xff\xfe\xfa")

    # The expected hash matches these bytes, but they are not valid UTF-8.
    modified_hash = sha256(b"\xff\xfe\xfa").hexdigest()

    with pytest.raises(
        ValueError,
        match="integrity verification failed",
    ):
        storage.read_sanitized_content(
            stored.storage_key,
            modified_hash,
        )


def test_read_sanitized_content_rejects_missing_file(storage):
    stored = storage.save_sanitized_content("Verified sanitized text")

    path = storage.get_sanitized_path(stored.storage_key)
    path.unlink()

    with pytest.raises(
        ValueError,
        match="integrity verification failed",
    ) as exc_info:
        storage.read_sanitized_content(
            stored.storage_key,
            stored.sha256_hash,
        )

    # The error must not disclose the storage path.
    assert str(path) not in str(exc_info.value)


def test_read_sanitized_content_rejects_oversized_artifact(storage):
    stored = storage.save_sanitized_content("Original text")

    path = storage.get_sanitized_path(stored.storage_key)

    # Simulate an artifact exceeding the configured storage limit.
    path.write_bytes(b"x" * (storage.max_file_size_bytes + 1))

    with pytest.raises(
        ValueError,
        match="integrity verification failed",
    ):
        storage.read_sanitized_content(
            stored.storage_key,
            stored.sha256_hash,
        )


def test_read_sanitized_content_handles_storage_read_error(
    storage,
    monkeypatch,
):
    stored = storage.save_sanitized_content("Verified sanitized text")

    path = storage.get_sanitized_path(stored.storage_key)
    original_open = Path.open

    def failing_open(self, *args, **kwargs):
        if self == path:
            raise PermissionError("Simulated storage access failure")

        return original_open(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", failing_open)

    with pytest.raises(
        ValueError,
        match="integrity verification failed",
    ) as exc_info:
        storage.read_sanitized_content(
            stored.storage_key,
            stored.sha256_hash,
        )

    # The underlying filesystem error must not leak.
    assert str(path) not in str(exc_info.value)
    assert "PermissionError" not in str(exc_info.value)
    assert "Simulated storage access failure" not in str(exc_info.value)

def test_save_sanitized_content_rejects_non_string(storage):
    with pytest.raises(ValueError, match="must be text"):
        storage.save_sanitized_content(None)


def test_save_sanitized_content_rejects_oversized_content(storage):
    with pytest.raises(
        ValueError,
        match="maximum allowed file size",
    ):
        storage.save_sanitized_content("x" * 1025)

    assert list(storage.sanitized_dir.glob("*.txt")) == []
    assert list(storage.sanitized_dir.glob(".*.uploading")) == []


def test_save_sanitized_content_never_overwrites_existing_file(
    storage,
    monkeypatch,
):
    existing_key = "fixed-storage-key.txt"
    existing_path = storage.sanitized_dir / existing_key

    storage.sanitized_dir.mkdir(parents=True, exist_ok=True)
    existing_path.write_text(
        "existing protected content",
        encoding="utf-8",
    )

    class FixedUUID:
        hex = "fixed-storage-key"

    monkeypatch.setattr(
        "app.services.document_storage_service.uuid4",
        lambda: FixedUUID(),
    )

    with pytest.raises(FileExistsError):
        storage.save_sanitized_content("new sanitized content")

    # Existing content must never be overwritten.
    assert existing_path.read_text(encoding="utf-8") == (
        "existing protected content"
    )

    # The temporary file must be removed after publication fails.
    assert list(storage.sanitized_dir.glob(".*.uploading")) == []
