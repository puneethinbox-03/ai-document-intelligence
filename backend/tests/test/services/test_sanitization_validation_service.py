
import hashlib
from unittest.mock import patch

import pytest

from app.services.document_sanitization_service import (
    sanitize_document_text,
)
from app.services.sanitization_validation_service import (
    SanitizationValidationError,
    validate_sanitized_content,
)


def validate(text):
    return validate_sanitized_content(text, "1.0")


def test_accepts_clean_sanitized_document():
    result = validate(
        "Annual Report 2026. Revenue: 500000."
    )

    assert result.is_valid is True
    assert result.detected_count == 0
    assert result.detected_types == ()


def test_accepts_output_from_sanitization_service():
    sanitized = sanitize_document_text(
        "Password: MySecret123! PAN: ABCDE1234F"
    )

    result = validate_sanitized_content(
        sanitized.sanitized_text,
        sanitized.policy_version,
    )

    assert result.is_valid is True
    assert result.detected_count == 0


def test_rejects_remaining_password():
    result = validate(
        "Password: MySecret123!"
    )

    assert result.is_valid is False
    assert result.detected_count > 0


def test_rejects_remaining_api_key():
    result = validate(
        "API Key: abcdefghijklmnop1234"
    )

    assert result.is_valid is False


def test_rejects_remaining_personal_identifier():
    result = validate(
        "PAN: ABCDE1234F"
    )

    assert result.is_valid is False


def test_rejects_remaining_private_key():
    text = (
        "-----BEGIN RSA PRIVATE KEY-----\n"
        "SYNTHETIC_PRIVATE_KEY_CONTENT\n"
        "-----END RSA PRIVATE KEY-----"
    )

    result = validate(text)

    assert result.is_valid is False


def test_returns_content_sha256():
    text = "Ordinary document content."

    result = validate(text)

    expected_hash = hashlib.sha256(
        text.encode("utf-8")
    ).hexdigest()

    assert result.content_sha256 == expected_hash


def test_returns_expected_policy_version():
    result = validate("Ordinary text.")

    assert result.policy_version == "1.0"


def test_empty_content_is_valid():
    result = validate("")

    assert result.is_valid is True
    assert result.detected_count == 0


def test_invalid_content_fails_closed():
    with pytest.raises(SanitizationValidationError):
        validate(None)


def test_missing_policy_version_fails_closed():
    with pytest.raises(SanitizationValidationError):
        validate_sanitized_content("Ordinary text.", "")


def test_unsupported_policy_version_fails_closed():
    with pytest.raises(SanitizationValidationError):
        validate_sanitized_content("Ordinary text.", "999.0")


def test_detection_failure_fails_closed():
    with patch(
        "app.services.sanitization_validation_service.detect_sensitive_data",
        side_effect=RuntimeError("synthetic failure"),
    ):
        with pytest.raises(SanitizationValidationError):
            validate("Ordinary text.")


def test_validation_error_does_not_expose_document_content():
    secret = "MyHighlyConfidentialSecret123!"

    with patch(
        "app.services.sanitization_validation_service.detect_sensitive_data",
        side_effect=RuntimeError(secret),
    ):
        with pytest.raises(SanitizationValidationError) as exc_info:
            validate(f"Password: {secret}")

    assert secret not in str(exc_info.value)


def test_validation_result_does_not_contain_original_document():
    text = "Ordinary document content."

    result = validate(text)

    assert not hasattr(result, "original_text")
    assert not hasattr(result, "sanitized_text")
    assert not hasattr(result, "findings")
