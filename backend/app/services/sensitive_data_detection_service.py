
"""Context-aware sensitive data detection for extracted documents.

This module detects potential secrets without retaining their values.
It does not modify, mask, or sanitize document content.

Structured identifier checksums improve detection accuracy but do not
prove that an identifier was officially issued or belongs to a person.
"""

from dataclasses import dataclass
from enum import Enum
import re


class SensitiveDataDetectionError(Exception):
    """Safe exception raised when sensitive-data detection fails."""


class SensitiveDataType(str, Enum):
    PASSWORD = "password"
    OTP = "otp"
    ATM_PIN = "atm_pin"
    CVV = "cvv"
    API_KEY = "api_key"
    ACCESS_TOKEN = "access_token"
    RECOVERY_CODE = "recovery_code"
    PRIVATE_KEY = "private_key"
    BANK_ACCOUNT = "bank_account"
    PAYMENT_CARD = "payment_card"
    AADHAAR = "aadhaar"
    PAN = "pan"


class DetectionMethod(str, Enum):
    CONTEXT = "context"
    STRUCTURED_PATTERN = "structured_pattern"


@dataclass(frozen=True)
class SensitiveDataFinding:
    """Metadata about a finding; never contains the secret value."""

    data_type: SensitiveDataType
    method: DetectionMethod
    start: int
    end: int
    confidence: float


@dataclass(frozen=True)
class SensitiveDataDetectionResult:
    """Safe summary of sensitive-data detection."""

    findings: tuple[SensitiveDataFinding, ...]

    @property
    def contains_sensitive_data(self) -> bool:
        return bool(self.findings)

    @property
    def detected_types(self) -> frozenset[SensitiveDataType]:
        return frozenset(f.data_type for f in self.findings)


# Context labels are deliberately explicit. A number by itself
# must not automatically be treated as a secret.
_CONTEXT_PATTERNS: tuple[
    tuple[SensitiveDataType, re.Pattern[str]], ...
] = (
    (
        SensitiveDataType.PASSWORD,
        re.compile(
            r"\b(?:password|passwd|passcode)\b"
            r"\s*(?:is|:|=|\|)\s*"
            r"([^\s,;]{4,})",
            re.IGNORECASE,
        ),
    ),
    (
        SensitiveDataType.OTP,
        re.compile(
            r"\b(?:otp|one[- ]time password|verification code)\b"
            r"\s*(?:is|:|=|\|)\s*(\d{4,8})\b",
            re.IGNORECASE,
        ),
    ),
    (
        SensitiveDataType.ATM_PIN,
        re.compile(
            r"\b(?:atm\s*pin|debit\s*card\s*pin|pin)\b"
            r"\s*(?:is|:|=|\|)\s*(\d{4,6})\b",
            re.IGNORECASE,
        ),
    ),
    (
        SensitiveDataType.CVV,
        re.compile(
            r"\b(?:cvv|cvc|card verification value)\b"
            r"\s*(?:is|:|=|\|)\s*(\d{3,4})\b",
            re.IGNORECASE,
        ),
    ),
    (
        SensitiveDataType.API_KEY,
        re.compile(
            r"\b(?:api[_ -]?key|secret[_ -]?key)\b"
            r"\s*(?:is|:|=|\|)\s*"
            r"([A-Za-z0-9_\-]{12,})",
            re.IGNORECASE,
        ),
    ),
    (
        SensitiveDataType.ACCESS_TOKEN,
        re.compile(
            r"\b(?:access[_ -]?token|auth[_ -]?token)\b"
            r"\s*(?:is|:|=|\|)\s*"
            r"([A-Za-z0-9_.\-]{12,})",
            re.IGNORECASE,
        ),
    ),
    (
        SensitiveDataType.RECOVERY_CODE,
        re.compile(
            r"\b(?:recovery code|backup code)\b"
            r"\s*(?:is|:|=|\|)\s*"
            r"([A-Za-z0-9\-]{6,})",
            re.IGNORECASE,
        ),
    ),
)


# Structured identifier candidates.
_STRUCTURED_PATTERNS: tuple[
    tuple[SensitiveDataType, re.Pattern[str]], ...
] = (
    (
        SensitiveDataType.AADHAAR,
        re.compile(
            r"(?<!\d)\d{4}\s\d{4}\s\d{4}(?!\d)"
        ),
    ),
    (
        SensitiveDataType.PAN,
        re.compile(
            r"\b[A-Z]{5}\d{4}[A-Z]\b"
        ),
    ),
    (
        SensitiveDataType.BANK_ACCOUNT,
        re.compile(
            r"\b(?:account number|bank account|account no\.?)"
            r"\s*(?:is|:|=|\|)\s*(\d{9,18})\b",
            re.IGNORECASE,
        ),
    ),
    (
        SensitiveDataType.PAYMENT_CARD,
        re.compile(
            r"(?<!\d)(?:\d[ -]?){13,18}\d(?!\d)"
        ),
    ),
    (
        SensitiveDataType.PRIVATE_KEY,
        re.compile(
            r"-----BEGIN ((?:RSA |EC |OPENSSH )?PRIVATE KEY)-----"
            r"[\s\S]*?(?:-----END \1-----|\Z)"
        ),
    ),
)


