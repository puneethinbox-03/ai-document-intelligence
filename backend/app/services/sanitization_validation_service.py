
"""Independent validation of sanitized document content."""

from dataclasses import dataclass
import hashlib

from app.services.sensitive_data_detection_service import (
    SensitiveDataType,
    detect_sensitive_data,
)
from app.services.sensitive_data_classification_service import (
    SANITIZATION_POLICY_VERSION,
)


class SanitizationValidationError(Exception):
    """Safe exception raised when sanitized content fails validation."""


@dataclass(frozen=True)
class SanitizationValidationResult:
    """Validation outcome containing only safe metadata."""

    is_valid: bool
    detected_count: int
    detected_types: tuple[SensitiveDataType, ...]
    content_sha256: str
    policy_version: str


def validate_sanitized_content(
    sanitized_text: str,
    policy_version: str,
) -> SanitizationValidationResult:
    """Independently check sanitized content before downstream processing."""

    if not isinstance(sanitized_text, str):
        raise SanitizationValidationError(
            "Sanitization validation received invalid content."
        )

    if not isinstance(policy_version, str) or not policy_version.strip():
        raise SanitizationValidationError(
            "Sanitization validation received an invalid policy version."
        )

    try:
        if policy_version != SANITIZATION_POLICY_VERSION:
            raise SanitizationValidationError(
                "Sanitization policy version is not supported."
            )

        # Run detection again on the sanitized output.
        detection_result = detect_sensitive_data(sanitized_text)

        detected_types = tuple(
            sorted(
                detection_result.detected_types,
                key=lambda item: item.value,
            )
        )

        # Any remaining finding makes the content unsafe.
        is_valid = not detection_result.contains_sensitive_data

        content_hash = hashlib.sha256(
            sanitized_text.encode("utf-8")
        ).hexdigest()

        return SanitizationValidationResult(
            is_valid=is_valid,
            detected_count=len(detection_result.findings),
            detected_types=detected_types,
            content_sha256=content_hash,
            policy_version=policy_version,
        )

    except SanitizationValidationError:
        raise

    except Exception:
        raise SanitizationValidationError(
            "Sanitization validation could not be completed."
        ) from None
