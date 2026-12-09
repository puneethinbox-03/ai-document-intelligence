
from dataclasses import replace

import pytest

from app.services.sensitive_data_detection_service import (
    SensitiveDataDetectionResult,
    SensitiveDataType,
    detect_sensitive_data,
)

from app.services.sensitive_data_classification_service import (
    SANITIZATION_POLICY_VERSION,
    SensitiveDataCategory,
    SensitiveDataClassificationError,
    classify_sensitive_data,
)


@pytest.mark.parametrize(
    "text",
    [
        "Password: MySecret123!",
        "OTP: 482731",
        "ATM PIN: 4827",
        "CVV: 392",
        "API Key: abcdefghijklmnop1234",
        "Access Token: abcdefghijklmnop1234",
        "Recovery Code: ABCD-123456",
        (
            "-----BEGIN RSA PRIVATE KEY-----\n"
            "SYNTHETIC_KEY_CONTENT\n"
            "-----END RSA PRIVATE KEY-----"
        ),
    ],
)
def test_classifies_authentication_secrets_as_category_a(text):
    result = classify_sensitive_data(
        detect_sensitive_data(text)
    )

    assert result.contains_category_a
    assert not result.contains_category_b

    assert all(
        item.category
        == SensitiveDataCategory.PROHIBITED_AUTHENTICATION_SECRET
        for item in result.classifications
    )


@pytest.mark.parametrize(
    "text",
    [
        "Aadhaar: 2341 2341 2346",
        "PAN: ABCDE1234F",
        "Account Number: 123456789012",
        "Card: 4111 1111 1111 1111",
    ],
)
def test_classifies_personal_identifiers_as_category_b(text):
    result = classify_sensitive_data(
        detect_sensitive_data(text)
    )

    assert result.contains_category_b
    assert not result.contains_category_a

    assert all(
        item.category
        == SensitiveDataCategory.FINANCIAL_PERSONAL_IDENTIFIER
        for item in result.classifications
    )


def test_classifies_mixed_findings_correctly():
    text = (
        "Password: MySecret123! "
        "PAN: ABCDE1234F"
    )

    result = classify_sensitive_data(
        detect_sensitive_data(text)
    )

    categories = {
        item.data_type: item.category
        for item in result.classifications
    }

    assert (
        categories[SensitiveDataType.PASSWORD]
        == SensitiveDataCategory.PROHIBITED_AUTHENTICATION_SECRET
    )

    assert (
        categories[SensitiveDataType.PAN]
        == SensitiveDataCategory.FINANCIAL_PERSONAL_IDENTIFIER
    )


def test_classification_preserves_finding_offsets():
    text = "Password: MySecret123!"

    detection = detect_sensitive_data(text)
    classification = classify_sensitive_data(detection)

    original = detection.findings[0]
    classified = classification.classifications[0]

    assert classified.start == original.start
    assert classified.end == original.end
    assert classified.confidence == original.confidence


def test_classification_result_uses_policy_version():
    result = classify_sensitive_data(
        detect_sensitive_data("Password: MySecret123!")
    )

    assert result.policy_version == SANITIZATION_POLICY_VERSION


def test_empty_detection_result_returns_empty_classification():
    result = classify_sensitive_data(
        SensitiveDataDetectionResult(findings=())
    )

    assert result.classifications == ()
    assert not result.contains_category_a
    assert not result.contains_category_b


def test_invalid_detection_result_fails_closed():
    with pytest.raises(SensitiveDataClassificationError):
        classify_sensitive_data(None)


def test_invalid_offsets_fail_closed():
    detection = detect_sensitive_data("Password: MySecret123!")

    invalid_finding = replace(
        detection.findings[0],
        start=-1,
    )

    invalid_result = SensitiveDataDetectionResult(
        findings=(invalid_finding,)
    )

    with pytest.raises(SensitiveDataClassificationError):
        classify_sensitive_data(invalid_result)


def test_invalid_confidence_fails_closed():
    detection = detect_sensitive_data("Password: MySecret123!")

    invalid_finding = replace(
        detection.findings[0],
        confidence=1.5,
    )

    invalid_result = SensitiveDataDetectionResult(
        findings=(invalid_finding,)
    )

    with pytest.raises(SensitiveDataClassificationError):
        classify_sensitive_data(invalid_result)
