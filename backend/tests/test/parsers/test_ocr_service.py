
import subprocess
from types import SimpleNamespace

import pytest
from PIL import Image

from app.parsers.ocr import ocr_service


# ------------------------------------------------------------
# Image validation tests
# ------------------------------------------------------------

def test_ocr_rejects_image_exceeding_max_dimension():
    image = SimpleNamespace(
        size=(12001, 100)
    )

    with pytest.raises(
        ocr_service.OCRProcessingError,
        match="dimensions exceed",
    ):
        ocr_service._validate_image_dimensions(image)


def test_ocr_rejects_image_exceeding_pixel_limit():
    image = SimpleNamespace(
        size=(7000, 6000)
    )

    with pytest.raises(
        ocr_service.OCRProcessingError,
        match="pixel count exceeds",
    ):
        ocr_service._validate_image_dimensions(image)


def test_ocr_rejects_invalid_image_dimensions():
    image = SimpleNamespace(
        size=(0, 100)
    )

    with pytest.raises(
        ocr_service.OCRProcessingError,
        match="dimensions are invalid",
    ):
        ocr_service._validate_image_dimensions(image)


# ------------------------------------------------------------
# Image preprocessing tests
# ------------------------------------------------------------

def test_ocr_preprocessing_upscales_small_image():
    image = Image.new(
        "RGB",
        (100, 80),
        color="white",
    )

    try:
        processed = ocr_service._preprocess_image(
            image
        )

        try:
            assert processed.size == (300, 240)
            assert processed.mode == "L"

        finally:
            processed.close()

    finally:
        image.close()


def test_ocr_preprocessing_respects_pixel_limit(
    monkeypatch,
):
    monkeypatch.setattr(
        ocr_service.settings,
        "ocr_max_image_pixels",
        10000,
    )

    image = Image.new(
        "RGB",
        (100, 100),
        color="white",
    )

    try:
        processed = ocr_service._preprocess_image(
            image
        )

        try:
            assert processed.size == (100, 100)

            assert (
                processed.width * processed.height
                <= 10000
            )

        finally:
            processed.close()

    finally:
        image.close()


# ------------------------------------------------------------
# Tesseract execution tests
# ------------------------------------------------------------

def test_ocr_tesseract_timeout_is_handled_safely(
    monkeypatch,
):
    def raise_timeout(*args, **kwargs):
        raise RuntimeError("Sensitive document content")

    monkeypatch.setattr(
        ocr_service.pytesseract,
        "image_to_string",
        raise_timeout,
    )

    image = Image.new(
        "L",
        (100, 100),
        color="white",
    )

    try:
        with pytest.raises(
            ocr_service.OCRProcessingError
        ) as exc_info:
            ocr_service._run_tesseract(image)

        assert (
            str(exc_info.value)
            == "OCR processing failed or exceeded its time limit."
        )

        assert "Sensitive document content" not in str(
            exc_info.value
        )

    finally:
        image.close()


def test_ocr_tesseract_receives_configured_timeout(
    monkeypatch,
):
    captured = {}

    monkeypatch.setattr(
        ocr_service.settings,
        "ocr_timeout_seconds",
        45,
    )

    def fake_image_to_string(image, **kwargs):
        captured.update(kwargs)
        return "Test OCR result"

    monkeypatch.setattr(
        ocr_service.pytesseract,
        "image_to_string",
        fake_image_to_string,
    )

    image = Image.new(
        "L",
        (100, 100),
        color="white",
    )

    try:
        result = ocr_service._run_tesseract(
            image
        )

        assert result == "Test OCR result"
        assert captured["timeout"] == 45
        assert captured["config"] == "--oem 3 --psm 6"

    finally:
        image.close()


# ------------------------------------------------------------
# Image extraction tests
# ------------------------------------------------------------

def test_ocr_extracts_text_from_image(
    tmp_path,
    monkeypatch,
):
    image_path = tmp_path / "sample.png"

    image = Image.new(
        "RGB",
        (100, 100),
        color="white",
    )

    try:
        image.save(image_path)

    finally:
        image.close()

    monkeypatch.setattr(
        ocr_service,
        "_run_tesseract",
        lambda image: "Extracted document text",
    )

    result = ocr_service.extract_text_from_image(
        image_path
    )

    assert result == "Extracted document text"


def test_ocr_rejects_corrupted_image_safely(
    tmp_path,
):
    image_path = tmp_path / "corrupted.png"

    image_path.write_bytes(
        b"Invalid image content"
    )

    with pytest.raises(
        ocr_service.OCRProcessingError,
        match="Image could not be processed",
    ):
        ocr_service.extract_text_from_image(
            image_path
        )


# ------------------------------------------------------------
# PDF page-count tests
# ------------------------------------------------------------

def test_ocr_rejects_pdf_exceeding_page_limit(
    tmp_path,
    monkeypatch,
):
    pdf_path = tmp_path / "large.pdf"
    pdf_path.write_bytes(b"mock pdf")

    class FakeReader:
        is_encrypted = False
        pages = [object(), object()]

    monkeypatch.setattr(
        ocr_service,
        "PdfReader",
        lambda path: FakeReader(),
    )

    monkeypatch.setattr(
        ocr_service.settings,
        "ocr_max_pdf_pages",
        1,
    )

    def unexpected_conversion(*args, **kwargs):
        pytest.fail(
            "PDF conversion must not run when page limit is exceeded"
        )

    monkeypatch.setattr(
        ocr_service,
        "convert_from_path",
        unexpected_conversion,
    )

    with pytest.raises(
        ocr_service.OCRProcessingError,
        match="permitted OCR page limit",
    ):
        ocr_service.extract_text_from_scanned_pdf(
            pdf_path
        )


