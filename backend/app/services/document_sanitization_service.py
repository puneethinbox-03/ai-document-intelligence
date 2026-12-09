
"""Orchestrate sensitive-data detection, classification and masking."""

from dataclasses import dataclass

from app.services.sensitive_data_detection_service import (
    SensitiveDataType,
    detect_sensitive_data,
)
from app.services.sensitive_data_classification_service import (
    SANITIZATION_POLICY_VERSION,
    classify_sensitive_data,
)
from app.services.sensitive_data_masking_service import (
    mask_sensitive_data,
)


class DocumentSanitizationError(Exception):
    """Safe exception raised when document sanitization fails."""


@dataclass(frozen=True)
class DocumentSanitizationResult:
    """Sanitized document content and non-sensitive processing metadata."""

    sanitized_text: str
    detected_count: int
    detected_types: tuple[SensitiveDataType, ...]
    policy_version: str


def sanitize_document_text(
    original_text: str,
) -> DocumentSanitizationResult:
    """Detect, classify and mask sensitive information in document text.

    The original text is used only during this operation.
    The returned result contains sanitized text and safe metadata.
    """

    if not isinstance(original_text, str):
        raise DocumentSanitizationError(
            "Document sanitization received invalid input."
        )

    try:
        # Step 1: Detect sensitive information.
        detection_result = detect_sensitive_data(original_text)

        # Step 2: Classify every detected finding.
        classification_result = classify_sensitive_data(
            detection_result
        )

        # Step 3: Mask all classified sensitive information.
        masking_result = mask_sensitive_data(
            original_text,
            classification_result,
        )

        # Ensure all services used the same policy version.
        if (
            classification_result.policy_version
            != SANITIZATION_POLICY_VERSION
            or masking_result.policy_version
            != SANITIZATION_POLICY_VERSION
        ):
            raise DocumentSanitizationError(
                "Document sanitization policy version mismatch."
            )

        # Return only sanitized content and non-sensitive metadata.
        return DocumentSanitizationResult(
            sanitized_text=masking_result.sanitized_text,
            detected_count=masking_result.masked_count,
            detected_types=tuple(
                sorted(
                    detection_result.detected_types,
                    key=lambda item: item.value,
                )
            ),
            policy_version=SANITIZATION_POLICY_VERSION,
        )

    except DocumentSanitizationError:
        raise

    except Exception:
        # Never expose original document content in error messages.
        raise DocumentSanitizationError(
            "Document sanitization could not be completed."
        ) from None
