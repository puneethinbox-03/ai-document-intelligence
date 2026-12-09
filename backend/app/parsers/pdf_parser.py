
from pathlib import Path

from pypdf import PdfReader

from app.parsers.base_parser import BaseParser
from app.parsers.ocr.ocr_service import (
    extract_text_from_scanned_pdf,
)


class PDFParser(BaseParser):
    """
    Parser for PDF documents.

    Extracts native text page by page and uses OCR
    only for pages without extractable native text.

    Native and OCR text are combined in their original
    page order. OCR failures propagate to the caller.
    """

    def parse(
        self,
        file_path: Path,
    ) -> str:
        reader = PdfReader(str(file_path))

        pages: list[str] = []

        for page_number, page in enumerate(
            reader.pages,
            start=1,
        ):
            native_text = page.extract_text()

            if native_text and native_text.strip():
                pages.append(native_text.strip())
                continue

            # OCR this page only, preserving its position
            # relative to pages with native text.
            ocr_text = extract_text_from_scanned_pdf(
                file_path,
                page_numbers=[page_number],
            )

            pages.append(
                ocr_text.strip()
                if ocr_text and ocr_text.strip()
                else ""
            )

        return "\n\n".join(
            page_text
            for page_text in pages
            if page_text
        ).strip()
