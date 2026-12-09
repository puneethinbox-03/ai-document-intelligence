
from pathlib import Path

from pptx import Presentation
from pptx.enum.shapes import PP_PLACEHOLDER

from app.parsers.base_parser import BaseParser


class PPTXParser(BaseParser):
    """
    Parser for PowerPoint PPTX documents.

    Extracts slide text, table cells, layout-level
    headers and footers, and speaker notes.
    """

    def parse(self, file_path: Path) -> str:
        presentation = Presentation(str(file_path))

        slides_text: list[str] = []

        for slide in presentation.slides:
            slide_text: list[str] = []

            # Extract ordinary slide shapes and table cells.
            for shape in slide.shapes:
                if shape.has_table:
                    for row in shape.table.rows:
                        cell_text = [
                            cell.text.strip()
                            for cell in row.cells
                            if cell.text and cell.text.strip()
                        ]

                        if cell_text:
                            slide_text.append(
                                " | ".join(cell_text)
                            )

                    continue

                if shape.has_text_frame:
                    text = shape.text.strip()

                    if text:
                        slide_text.append(text)

            # Layout placeholders may contain text that is
            # not exposed through slide.shapes.
            for placeholder in slide.slide_layout.placeholders:
                placeholder_type = placeholder.placeholder_format.type

                if placeholder_type not in (
                    PP_PLACEHOLDER.HEADER,
                    PP_PLACEHOLDER.FOOTER,
                ):
                    continue

                text = placeholder.text.strip()

                if text and text not in slide_text:
                    slide_text.append(text)

            # Speaker notes can contain sensitive content too.
            notes_text_frame = slide.notes_slide.notes_text_frame

            if notes_text_frame is not None:
                notes_text = notes_text_frame.text.strip()

                if notes_text:
                    slide_text.append(notes_text)

            if slide_text:
                slides_text.append(
                    "\n".join(slide_text)
                )

        return "\n\n".join(slides_text)
