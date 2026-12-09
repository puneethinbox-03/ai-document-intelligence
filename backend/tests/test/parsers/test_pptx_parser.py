
from pptx import Presentation
from pptx.util import Inches

from app.parsers.pptx_parser import PPTXParser


def _create_presentation():
    presentation = Presentation()
    blank_layout = presentation.slide_layouts[6]
    return presentation, blank_layout


def test_pptx_parser_extracts_slide_text(tmp_path):
    presentation, blank_layout = _create_presentation()

    slide = presentation.slides.add_slide(blank_layout)
    textbox = slide.shapes.add_textbox(
        Inches(1),
        Inches(1),
        Inches(5),
        Inches(1),
    )
    textbox.text = "Customer account overview"

    file_path = tmp_path / "text.pptx"
    presentation.save(file_path)

    extracted_text = PPTXParser().parse(file_path)

    assert "Customer account overview" in extracted_text


def test_pptx_parser_extracts_table_cells(tmp_path):
    presentation, blank_layout = _create_presentation()

    slide = presentation.slides.add_slide(blank_layout)
    table_shape = slide.shapes.add_table(
        rows=2,
        cols=2,
        left=Inches(1),
        top=Inches(1),
        width=Inches(6),
        height=Inches(2),
    )

    table = table_shape.table
    table.cell(0, 0).text = "Account"
    table.cell(0, 1).text = "Status"
    table.cell(1, 0).text = "Customer 123"
    table.cell(1, 1).text = "Active"

    file_path = tmp_path / "table.pptx"
    presentation.save(file_path)

    extracted_text = PPTXParser().parse(file_path)

    assert "Account" in extracted_text
    assert "Status" in extracted_text
    assert "Customer 123" in extracted_text
    assert "Active" in extracted_text


def test_pptx_parser_preserves_slide_order(tmp_path):
    presentation, blank_layout = _create_presentation()

    for slide_text in (
        "First slide content",
        "Second slide content",
        "Third slide content",
    ):
        slide = presentation.slides.add_slide(blank_layout)
        textbox = slide.shapes.add_textbox(
            Inches(1),
            Inches(1),
            Inches(5),
            Inches(1),
        )
        textbox.text = slide_text

    file_path = tmp_path / "ordered.pptx"
    presentation.save(file_path)

    extracted_text = PPTXParser().parse(file_path)

    first_position = extracted_text.index("First slide content")
    second_position = extracted_text.index("Second slide content")
    third_position = extracted_text.index("Third slide content")

    assert first_position < second_position < third_position

def test_pptx_parser_extracts_layout_footer_text(tmp_path):
    presentation = Presentation()
    layout = presentation.slide_layouts[1]

    footer = next(
        (
            placeholder
            for placeholder in layout.placeholders
            if placeholder.placeholder_format.type == 15
        ),
        None,
    )

    assert footer is not None, "Test layout must contain a footer placeholder"

    footer.text = "Confidential customer information"

    slide = presentation.slides.add_slide(layout)
    textbox = slide.shapes.add_textbox(
        Inches(1),
        Inches(1),
        Inches(5),
        Inches(1),
    )
    textbox.text = "Presentation content"

    file_path = tmp_path / "footer.pptx"
    presentation.save(file_path)

    extracted_text = PPTXParser().parse(file_path)

    assert "Confidential customer information" in extracted_text
    assert "Presentation content" in extracted_text


def test_pptx_parser_extracts_speaker_notes(tmp_path):
    presentation, blank_layout = _create_presentation()

    slide = presentation.slides.add_slide(blank_layout)

    textbox = slide.shapes.add_textbox(
        Inches(1),
        Inches(1),
        Inches(5),
        Inches(1),
    )
    textbox.text = "Visible slide content"

    slide.notes_slide.notes_text_frame.text = (
        "Internal note: API Key: example-secret-value"
    )

    file_path = tmp_path / "notes.pptx"
    presentation.save(file_path)

    extracted_text = PPTXParser().parse(file_path)

    assert "Visible slide content" in extracted_text
    assert "Internal note" in extracted_text
    assert "API Key: example-secret-value" in extracted_text
