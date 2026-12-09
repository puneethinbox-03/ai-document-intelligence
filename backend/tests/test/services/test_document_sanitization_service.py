
from unittest.mock import patch

import pytest

from app.services.sensitive_data_detection_service import (
    SensitiveDataType,
)
from app.services.document_sanitization_service import (
    DocumentSanitizationError,
    sanitize_document_text,
)


def test_sanitizes_password():
    text = "Username: puneeth. Password: MySecret123!"

    result = sanitize_document_text(text)

    assert "MySecret123!" not in result.sanitized_text
    assert "[REDACTED_PASSWORD]" in result.sanitized_text
    assert "Username: puneeth." in result.sanitized_text


def test_sanitizes_personal_identifiers():
    text = (
        "PAN: ABCDE1234F. "
        "Aadhaar: 2341 2341 2346."
    )

    result = sanitize_document_text(text)

    assert "ABCDE1234F" not in result.sanitized_text
    assert "2341 2341 2346" not in result.sanitized_text
    assert "ABCDE****F" in result.sanitized_text
    assert "XXXX XXXX 2346" in result.sanitized_text


def test_sanitizes_mixed_sensitive_data():
    text = (
        "Password: MySecret123! "
        "PAN: ABCDE1234F "
        "Account Number: 123456789012 "
        "Invoice: INV-2026-1042"
    )

    result = sanitize_document_text(text)

    assert "MySecret123!" not in result.sanitized_text
    assert "ABCDE1234F" not in result.sanitized_text
    assert "123456789012" not in result.sanitized_text

    assert "[REDACTED_PASSWORD]" in result.sanitized_text
    assert "ABCDE****F" in result.sanitized_text
    assert "XXXXXXXX9012" in result.sanitized_text
    assert "INV-2026-1042" in result.sanitized_text


def test_preserves_ordinary_document_text():
    text = (
        "Annual Report 2026\n"
        "Revenue: 500000\n"
        "Employees: 125\n"
        "Location: Bengaluru"
    )

    result = sanitize_document_text(text)

    assert result.sanitized_text == text
    assert result.detected_count == 0
    assert result.detected_types == ()


def test_returns_detected_types_without_secret_values():
    result = sanitize_document_text(
        "Password: MySecret123! PAN: ABCDE1234F"
    )

    assert SensitiveDataType.PASSWORD in result.detected_types
    assert SensitiveDataType.PAN in result.detected_types

    assert not hasattr(result, "original_text")
    assert not hasattr(result, "findings")


def test_detected_count_matches_masked_findings():
    result = sanitize_document_text(
        "Password: MySecret123! PAN: ABCDE1234F"
    )

    assert result.detected_count == 2


def test_uses_expected_policy_version():
    result = sanitize_document_text(
        "Password: MySecret123!"
    )

    assert result.policy_version == "1.0"


def test_empty_document_is_sanitized():
    result = sanitize_document_text("")

    assert result.sanitized_text == ""
    assert result.detected_count == 0


def test_invalid_input_fails_closed():
    with pytest.raises(DocumentSanitizationError):
        sanitize_document_text(None)


def test_detection_failure_stops_sanitization():
    with patch(
        "app.services.document_sanitization_service.detect_sensitive_data",
        side_effect=RuntimeError("synthetic failure"),
    ):
        with pytest.raises(DocumentSanitizationError):
            sanitize_document_text("Password: MySecret123!")


def test_classification_failure_stops_sanitization():
    with patch(
        "app.services.document_sanitization_service.classify_sensitive_data",
        side_effect=RuntimeError("synthetic failure"),
    ):
        with pytest.raises(DocumentSanitizationError):
            sanitize_document_text("Password: MySecret123!")


def test_masking_failure_stops_sanitization():
    with patch(
        "app.services.document_sanitization_service.mask_sensitive_data",
        side_effect=RuntimeError("synthetic failure"),
    ):
        with pytest.raises(DocumentSanitizationError):
            sanitize_document_text("Password: MySecret123!")


def test_safe_error_does_not_expose_original_secret():
    secret = "HighlySensitivePassword123!"

    with patch(
        "app.services.document_sanitization_service.detect_sensitive_data",
        side_effect=RuntimeError(secret),
    ):
        with pytest.raises(DocumentSanitizationError) as exc_info:
            sanitize_document_text(f"Password: {secret}")

    assert secret not in str(exc_info.value)


def test_result_contains_only_sanitized_content():
    result = sanitize_document_text(
        "Password: MySecret123!"
    )

    assert "MySecret123!" not in result.sanitized_text
    assert "[REDACTED_PASSWORD]" in result.sanitized_text


def test_duplicate_detected_types_are_reported_once():
    result = sanitize_document_text(
        "Password: FirstSecret! Password: SecondSecret!"
    )

    assert result.detected_types.count(
        SensitiveDataType.PASSWORD
    ) == 1

    assert result.detected_count == 2