def _passes_luhn(number: str) -> bool:
    """Validate a payment-card candidate using the Luhn checksum."""

    digits = [
        int(char)
        for char in number
        if char.isdigit()
    ]

    if not 13 <= len(digits) <= 19:
        return False

    checksum = 0

    for index, digit in enumerate(reversed(digits)):
        if index % 2 == 1:
            digit *= 2

            if digit > 9:
                digit -= 9

        checksum += digit

    return checksum % 10 == 0


# Verhoeff multiplication table.
_VERHOEFF_D = (
    (0, 1, 2, 3, 4, 5, 6, 7, 8, 9),
    (1, 2, 3, 4, 0, 6, 7, 8, 9, 5),
    (2, 3, 4, 0, 1, 7, 8, 9, 5, 6),
    (3, 4, 0, 1, 2, 8, 9, 5, 6, 7),
    (4, 0, 1, 2, 3, 9, 5, 6, 7, 8),
    (5, 9, 8, 7, 6, 0, 4, 3, 2, 1),
    (6, 5, 9, 8, 7, 1, 0, 4, 3, 2),
    (7, 6, 5, 9, 8, 2, 1, 0, 4, 3),
    (8, 7, 6, 5, 9, 3, 2, 1, 0, 4),
    (9, 8, 7, 6, 5, 4, 3, 2, 1, 0),
)


# Verhoeff permutation table.
_VERHOEFF_P = (
    (0, 1, 2, 3, 4, 5, 6, 7, 8, 9),
    (1, 5, 7, 6, 2, 8, 3, 0, 9, 4),
    (5, 8, 0, 3, 7, 9, 6, 1, 4, 2),
    (8, 9, 1, 6, 0, 4, 3, 5, 2, 7),
    (9, 4, 5, 3, 1, 2, 6, 8, 7, 0),
    (4, 2, 8, 6, 5, 7, 3, 9, 0, 1),
    (2, 7, 9, 3, 8, 0, 6, 4, 1, 5),
    (7, 0, 4, 6, 9, 1, 3, 2, 5, 8),
)


def _passes_verhoeff(number: str) -> bool:
    """Validate a 12-digit Aadhaar candidate using Verhoeff."""

    digits = [
        int(char)
        for char in number
        if char.isdigit()
    ]

    if len(digits) != 12:
        return False

    checksum = 0

    for index, digit in enumerate(reversed(digits)):
        checksum = _VERHOEFF_D[
            checksum
        ][_VERHOEFF_P[index % 8][digit]]

    return checksum == 0


def detect_sensitive_data(
    text: str,
) -> SensitiveDataDetectionResult:
    """Detect potential sensitive data in extracted document text.

    The original text is examined in memory only. Findings contain
    offsets and metadata, never matched secret values.
    """

    if not isinstance(text, str):
        raise SensitiveDataDetectionError(
            "Sensitive-data detection received invalid input."
        )

    try:
        findings: list[SensitiveDataFinding] = []

        # ----------------------------------------------------
        # 1. Context-aware detection
        # ----------------------------------------------------

        for data_type, pattern in _CONTEXT_PATTERNS:
            for match in pattern.finditer(text):
                value_start, value_end = match.span(1)

                findings.append(
                    SensitiveDataFinding(
                        data_type=data_type,
                        method=DetectionMethod.CONTEXT,
                        start=value_start,
                        end=value_end,
                        confidence=0.95,
                    )
                )

        # ----------------------------------------------------
        # 2. Structured identifier detection
        # ----------------------------------------------------

        for data_type, pattern in _STRUCTURED_PATTERNS:
            for match in pattern.finditer(text):

                # For labelled bank account numbers, return only
                # the number's offsets, not the descriptive label.
                if data_type == SensitiveDataType.BANK_ACCOUNT:
                    start, end = match.span(1)
                else:
                    start, end = match.span()

                candidate = text[start:end]

                # Aadhaar candidate:
                # - exactly 12 digits in the matched format
                # - cannot start with 0 or 1
                # - must pass Verhoeff checksum
                if data_type == SensitiveDataType.AADHAAR:
                    if (
                        candidate[0] in "01"
                        or not _passes_verhoeff(candidate)
                    ):
                        continue

                # Payment card candidate must pass Luhn.
                if data_type == SensitiveDataType.PAYMENT_CARD:
                    if not _passes_luhn(candidate):
                        continue

                findings.append(
                    SensitiveDataFinding(
                        data_type=data_type,
                        method=DetectionMethod.STRUCTURED_PATTERN,
                        start=start,
                        end=end,
                        confidence=0.95,
                    )
                )

        # ----------------------------------------------------
        # 3. Remove duplicate findings
        # ----------------------------------------------------

        unique_findings = {
            (
                finding.data_type,
                finding.start,
                finding.end,
            ): finding
            for finding in findings
        }

        # ----------------------------------------------------
        # 4. Sort findings by their text positions
        # ----------------------------------------------------

        ordered_findings = tuple(
            sorted(
                unique_findings.values(),
                key=lambda finding: (
                    finding.start,
                    finding.end,
                    finding.data_type.value,
                ),
            )
        )

        return SensitiveDataDetectionResult(
            findings=ordered_findings
        )

    except SensitiveDataDetectionError:
        raise

    except Exception:
        # Never expose document content or secret values in errors.
        raise SensitiveDataDetectionError(
            "Sensitive-data detection could not be completed."
        ) from None
