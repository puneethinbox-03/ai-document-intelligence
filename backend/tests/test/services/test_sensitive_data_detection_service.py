
from dataclasses import fields

import pytest

from app.services.sensitive_data_detection_service import (
    DetectionMethod,
    SensitiveDataDetectionError,
    SensitiveDataType,
    detect_sensitive_data,
)


@pytest.mark.parametrize(
    ("text", "expected_type"),
    [
        ("Password: MySecret123!", SensitiveDataType.PASSWORD),
        ("OTP: 482731", SensitiveDataType.OTP),
        ("ATM PIN: 4827", SensitiveDataType.ATM_PIN),
        ("CVV: 392", SensitiveDataType.CVV),
        ("API Key: abcdefghijklmnop1234", SensitiveDataType.API_KEY),
        (
            "Access Token: abcdefghijklmnop1234",
            SensitiveDataType.ACCESS_TOKEN,
        ),
        (
            "Recovery Code: ABCD-123456",
            SensitiveDataType.RECOVERY_CODE,
        ),
    ],
)
def test_detects_context_labelled_secrets(text, expected_type):
    result = detect_sensitive_data(text)

    assert result.contains_sensitive_data
    assert expected_type in result.detected_types

    matching = [
        finding
        for finding in result.findings
        if finding.data_type == expected_type
    ]

    assert matching
    assert all(f.method == DetectionMethod.CONTEXT for f in matching)


@pytest.mark.parametrize(
    ("text", "expected_type"),
    [
        ("Aadhaar: 2341 2341 2346", SensitiveDataType.AADHAAR),
        ("PAN: ABCDE1234F", SensitiveDataType.PAN),
        (
            "Account Number: 123456789012",
            SensitiveDataType.BANK_ACCOUNT,
        ),
        (
            "Card: 4111 1111 1111 1111",
            SensitiveDataType.PAYMENT_CARD,
        ),
        (
            "-----BEGIN RSA PRIVATE KEY-----",
            SensitiveDataType.PRIVATE_KEY,
        ),
    ],
)
def test_detects_structured_sensitive_data(text, expected_type):
    result = detect_sensitive_data(text)

    assert result.contains_sensitive_data
    assert expected_type in result.detected_types

    matching = [
        finding
        for finding in result.findings
        if finding.data_type == expected_type
    ]

    assert matching
    assert all(
        f.method == DetectionMethod.STRUCTURED_PATTERN
        for f in matching
    )


def test_finding_offsets_point_to_detected_value():
    text = "Password: MySecret123!"

    result = detect_sensitive_data(text)

    finding = next(
        f for f in result.findings
        if f.data_type == SensitiveDataType.PASSWORD
    )

    assert text[finding.start:finding.end] == "MySecret123!"


def test_detection_result_does_not_store_secret_value():
    secret = "MySecret123!"
    result = detect_sensitive_data(f"Password: {secret}")

    assert result.contains_sensitive_data

    # Findings must contain metadata and offsets, never the secret.
    for finding in result.findings:
        assert "value" not in {
            field.name for field in fields(finding)
        }
        assert secret not in repr(finding)

    assert secret not in repr(result)


def test_ordinary_unlabelled_numbers_are_not_detected():
    text = (
        "Invoice number 123456. "
        "Quantity 9876543210. "
        "Reference 123456789012345."
    )

    result = detect_sensitive_data(text)

    assert not result.contains_sensitive_data
    assert result.findings == ()


def test_ordinary_text_is_not_detected():
    result = detect_sensitive_data(
        "This document contains ordinary business information."
    )

    assert not result.contains_sensitive_data


def test_ocr_extracted_text_is_processed():
    # OCR output is supplied as ordinary extracted text.
    text = "Customer details\nATM PIN: 4827\nAccount Number: 123456789012"

    result = detect_sensitive_data(text)

    assert SensitiveDataType.ATM_PIN in result.detected_types
    assert SensitiveDataType.BANK_ACCOUNT in result.detected_types


