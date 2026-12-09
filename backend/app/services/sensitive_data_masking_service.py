
"""Secure masking of classified sensitive document content."""

from dataclasses import dataclass
import re

from app.services.sensitive_data_classification_service import (
    SensitiveDataCategory,
    SensitiveDataClassificationResult,
)
from app.services.sensitive_data_detection_service import SensitiveDataType


class SensitiveDataMaskingError(Exception):
    """Safe exception raised when sensitive-data masking fails."""


@dataclass(frozen=True)
class SensitiveDataMaskingResult:
    """Sanitized text and masking metadata."""

    sanitized_text: str
    masked_count: int
    policy_version: str


_CATEGORY_A_PLACEHOLDERS = {
    SensitiveDataType.PASSWORD: "[REDACTED_PASSWORD]",
    SensitiveDataType.OTP: "[REDACTED_OTP]",
    SensitiveDataType.ATM_PIN: "[REDACTED_ATM_PIN]",
    SensitiveDataType.CVV: "[REDACTED_CVV]",
    SensitiveDataType.API_KEY: "[REDACTED_API_KEY]",
    SensitiveDataType.ACCESS_TOKEN: "[REDACTED_ACCESS_TOKEN]",
    SensitiveDataType.RECOVERY_CODE: "[REDACTED_RECOVERY_CODE]",
    SensitiveDataType.PRIVATE_KEY: "[REDACTED_PRIVATE_KEY]",
}


# Remove the associated label when completely redacting Category A secrets.
_CATEGORY_A_LABEL_PATTERNS = {
    SensitiveDataType.PASSWORD: re.compile(
        r"\b(?:password|passwd|passcode)\b\s*(?:is|:|=)\s*$",
        re.IGNORECASE,
    ),
    SensitiveDataType.OTP: re.compile(
        r"\b(?:otp|one[- ]time password|verification code)\b"
        r"\s*(?:is|:|=)\s*$",
        re.IGNORECASE,
    ),
    SensitiveDataType.ATM_PIN: re.compile(
        r"\b(?:atm\s*pin|debit\s*card\s*pin|pin)\b"
        r"\s*(?:is|:|=)\s*$",
        re.IGNORECASE,
    ),
    SensitiveDataType.CVV: re.compile(
        r"\b(?:cvv|cvc|card verification value)\b"
        r"\s*(?:is|:|=)\s*$",
        re.IGNORECASE,
    ),
    SensitiveDataType.API_KEY: re.compile(
        r"\b(?:api[_ -]?key|secret[_ -]?key)\b"
        r"\s*(?:is|:|=)\s*$",
        re.IGNORECASE,
    ),
    SensitiveDataType.ACCESS_TOKEN: re.compile(
        r"\b(?:access[_ -]?token|auth[_ -]?token)\b"
        r"\s*(?:is|:|=)\s*$",
        re.IGNORECASE,
    ),
    SensitiveDataType.RECOVERY_CODE: re.compile(
        r"\b(?:recovery code|backup code)\b"
        r"\s*(?:is|:|=)\s*$",
        re.IGNORECASE,
    ),
    SensitiveDataType.PRIVATE_KEY: re.compile(
        r"\bprivate\s+key\b\s*(?:is|:|=)\s*$",
        re.IGNORECASE,
    ),
}


def _category_a_replacement_start(
    original_text: str,
    finding,
) -> int:
    """Include an immediately preceding authentication-secret label."""

    pattern = _CATEGORY_A_LABEL_PATTERNS[finding.data_type]

    prefix = original_text[:finding.start]
    match = pattern.search(prefix)

    if match is None:
        return finding.start

    return match.start()


def _mask_digits(value: str, visible_digits: int = 4) -> str:
    """Preserve only the final digits of an identifier."""

    digit_positions = [
        index
        for index, character in enumerate(value)
        if character.isdigit()
    ]

    digits_to_mask = max(0, len(digit_positions) - visible_digits)

    characters = list(value)

    for index in digit_positions[:digits_to_mask]:
        characters[index] = "X"

    return "".join(characters)


