
"""Policy-based classification of detected sensitive data.

This service classifies detection metadata only.
It never receives or stores the original secret values.
"""

from dataclasses import dataclass
from enum import Enum
import math

from app.services.sensitive_data_detection_service import (
    SensitiveDataDetectionResult,
    SensitiveDataType,
)


SANITIZATION_POLICY_VERSION = "1.0"


class SensitiveDataClassificationError(Exception):
    """Safe exception raised when classification fails."""


class SensitiveDataCategory(str, Enum):
    PROHIBITED_AUTHENTICATION_SECRET = "category_a"
    FINANCIAL_PERSONAL_IDENTIFIER = "category_b"
    ORDINARY_INFORMATION = "category_c"


@dataclass(frozen=True)
class ClassifiedSensitiveData:
    """Classification metadata for one detection finding."""

    data_type: SensitiveDataType
    category: SensitiveDataCategory
    start: int
    end: int
    confidence: float


@dataclass(frozen=True)
class SensitiveDataClassificationResult:
    """Classification result with its policy version."""

    classifications: tuple[ClassifiedSensitiveData, ...]
    policy_version: str

    @property
    def contains_category_a(self) -> bool:
        return any(
            item.category
            == SensitiveDataCategory.PROHIBITED_AUTHENTICATION_SECRET
            for item in self.classifications
        )

    @property
    def contains_category_b(self) -> bool:
        return any(
            item.category
            == SensitiveDataCategory.FINANCIAL_PERSONAL_IDENTIFIER
            for item in self.classifications
        )


_CATEGORY_A_TYPES = frozenset({
    SensitiveDataType.PASSWORD,
    SensitiveDataType.OTP,
    SensitiveDataType.ATM_PIN,
    SensitiveDataType.CVV,
    SensitiveDataType.API_KEY,
    SensitiveDataType.ACCESS_TOKEN,
    SensitiveDataType.RECOVERY_CODE,
    SensitiveDataType.PRIVATE_KEY,
})

_CATEGORY_B_TYPES = frozenset({
    SensitiveDataType.BANK_ACCOUNT,
    SensitiveDataType.PAYMENT_CARD,
    SensitiveDataType.AADHAAR,
    SensitiveDataType.PAN,
})


def _get_category(
    data_type: SensitiveDataType,
) -> SensitiveDataCategory:
    if data_type in _CATEGORY_A_TYPES:
        return SensitiveDataCategory.PROHIBITED_AUTHENTICATION_SECRET

    if data_type in _CATEGORY_B_TYPES:
        return SensitiveDataCategory.FINANCIAL_PERSONAL_IDENTIFIER

    # Unknown or unsupported types must never be treated as ordinary.
    raise SensitiveDataClassificationError(
        "Sensitive-data classification encountered an unsupported type."
    )


def classify_sensitive_data(
    detection_result: SensitiveDataDetectionResult,
) -> SensitiveDataClassificationResult:
    """Classify all findings according to the security policy."""

    if not isinstance(
        detection_result,
        SensitiveDataDetectionResult,
    ):
        raise SensitiveDataClassificationError(
            "Sensitive-data classification received invalid input."
        )

    try:
        classifications = []

        for finding in detection_result.findings:
            if not isinstance(finding.data_type, SensitiveDataType):
                raise SensitiveDataClassificationError(
                    "Sensitive-data classification encountered an invalid type."
                )

            if (
                isinstance(finding.start, bool)
                or not isinstance(finding.start, int)
                or isinstance(finding.end, bool)
                or not isinstance(finding.end, int)
                or finding.start < 0
                or finding.end <= finding.start
            ):
                raise SensitiveDataClassificationError(
                    "Sensitive-data classification encountered invalid offsets."
                )

            if (
                isinstance(finding.confidence, bool)
                or not isinstance(finding.confidence, (int, float))
                or not math.isfinite(finding.confidence)
                or not 0.0 <= finding.confidence <= 1.0
            ):
                raise SensitiveDataClassificationError(
                    "Sensitive-data classification encountered invalid confidence."
                )

            category = _get_category(finding.data_type)

            classifications.append(
                ClassifiedSensitiveData(
                    data_type=finding.data_type,
                    category=category,
                    start=finding.start,
                    end=finding.end,
                    confidence=float(finding.confidence),
                )
            )

        return SensitiveDataClassificationResult(
            classifications=tuple(classifications),
            policy_version=SANITIZATION_POLICY_VERSION,
        )

    except SensitiveDataClassificationError:
        raise

    except Exception:
        raise SensitiveDataClassificationError(
            "Sensitive-data classification could not be completed."
        ) from None