@pytest.mark.parametrize(
    "text",
    [
        "Aadhaar: 123456789",
        "PAN: ABC123",
        "Account Number: 12345",
        "Card: 123456789012",
    ],
)
def test_rejects_obviously_incomplete_structured_values(text):
    result = detect_sensitive_data(text)

    assert not result.contains_sensitive_data


def test_invalid_input_fails_closed():
    with pytest.raises(SensitiveDataDetectionError):
        detect_sensitive_data(None)


def test_empty_text_returns_no_findings():
    result = detect_sensitive_data("")

    assert not result.contains_sensitive_data
    assert result.findings == ()


def test_findings_are_sorted_by_text_position():
    text = "OTP: 482731 and Password: MySecret123!"

    result = detect_sensitive_data(text)

    positions = [finding.start for finding in result.findings]

    assert positions == sorted(positions)

def test_rejects_aadhaar_candidate_with_invalid_checksum():
    result = detect_sensitive_data("Aadhaar: 1234 5678 9012")

    assert SensitiveDataType.AADHAAR not in result.detected_types


def test_rejects_payment_card_candidate_with_invalid_checksum():
    result = detect_sensitive_data("Card: 1234 5678 9012 3456")

    assert SensitiveDataType.PAYMENT_CARD not in result.detected_types


def test_accepts_payment_card_candidate_with_valid_luhn_checksum():
    result = detect_sensitive_data("Card: 4111 1111 1111 1111")

    assert SensitiveDataType.PAYMENT_CARD in result.detected_types

def test_private_key_finding_covers_complete_key_block():
    text = (
        "Private key:\n"
        "-----BEGIN RSA PRIVATE KEY-----\n"
        "SYNTHETIC_PRIVATE_KEY_CONTENT\n"
        "-----END RSA PRIVATE KEY-----\n"
        "Following ordinary text."
    )

    result = detect_sensitive_data(text)

    finding = next(
        f for f in result.findings
        if f.data_type == SensitiveDataType.PRIVATE_KEY
    )

    detected_text = text[finding.start:finding.end]

    assert "-----BEGIN RSA PRIVATE KEY-----" in detected_text
    assert "SYNTHETIC_PRIVATE_KEY_CONTENT" in detected_text
    assert "-----END RSA PRIVATE KEY-----" in detected_text
    assert "Following ordinary text." not in detected_text


def test_incomplete_private_key_block_is_detected_to_end_of_text():
    text = (
        "-----BEGIN RSA PRIVATE KEY-----\n"
        "SYNTHETIC_PRIVATE_KEY_CONTENT"
    )

    result = detect_sensitive_data(text)

    finding = next(
        f for f in result.findings
        if f.data_type == SensitiveDataType.PRIVATE_KEY
    )

    assert text[finding.start:finding.end] == text


@pytest.mark.parametrize(
    ("text", "expected_type", "expected_value"),
    [
        ("Password | MySecret123!", SensitiveDataType.PASSWORD, "MySecret123!"),
        ("OTP | 593821", SensitiveDataType.OTP, "593821"),
        ("ATM PIN | 4827", SensitiveDataType.ATM_PIN, "4827"),
        ("CVV | 392", SensitiveDataType.CVV, "392"),
        ("API Key | abcdefghijklmnop1234", SensitiveDataType.API_KEY, "abcdefghijklmnop1234"),
        ("Access Token | abcdefghijklmnop1234", SensitiveDataType.ACCESS_TOKEN, "abcdefghijklmnop1234"),
        ("Recovery Code | ABCD-123456", SensitiveDataType.RECOVERY_CODE, "ABCD-123456"),
    ],
)
def test_detects_table_delimited_secrets(
    text,
    expected_type,
    expected_value,
):
    result = detect_sensitive_data(text)

    finding = next(
        finding
        for finding in result.findings
        if finding.data_type == expected_type
    )

    assert text[finding.start:finding.end] == expected_value