# ------------------------------------------------------------
# PDF page-by-page processing tests
# ------------------------------------------------------------

def test_ocr_processes_pdf_one_page_at_a_time(
    tmp_path,
    monkeypatch,
):
    pdf_path = tmp_path / "sample.pdf"
    pdf_path.write_bytes(b"mock pdf")

    class FakeReader:
        is_encrypted = False
        pages = [object(), object()]

    monkeypatch.setattr(
        ocr_service,
        "PdfReader",
        lambda path: FakeReader(),
    )

    conversion_calls = []

    def fake_convert_from_path(
        path,
        **kwargs,
    ):
        conversion_calls.append(kwargs)

        return [
            Image.new(
                "RGB",
                (100, 100),
                color="white",
            )
        ]

    monkeypatch.setattr(
        ocr_service,
        "convert_from_path",
        fake_convert_from_path,
    )

    monkeypatch.setattr(
        ocr_service,
        "_run_tesseract",
        lambda image: "Extracted page text",
    )

    result = ocr_service.extract_text_from_scanned_pdf(
        pdf_path
    )

    assert result == (
        "Extracted page text\n\n"
        "Extracted page text"
    )

    assert len(conversion_calls) == 2

    assert conversion_calls[0]["first_page"] == 1
    assert conversion_calls[0]["last_page"] == 1

    assert conversion_calls[1]["first_page"] == 2
    assert conversion_calls[1]["last_page"] == 2

    for call in conversion_calls:
        assert call["thread_count"] == 1
        assert call["dpi"] == ocr_service.settings.ocr_pdf_dpi
        assert call["timeout"] == ocr_service.settings.ocr_timeout_seconds


# ------------------------------------------------------------
# PDF timeout and safe error tests
# ------------------------------------------------------------

def test_ocr_pdf_conversion_timeout_is_handled_safely(
    tmp_path,
    monkeypatch,
):
    pdf_path = tmp_path / "timeout.pdf"
    pdf_path.write_bytes(b"mock pdf")

    class FakeReader:
        is_encrypted = False
        pages = [object()]

    monkeypatch.setattr(
        ocr_service,
        "PdfReader",
        lambda path: FakeReader(),
    )

    def raise_timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired(
            cmd="pdftoppm",
            timeout=30,
        )

    monkeypatch.setattr(
        ocr_service,
        "convert_from_path",
        raise_timeout,
    )

    with pytest.raises(
        ocr_service.OCRProcessingError,
        match="PDF page conversion failed",
    ) as exc_info:
        ocr_service.extract_text_from_scanned_pdf(
            pdf_path
        )

    assert "pdftoppm" not in str(exc_info.value)


def test_ocr_pdf_conversion_does_not_expose_sensitive_content(
    tmp_path,
    monkeypatch,
):
    pdf_path = tmp_path / "sensitive.pdf"
    pdf_path.write_bytes(b"mock pdf")

    class FakeReader:
        is_encrypted = False
        pages = [object()]

    monkeypatch.setattr(
        ocr_service,
        "PdfReader",
        lambda path: FakeReader(),
    )

    def raise_failure(*args, **kwargs):
        raise RuntimeError(
            "Sensitive document: account number 123456789"
        )

    monkeypatch.setattr(
        ocr_service,
        "convert_from_path",
        raise_failure,
    )

    with pytest.raises(
        ocr_service.OCRProcessingError
    ) as exc_info:
        ocr_service.extract_text_from_scanned_pdf(
            pdf_path
        )

    assert "123456789" not in str(exc_info.value)
    assert "Sensitive document" not in str(exc_info.value)
def test_ocr_pdf_processes_only_requested_pages(
    tmp_path,
    monkeypatch,
):
    from PIL import Image

    import app.parsers.ocr.ocr_service as ocr_service

    pdf_path = tmp_path / "selected_pages.pdf"
    pdf_path.touch()

    conversion_calls = []

    def fake_convert_from_path(path, **kwargs):
        conversion_calls.append(kwargs)

        return [
            Image.new("RGB", (100, 100))
        ]

    monkeypatch.setattr(
        ocr_service,
        "_validate_pdf_page_count",
        lambda path: 3,
    )

    monkeypatch.setattr(
        ocr_service,
        "convert_from_path",
        fake_convert_from_path,
    )

    monkeypatch.setattr(
        ocr_service,
        "_run_tesseract",
        lambda image: "Selected page text",
    )

    result = ocr_service.extract_text_from_scanned_pdf(
        pdf_path,
        page_numbers=[2],
    )

    assert result == "Selected page text"
    assert len(conversion_calls) == 1
    assert conversion_calls[0]["first_page"] == 2
    assert conversion_calls[0]["last_page"] == 2


def test_ocr_pdf_rejects_invalid_page_selection(
    tmp_path,
    monkeypatch,
):
    import pytest

    import app.parsers.ocr.ocr_service as ocr_service

    pdf_path = tmp_path / "invalid_selection.pdf"
    pdf_path.touch()

    monkeypatch.setattr(
        ocr_service,
        "_validate_pdf_page_count",
        lambda path: 3,
    )

    invalid_selections = [
        [0],
        [4],
        [1, 1],
        [2, 1],
        [True],
    ]

    for selection in invalid_selections:
        with pytest.raises(
            ocr_service.OCRProcessingError,
            match="page selection is invalid",
        ):
            ocr_service.extract_text_from_scanned_pdf(
                pdf_path,
                page_numbers=selection,
            )