def _mask_pan(value: str) -> str:
    """Preserve the first five and final character of a PAN."""

    compact = re.sub(r"\s+", "", value)

    if len(compact) != 10:
        raise SensitiveDataMaskingError(
            "Sensitive-data masking encountered an invalid PAN."
        )

    return compact[:5] + "****" + compact[-1]


def _mask_identifier(
    data_type: SensitiveDataType,
    value: str,
) -> str:
    """Apply the masking policy for a personal or financial identifier."""

    if data_type == SensitiveDataType.PAN:
        return _mask_pan(value)

    if data_type == SensitiveDataType.AADHAAR:
        return _mask_digits(value, visible_digits=4)

    if data_type in {
        SensitiveDataType.BANK_ACCOUNT,
        SensitiveDataType.PAYMENT_CARD,
    }:
        return _mask_digits(value, visible_digits=4)

    raise SensitiveDataMaskingError(
        "Sensitive-data masking encountered an unsupported identifier."
    )


def mask_sensitive_data(
    original_text: str,
    classification_result: SensitiveDataClassificationResult,
) -> SensitiveDataMaskingResult:
    """Mask every classified finding without exposing original secret values."""

    if not isinstance(original_text, str):
        raise SensitiveDataMaskingError(
            "Sensitive-data masking received invalid text."
        )

    if not isinstance(
        classification_result,
        SensitiveDataClassificationResult,
    ):
        raise SensitiveDataMaskingError(
            "Sensitive-data masking received invalid classification."
        )

    try:
        findings = list(classification_result.classifications)

        # Validate every finding before modifying any content.
        for finding in findings:
            if (
                not isinstance(finding.start, int)
                or isinstance(finding.start, bool)
                or not isinstance(finding.end, int)
                or isinstance(finding.end, bool)
                or finding.start < 0
                or finding.end <= finding.start
                or finding.end > len(original_text)
            ):
                raise SensitiveDataMaskingError(
                    "Sensitive-data masking encountered invalid offsets."
                )

            if not isinstance(finding.data_type, SensitiveDataType):
                raise SensitiveDataMaskingError(
                    "Sensitive-data masking encountered an invalid type."
                )

            if finding.category not in {
                SensitiveDataCategory.PROHIBITED_AUTHENTICATION_SECRET,
                SensitiveDataCategory.FINANCIAL_PERSONAL_IDENTIFIER,
            }:
                raise SensitiveDataMaskingError(
                    "Sensitive-data masking encountered an unsupported category."
                )

            if (
                finding.category
                == SensitiveDataCategory.PROHIBITED_AUTHENTICATION_SECRET
                and finding.data_type not in _CATEGORY_A_PLACEHOLDERS
            ):
                raise SensitiveDataMaskingError(
                    "Sensitive-data masking encountered an unsupported secret."
                )

        # Check overlaps before applying replacements.
        ordered = sorted(
            findings,
            key=lambda item: (item.start, item.end),
        )

        for previous, current in zip(ordered, ordered[1:]):
            if current.start < previous.end:
                raise SensitiveDataMaskingError(
                    "Sensitive-data masking encountered overlapping findings."
                )

        # Apply replacements from right to left to preserve original offsets.
        sanitized_text = original_text

        for finding in sorted(
            findings,
            key=lambda item: item.start,
            reverse=True,
        ):
            original_value = original_text[
                finding.start:finding.end
            ]

            if (
                finding.category
                == SensitiveDataCategory.PROHIBITED_AUTHENTICATION_SECRET
            ):
                replacement = _CATEGORY_A_PLACEHOLDERS[
                    finding.data_type
                ]

                replacement_start = _category_a_replacement_start(
                    original_text,
                    finding,
                )

            else:
                replacement = _mask_identifier(
                    finding.data_type,
                    original_value,
                )
                replacement_start = finding.start

            sanitized_text = (
                sanitized_text[:replacement_start]
                + replacement
                + sanitized_text[finding.end:]
            )

        return SensitiveDataMaskingResult(
            sanitized_text=sanitized_text,
            masked_count=len(findings),
            policy_version=classification_result.policy_version,
        )

    except SensitiveDataMaskingError:
        raise

    except Exception:
        raise SensitiveDataMaskingError(
            "Sensitive-data masking could not be completed."
        ) from None
