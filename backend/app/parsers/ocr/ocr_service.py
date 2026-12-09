
import math
import subprocess
from pathlib import Path

import pytesseract
from PIL import Image, ImageFilter, ImageOps
from pdf2image import convert_from_path
from pdf2image.exceptions import (
    PDFInfoNotInstalledError,
    PDFPageCountError,
    PDFPopplerTimeoutError,
    PDFSyntaxError,
)
from pypdf import PdfReader

from app.core.config import settings


# ------------------------------------------------------------
# OCR exceptions
# ------------------------------------------------------------

class OCRProcessingError(Exception):
    """
    Safe exception for OCR processing failures.

    Do not include document contents or sensitive
    underlying exception details in this exception.
    """


# ------------------------------------------------------------
# Tesseract configuration
# ------------------------------------------------------------

def _configure_tesseract() -> None:
    """
    Configure Tesseract using centralized settings.
    """

    pytesseract.pytesseract.tesseract_cmd = (
        settings.ocr_tesseract_cmd
    )


def get_ocr_version() -> str:
    """
    Return installed Tesseract OCR version.
    """

    try:
        _configure_tesseract()

        return str(
            pytesseract.get_tesseract_version()
        )

    except Exception:
        raise OCRProcessingError(
            "OCR engine is unavailable."
        ) from None


# ------------------------------------------------------------
# Image validation
# ------------------------------------------------------------

def _validate_image_dimensions(
    image: Image.Image,
) -> None:
    """
    Validate image dimensions and total pixel count.

    This check happens before fully decoding the image.
    """

    width, height = image.size

    if width <= 0 or height <= 0:
        raise OCRProcessingError(
            "Image dimensions are invalid."
        )

    if (
        width > settings.ocr_max_image_dimension
        or height > settings.ocr_max_image_dimension
    ):
        raise OCRProcessingError(
            "Image dimensions exceed the permitted limit."
        )

    total_pixels = width * height

    if total_pixels > settings.ocr_max_image_pixels:
        raise OCRProcessingError(
            "Image pixel count exceeds the permitted limit."
        )


# ------------------------------------------------------------
# Image preprocessing
# ------------------------------------------------------------

def _preprocess_image(
    image: Image.Image,
) -> Image.Image:
    """
    Preprocess an image for document OCR.

    Processing:
    1. Validate original dimensions.
    2. Convert to grayscale.
    3. Perform bounded upscaling.
    4. Improve contrast.
    5. Apply sharpening.
    6. Apply thresholding.

    The returned image is owned by the caller.
    """

    _validate_image_dimensions(image)

    width, height = image.size

    grayscale = image.convert("L")

    try:
        # Keep the original upscaling benefit while
        # respecting configured dimension and pixel limits.
        scale = 3.0

        scale = min(
            scale,
            settings.ocr_max_image_dimension / width,
            settings.ocr_max_image_dimension / height,
            math.sqrt(
                settings.ocr_max_image_pixels
                / (width * height)
            ),
        )

        if scale > 1.0:
            new_width = max(
                width,
                int(width * scale),
            )

            new_height = max(
                height,
                int(height * scale),
            )

            resized = grayscale.resize(
                (new_width, new_height),
                Image.Resampling.LANCZOS,
            )

            grayscale.close()

            working_image = resized

        else:
            working_image = grayscale

        try:
            contrasted = ImageOps.autocontrast(
                working_image
            )

        finally:
            working_image.close()

        try:
            sharpened = contrasted.filter(
                ImageFilter.SHARPEN
            )

        finally:
            contrasted.close()

        try:
            thresholded = sharpened.point(
                lambda pixel: (
                    255 if pixel > 160 else 0
                )
            )

        finally:
            sharpened.close()

        return thresholded

    except Exception:
        grayscale.close()

        raise OCRProcessingError(
            "Image preprocessing failed."
        ) from None


# ------------------------------------------------------------
# Tesseract execution
# ------------------------------------------------------------

def _run_tesseract(
    image: Image.Image,
) -> str:
    """
    Run Tesseract with a strict execution timeout.
    """

    config = "--oem 3 --psm 6"

    try:
        _configure_tesseract()

        text = pytesseract.image_to_string(
            image,
            config=config,
            timeout=settings.ocr_timeout_seconds,
        )

        return text.strip()

    except (
        RuntimeError,
        subprocess.TimeoutExpired,
        pytesseract.TesseractError,
        OSError,
    ):
        raise OCRProcessingError(
            "OCR processing failed or exceeded its time limit."
        ) from None


