from pathlib import Path

from docx import Document

from app.parsers.base_parser import BaseParser


class DOCXParser(BaseParser):
    """
    Parser for Microsoft Word DOCX documents.

    Extracts paragraphs, tables, headers, and footers
    so that all extracted text can pass through
    the document sanitization pipeline.
    """

    def parse(self, file_path: Path) -> str:
        document = Document(str(file_path))

        extracted_sections: list[str] = []

        # Extract document paragraphs.
        for paragraph in document.paragraphs:
            text = paragraph.text.strip()

            if text:
                extracted_sections.append(text)

        # Extract table contents.
        for table in document.tables:
            for row in table.rows:
                cells = []

                for cell in row.cells:
                    cell_text = cell.text.strip()

                    if cell_text:
                        cells.append(cell_text)

                if cells:
                    extracted_sections.append(
                        " | ".join(cells)
                    )

        # Extract headers and footers from every section.
        for section in document.sections:
            for part in (
                section.header,
                section.footer,
            ):
                for paragraph in part.paragraphs:
                    text = paragraph.text.strip()

                    if text:
                        extracted_sections.append(text)

                for table in part.tables:
                    for row in table.rows:
                        cells = []

                        for cell in row.cells:
                            cell_text = cell.text.strip()

                            if cell_text:
                                cells.append(cell_text)

                        if cells:
                            extracted_sections.append(
                                " | ".join(cells)
                            )

        return "\n\n".join(extracted_sections)