
import os
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path, PurePosixPath
from uuid import uuid4

from fastapi import UploadFile

from app.core.config import settings
from app.services.file_validation_service import validate_document_file


ALLOWED_EXTENSIONS = {
    ".pdf",
    ".docx",
    ".txt",
    ".csv",
    ".pptx",
    ".md",
    ".png",
    ".jpg",
    ".jpeg",
}

CHUNK_SIZE = 1024 * 1024


@dataclass(frozen=True)
class StoredDocument:
    """Information about a successfully stored original document."""

    storage_key: str
    original_filename: str
    content_type: str
    file_size_bytes: int
    sha256_hash: str


@dataclass(frozen=True)
class StoredSanitizedContent:
    """Metadata for a successfully stored sanitized text artifact."""

    storage_key: str
    file_size_bytes: int
    sha256_hash: str


class DocumentStorageService:
    """
    Private local document storage.

    Original files are stored separately from sanitized derivatives.
    Database metadata and ownership are managed by separate services.
    """

    def __init__(
        self,
        *,
        original_dir: Path | None = None,
        sanitized_dir: Path | None = None,
        max_file_size_bytes: int | None = None,
        storage_backend: str | None = None,
    ) -> None:
        self.storage_backend = (
            storage_backend or settings.storage_backend
        )

        if self.storage_backend != "local":
            raise RuntimeError(
                "The configured document storage backend is not supported."
            )

        self.original_dir = (
            original_dir or settings.upload_dir
        ).resolve()

        self.sanitized_dir = (
            sanitized_dir or settings.sanitized_dir
        ).resolve()

        self.max_file_size_bytes = (
            max_file_size_bytes
            if max_file_size_bytes is not None
            else settings.max_file_size_mb * 1024 * 1024
        )

        if self.max_file_size_bytes <= 0:
            raise ValueError(
                "Maximum file size must be greater than zero."
            )

    @staticmethod
    def _validate_filename(filename: str | None) -> str:
        """Return a safe filename without any client-supplied path."""

        if not filename or "\x00" in filename:
            raise ValueError("A valid filename is required.")

        normalized = filename.replace("\\", "/")
        safe_filename = PurePosixPath(normalized).name

        if not safe_filename or safe_filename in {".", ".."}:
            raise ValueError("A valid filename is required.")

        if len(safe_filename) > 255:
            raise ValueError("Filename is too long.")

        extension = Path(safe_filename).suffix.lower()

        if extension not in ALLOWED_EXTENSIONS:
            raise ValueError("Unsupported document file type.")

        return safe_filename

    @staticmethod
    def _resolve_storage_path(
        storage_dir: Path,
        storage_key: str,
    ) -> Path:
        """Resolve a storage key without allowing path traversal."""

        if (
            not storage_key
            or storage_key in {".", ".."}
            or "/" in storage_key
            or "\\" in storage_key
        ):
            raise ValueError("Invalid storage key.")

        root = storage_dir.resolve()
        candidate = (root / storage_key).resolve()

        if candidate.parent != root:
            raise ValueError("Invalid storage key.")

        return candidate

    async def save_original(
        self,
        upload: UploadFile,
    ) -> StoredDocument:
        """
        Stream, validate and store an uploaded original document.

        Validation happens on the temporary file before permanent storage.
        The server determines the canonical MIME type.

        Publication uses an atomic no-overwrite operation. If the destination
        already exists, storage fails instead of replacing the existing file.
        """

        temporary_path: Path | None = None
        final_path: Path | None = None
        final_created = False
        upload_close_attempted = False

        try:
            original_filename = self._validate_filename(upload.filename)

            declared_content_type = (
                upload.content_type or "application/octet-stream"
            )

            if len(declared_content_type) > 127:
                raise ValueError("Invalid content type.")

            extension = Path(original_filename).suffix.lower()
            storage_key = f"{uuid4().hex}{extension}"

            self.original_dir.mkdir(parents=True, exist_ok=True)

            final_path = self._resolve_storage_path(
                self.original_dir,
                storage_key,
            )

            temporary_key = f".{uuid4().hex}.uploading"
            temporary_path = self._resolve_storage_path(
                self.original_dir,
                temporary_key,
            )

            total_size = 0
            file_hash = sha256()

            with temporary_path.open("xb") as destination:
                while True:
                    chunk = await upload.read(CHUNK_SIZE)

                    if not chunk:
                        break

                    total_size += len(chunk)

                    if total_size > self.max_file_size_bytes:
                        raise ValueError(
                            "Document exceeds the maximum allowed file size."
                        )

                    destination.write(chunk)
                    file_hash.update(chunk)

            if total_size == 0:
                raise ValueError("Uploaded document is empty.")

            # Validate the complete temporary file before permanent storage.
            content_type = validate_document_file(
                temporary_path,
                original_filename,
                declared_content_type,
            )

            # Close the upload before publishing the permanent file.
            upload_close_attempted = True
            await upload.close()

            # Atomic no-overwrite publication.
            # os.link raises FileExistsError if the destination already exists.
            os.link(temporary_path, final_path)
            final_created = True

            # Remove the temporary directory entry after successful publication.
            temporary_path.unlink()
            temporary_path = None

            return StoredDocument(
                storage_key=storage_key,
                original_filename=original_filename,
                content_type=content_type,
                file_size_bytes=total_size,
                sha256_hash=file_hash.hexdigest(),
            )

        except BaseException:
            # If publication succeeded but a later operation failed,
            # remove the permanent file created by this operation.
            if final_created and final_path is not None:
                try:
                    final_path.unlink(missing_ok=True)
                except OSError:
                    pass

            # Best-effort temporary-file cleanup.
            if temporary_path is not None:
                try:
                    temporary_path.unlink(missing_ok=True)
                except OSError:
                    pass

            raise

        finally:
            # Always attempt to close the upload.
            # Do not let a close error mask an earlier exception or success.
            if not upload_close_attempted:
                upload_close_attempted = True

                try:
                    await upload.close()
                except Exception:
                    pass

    def save_sanitized_content(
        self,
        sanitized_text: str,
    ) -> StoredSanitizedContent:
        """
        Atomically publish independently validated sanitized text.

        Only UTF-8 text is stored in the separate sanitized directory.
        The method never accepts a client-supplied filename or storage key.

        Existing files are never overwritten.
        """

        if not isinstance(sanitized_text, str):
            raise ValueError("Sanitized content must be text.")

        try:
            content = sanitized_text.encode("utf-8")
        except UnicodeEncodeError:
            raise ValueError(
                "Sanitized content cannot be encoded safely."
            ) from None

        total_size = len(content)

        if total_size > self.max_file_size_bytes:
            raise ValueError(
                "Sanitized content exceeds the maximum allowed file size."
            )

        storage_key = f"{uuid4().hex}.txt"

        self.sanitized_dir.mkdir(parents=True, exist_ok=True)

        final_path = self._resolve_storage_path(
            self.sanitized_dir,
            storage_key,
        )

        temporary_key = f".{uuid4().hex}.uploading"
        temporary_path = self._resolve_storage_path(
            self.sanitized_dir,
            temporary_key,
        )

        final_created = False

        try:
            with temporary_path.open("xb") as destination:
                destination.write(content)
                destination.flush()
                os.fsync(destination.fileno())

            # Atomic publication without overwriting an existing artifact.
            os.link(temporary_path, final_path)
            final_created = True

            temporary_path.unlink()

            return StoredSanitizedContent(
                storage_key=storage_key,
                file_size_bytes=total_size,
                sha256_hash=sha256(content).hexdigest(),
            )

        except BaseException:
            if final_created:
                try:
                    final_path.unlink(missing_ok=True)
                except OSError:
                    pass

            try:
                temporary_path.unlink(missing_ok=True)
            except OSError:
                pass

            raise

    def get_original_path(self, storage_key: str) -> Path:
        """Resolve the private original file path."""

        return self._resolve_storage_path(
            self.original_dir,
            storage_key,
        )

    def get_sanitized_path(self, storage_key: str) -> Path:
        """Resolve a sanitized derivative path."""

        return self._resolve_storage_path(
            self.sanitized_dir,
            storage_key,
        )

    def read_sanitized_content(
        self,
        storage_key: str,
        expected_sha256: str,
    ) -> str:
        """
        Read sanitized text only after verifying its expected SHA-256.

        The expected hash must come from trusted document metadata.
        Content is never returned if its integrity cannot be verified.
        """

        # Validate the trusted expected hash before accessing storage.
        if (
            not isinstance(expected_sha256, str)
            or len(expected_sha256) != 64
            or any(
                character not in "0123456789abcdef"
                for character in expected_sha256
            )
        ):
            raise ValueError(
                "Sanitized content integrity verification failed."
            )

        path = self.get_sanitized_path(storage_key)

        try:
            # Read at most the configured limit plus one byte.
            # This prevents an unexpectedly large artifact from being
            # loaded entirely into memory.
            with path.open("rb") as source:
                content = source.read(
                    self.max_file_size_bytes + 1
                )

        except OSError:
            raise ValueError(
                "Sanitized content integrity verification failed."
            ) from None

        if len(content) > self.max_file_size_bytes:
            raise ValueError(
                "Sanitized content integrity verification failed."
            )

        actual_sha256 = sha256(content).hexdigest()

        if actual_sha256 != expected_sha256:
            raise ValueError(
                "Sanitized content integrity verification failed."
            )

        try:
            return content.decode("utf-8")
        except UnicodeDecodeError:
            raise ValueError(
                "Sanitized content integrity verification failed."
            ) from None

    def delete_original(self, storage_key: str) -> bool:
        """Delete an original file if it exists."""

        path = self.get_original_path(storage_key)

        if not path.is_file():
            return False

        path.unlink(missing_ok=True)
        return True

    def delete_sanitized(self, storage_key: str) -> bool:
        """Delete a sanitized derivative if it exists."""

        path = self.get_sanitized_path(storage_key)

        if not path.is_file():
            return False

        path.unlink(missing_ok=True)
        return True


document_storage = DocumentStorageService()