# ------------------------------------------------------------
# Image OCR
# ------------------------------------------------------------

def extract_text_from_image(
    file_path: Path,
) -> str:
    """
    Extract text from an image using bounded,
    timeout-protected OCR processing.
    """

    try:
        with Image.open(file_path) as image:
            # Validate before decoding the complete image.
            _validate_image_dimensions(image)

            image.load()

            processed_image = _preprocess_image(
                image
            )

            try:
                return _run_tesseract(
                    processed_image
                )

            finally:
                processed_image.close()

    except OCRProcessingError:
        raise

    except Exception:
        raise OCRProcessingError(
            "Image could not be processed for OCR."
        ) from None


# ------------------------------------------------------------
# PDF page-count validation
# ------------------------------------------------------------

def _validate_pdf_page_count(
    file_path: Path,
) -> int:
    """
    Read PDF metadata and enforce the OCR page limit
    before converting any pages into images.
    """

    try:
        reader = PdfReader(
            str(file_path)
        )

        if reader.is_encrypted:
            raise OCRProcessingError(
                "Encrypted PDFs cannot be processed by OCR."
            )

        page_count = len(reader.pages)

        if page_count <= 0:
            raise OCRProcessingError(
                "PDF does not contain any pages."
            )

        if page_count > settings.ocr_max_pdf_pages:
            raise OCRProcessingError(
                "PDF exceeds the permitted OCR page limit."
            )

        return page_count

    except OCRProcessingError:
        raise

    except Exception:
        raise OCRProcessingError(
            "PDF could not be inspected for OCR."
        ) from None


# ------------------------------------------------------------
# Scanned PDF OCR
# ------------------------------------------------------------

def extract_text_from_scanned_pdf(
    file_path: Path,
    page_numbers: list[int] | None = None,
) -> str:
    """
    Extract text from scanned PDF documents.

    Args:
        file_path:
            Path to the PDF document.

        page_numbers:
            Optional list of 1-based PDF page numbers
            to process. When omitted, all pages are
            processed.

    Security controls:
    - PDF page-count limit.
    - Configurable rendering DPI.
    - One-page-at-a-time rendering.
    - Optional page-specific OCR.
    - Poppler timeout.
    - Tesseract timeout.
    - Image dimension and pixel limits.
    - Explicit image resource cleanup.
    """

    page_count = _validate_pdf_page_count(
        file_path
    )

    # Determine which pages need OCR.
    if page_numbers is None:
        pages_to_process = list(
            range(1, page_count + 1)
        )

    else:
        if any(
            isinstance(number, bool)
            or not isinstance(number, int)
            or number < 1
            or number > page_count
            for number in page_numbers
        ):
            raise OCRProcessingError(
                "Requested PDF OCR page selection is invalid."
            )

        if page_numbers != sorted(set(page_numbers)):
            raise OCRProcessingError(
                "Requested PDF OCR page selection is invalid."
            )

        pages_to_process = page_numbers

    poppler_path = (
        str(settings.ocr_poppler_path)
        if settings.ocr_poppler_path is not None
        else None
    )

    extracted_pages: list[str] = []

    for page_number in pages_to_process:

        try:
            pages = convert_from_path(
                str(file_path),
                dpi=settings.ocr_pdf_dpi,
                first_page=page_number,
                last_page=page_number,
                thread_count=1,
                poppler_path=poppler_path,
                timeout=settings.ocr_timeout_seconds,
            )

        except (
            PDFInfoNotInstalledError,
            PDFPageCountError,
            PDFPopplerTimeoutError,
            PDFSyntaxError,
            OSError,
            subprocess.TimeoutExpired,
        ):
            raise OCRProcessingError(
                "PDF page conversion failed or exceeded its time limit."
            ) from None

        except Exception:
            raise OCRProcessingError(
                "PDF page conversion failed."
            ) from None

        try:
            if len(pages) != 1:
                raise OCRProcessingError(
                    "PDF page conversion returned an unexpected result."
                )

            page = pages[0]

            try:
                _validate_image_dimensions(page)

                processed_page = _preprocess_image(
                    page
                )

                try:
                    text = _run_tesseract(
                        processed_page
                    )

                finally:
                    processed_page.close()

                if text:
                    extracted_pages.append(text)

            finally:
                page.close()

        finally:
            # Ensure all returned page images are closed,
            # including unexpected additional images.
            for remaining_page in pages:
                try:
                    remaining_page.close()
                except Exception:
                    pass

    return "\n\n".join(
        extracted_pages
    )
