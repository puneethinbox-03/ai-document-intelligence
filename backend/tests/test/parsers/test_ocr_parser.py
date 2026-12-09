
from unittest.mock import patch

import pytest

from app.parsers.ocr_parser import OCRParser
from app.parsers.ocr.ocr_service import OCRProcessingError


@patch("app.parsers.ocr_parser.extract_text_from_image")
def test_ocr_parser_returns_extracted_text_unchanged(
    mock_extract,
    tmp_path,
):
    mock_extract.return_value = (
        "Customer document\n"
        "Password: MySecret123!\n"
        "OTP: 482731"
    )

    file_path = tmp_path / "document.png"
    file_path.touch()

    extracted_text = OCRParser().parse(file_path)

    assert extracted_text == mock_extract.return_value
    assert "Password: MySecret123!" in extracted_text
    assert "OTP: 482731" in extracted_text

    mock_extract.assert_called_once_with(file_path)


@patch("app.parsers.ocr_parser.extract_text_from_image")
def test_ocr_parser_propagates_ocr_failure(
    mock_extract,
    tmp_path,
):
    mock_extract.side_effect = OCRProcessingError(
        "Image OCR processing failed."
    )

    file_path = tmp_path / "document.png"
    file_path.touch()

    with pytest.raises(OCRProcessingError):
        OCRParser().parse(file_path)

    mock_extract.assert_called_once_with(file_path)
