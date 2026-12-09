from unittest.mock import MagicMock, patch

from app.parsers.pdf_parser import PDFParser


@patch("app.parsers.pdf_parser.extract_text_from_scanned_pdf")
@patch("app.parsers.pdf_parser.PdfReader")
def test_pdf_parser_uses_native_text_when_all_pages_have_text(
    mock_reader,
    mock_ocr,
    tmp_path,
):
    mock_reader.return_value.pages = [
        MagicMock(
            extract_text=lambda: "Native page one content."
        ),
        MagicMock(
            extract_text=lambda: "Native page two content."
        ),
    ]

    file_path = tmp_path / "native.pdf"
    file_path.touch()

    extracted_text = PDFParser().parse(file_path)

    assert "Native page one content." in extracted_text
    assert "Native page two content." in extracted_text
    mock_ocr.assert_not_called()


@patch("app.parsers.pdf_parser.extract_text_from_scanned_pdf")
@patch("app.parsers.pdf_parser.PdfReader")
def test_pdf_parser_uses_ocr_when_native_text_is_missing(
    mock_reader,
    mock_ocr,
    tmp_path,
):
    mock_reader.return_value.pages = [
        MagicMock(extract_text=lambda: ""),
    ]
    mock_ocr.return_value = "OCR extracted password: example-secret"

    file_path = tmp_path / "scanned.pdf"
    file_path.touch()

    extracted_text = PDFParser().parse(file_path)

    assert "OCR extracted password: example-secret" in extracted_text
    mock_ocr.assert_called_once_with(
    file_path,
    page_numbers=[1],
    )


@patch("app.parsers.pdf_parser.extract_text_from_scanned_pdf")
@patch("app.parsers.pdf_parser.PdfReader")
def test_pdf_parser_preserves_native_text_when_ocr_is_used(
    mock_reader,
    mock_ocr,
    tmp_path,
):
    mock_reader.return_value.pages = [
        MagicMock(
            extract_text=lambda: "Native page content that must be preserved."
        ),
        MagicMock(extract_text=lambda: ""),
    ]
    mock_ocr.return_value = "Scanned page OTP: 482731"

    file_path = tmp_path / "mixed.pdf"
    file_path.touch()

    extracted_text = PDFParser().parse(file_path)

    assert "Native page content that must be preserved." in extracted_text
    assert "Scanned page OTP: 482731" in extracted_text


@patch("app.parsers.pdf_parser.extract_text_from_scanned_pdf")
@patch("app.parsers.pdf_parser.PdfReader")
def test_pdf_parser_ocr_failure_does_not_silently_discard_native_text(
    mock_reader,
    mock_ocr,
    tmp_path,
):
    mock_reader.return_value.pages = [
        MagicMock(
            extract_text=lambda: "Native page content that must be preserved."
        ),
        MagicMock(extract_text=lambda: ""),
    ]
    mock_ocr.side_effect = RuntimeError("OCR failed")

    file_path = tmp_path / "mixed.pdf"
    file_path.touch()

    try:
        PDFParser().parse(file_path)
    except RuntimeError:
        pass
    else:
        raise AssertionError("OCR failure should propagate")

@patch("app.parsers.pdf_parser.extract_text_from_scanned_pdf")
@patch("app.parsers.pdf_parser.PdfReader")
def test_pdf_parser_ocr_processes_only_pages_missing_native_text(
    mock_reader,
    mock_ocr,
    tmp_path,
):
    mock_reader.return_value.pages = [
        MagicMock(
            extract_text=lambda: "Native page one content."
        ),
        MagicMock(
            extract_text=lambda: ""
        ),
        MagicMock(
            extract_text=lambda: "Native page three content."
        ),
    ]

    mock_ocr.return_value = "OCR page two content."

    file_path = tmp_path / "mixed.pdf"
    file_path.touch()

    extracted_text = PDFParser().parse(file_path)

    assert extracted_text.index("Native page one content.") < (
        extracted_text.index("OCR page two content.")
    )
    assert extracted_text.index("OCR page two content.") < (
        extracted_text.index("Native page three content.")
    )

    mock_ocr.assert_called_once_with(
        file_path,
        page_numbers=[2],
    )