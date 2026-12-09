
from dataclasses import replace

import pytest

from app.services.sensitive_data_detection_service import (
    SensitiveDataDetectionResult,
    SensitiveDataType,
    detect_sensitive_data,
)
from app.services.sensitive_data_classification_service import (
    SensitiveDataClassificationResult,
    classify_sensitive_data,
)
from app.services.sensitive_data_masking_service import (
    SensitiveDataMaskingError,
    mask_sensitive_data,
)


def sanitize(text: str):
    detection = detect_sensitive_data(text)
    classification = classify_sensitive_data(detection)
    return mask_sensitive_data(text, classification)


@pytest.mark.parametrize(
    ("text", "secret", "placeholder"),
    [
        ("Password: MySecret123!", "MySecret123!", "[REDACTED_PASSWORD]"),
        ("OTP: 482731", "482731", "[REDACTED_OTP]"),
        ("ATM PIN: 4827", "4827", "[REDACTED_ATM_PIN]"),
        ("CVV: 392", "392", "[REDACTED_CVV]"),
        (
            "API Key: abcdefghijklmnop1234",
            "abcdefghijklmnop1234",
            "[REDACTED_API_KEY]",
        ),
        (
            "Access Token: abcdefghijklmnop1234",
            "abcdefghijklmnop1234",
            "[REDACTED_ACCESS_TOKEN]",
        ),
        (
            "Recovery Code: ABCD-123456",
            "ABCD-123456",
            "[REDACTED_RECOVERY_CODE]",
        ),
    ],
)
def test_completely_redacts_authentication_secrets(
    text,
    secret,
    placeholder,
):
    result = sanitize(text)

    assert secret not in result.sanitized_text
    assert placeholder in result.sanitized_text
    assert result.masked_count == 1


def test_completely_redacts_private_key_block():
    text = (
        "Private key:\n"
        "-----BEGIN RSA PRIVATE KEY-----\n"
        "SYNTHETIC_PRIVATE_KEY_CONTENT\n"
        "-----END RSA PRIVATE KEY-----\n"
        "Document continues here."
    )

    result = sanitize(text)

    assert "SYNTHETIC_PRIVATE_KEY_CONTENT" not in result.sanitized_text
    assert "-----BEGIN RSA PRIVATE KEY-----" not in result.sanitized_text
    assert "[REDACTED_PRIVATE_KEY]" in result.sanitized_text
    assert "Document continues here." in result.sanitized_text


@pytest.mark.parametrize(
    ("text", "original", "expected"),
    [
        (
            "PAN: ABCDE1234F",
            "ABCDE1234F",
            "ABCDE****F",
        ),
        (
            "Aadhaar: 2341 2341 2346",
            "2341 2341 2346",
            "XXXX XXXX 2346",
        ),
        (
            "Account Number: 123456789012",
            "123456789012",
            "XXXXXXXX9012",
        ),
        (
            "Card: 4111 1111 1111 1111",
            "4111 1111 1111 1111",
            "XXXX XXXX XXXX 1111",
        ),
    ],
)
def test_partially_masks_personal_identifiers(
    text,
    original,
    expected,
):
    result = sanitize(text)

    assert original not in result.sanitized_text
    assert expected in result.sanitized_text
    assert result.masked_count == 1


def test_preserves_ordinary_text():
    text = (
        "Invoice number: INV-2026-1042. "
        "Total quantity: 25 units. "
        "Delivery date: 30 November 2026."
    )

    result = sanitize(text)

    assert result.sanitized_text == text
    assert result.masked_count == 0


def test_preserves_text_around_sensitive_values():
    text = "Hello. Password: MySecret123! Thank you."

    result = sanitize(text)

    assert result.sanitized_text.startswith("Hello.")
    assert result.sanitized_text.endswith("Thank you.")
    assert "MySecret123!" not in result.sanitized_text


def test_masks_multiple_findings_without_offset_corruption():
    text = "Password: MySecret123! PAN: ABCDE1234F"

    result = sanitize(text)

    assert "MySecret123!" not in result.sanitized_text
    assert "ABCDE1234F" not in result.sanitized_text
    assert "[REDACTED_PASSWORD]" in result.sanitized_text
    assert "ABCDE****F" in result.sanitized_text
    assert result.masked_count == 2


def test_empty_text_is_preserved():
    result = sanitize("")

    assert result.sanitized_text == ""
    assert result.masked_count == 0


def test_masking_preserves_policy_version():
    result = sanitize("Password: MySecret123!")

    assert result.policy_version == "1.0"


def test_invalid_text_fails_closed():
    classification = classify_sensitive_data(
        detect_sensitive_data("Password: MySecret123!")
    )

    with pytest.raises(SensitiveDataMaskingError):
        mask_sensitive_data(None, classification)


def test_invalid_classification_fails_closed():
    with pytest.raises(SensitiveDataMaskingError):
        mask_sensitive_data("Ordinary text", None)


def test_out_of_range_offsets_fail_closed():
    classification = classify_sensitive_data(
        detect_sensitive_data("Password: MySecret123!")
    )

    invalid_finding = replace(
        classification.classifications[0],
        end=10_000,
    )

    invalid_result = SensitiveDataClassificationResult(
        classifications=(invalid_finding,),
        policy_version=classification.policy_version,
    )

    with pytest.raises(SensitiveDataMaskingError):
        mask_sensitive_data("Password: MySecret123!", invalid_result)


def test_overlapping_findings_fail_closed():
    classification = classify_sensitive_data(
        detect_sensitive_data("Password: MySecret123!")
    )

    finding = classification.classifications[0]

    overlapping_finding = replace(
        finding,
        start=finding.start + 2,
        end=finding.end,
    )

    invalid_result = SensitiveDataClassificationResult(
        classifications=(finding, overlapping_finding),
        policy_version=classification.policy_version,
    )

    with pytest.raises(SensitiveDataMaskingError):
        mask_sensitive_data("Password: MySecret123!", invalid_result)
