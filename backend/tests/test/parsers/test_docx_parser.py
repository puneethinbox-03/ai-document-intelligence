from docx import Document

from app.parsers.docx_parser import DOCXParser


def test_docx_parser_extracts_paragraphs(tmp_path):
    document = Document()
    document.add_paragraph("Ordinary document content.")
    document.add_paragraph("Password: example-secret")

    file_path = tmp_path / "document.docx"
    document.save(file_path)

    extracted_text = DOCXParser().parse(file_path)

    assert "Ordinary document content." in extracted_text
    assert "Password: example-secret" in extracted_text


def test_docx_parser_extracts_table_cells(tmp_path):
    document = Document()

    table = document.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "Account"
    table.cell(0, 1).text = "Customer"
    table.cell(1, 0).text = "Password"
    table.cell(1, 1).text = "example-secret"

    file_path = tmp_path / "table_document.docx"
    document.save(file_path)

    extracted_text = DOCXParser().parse(file_path)

    assert "Account" in extracted_text
    assert "Customer" in extracted_text
    assert "Password" in extracted_text
    assert "example-secret" in extracted_text


def test_docx_parser_extracts_headers_and_footers(tmp_path):
    document = Document()
    section = document.sections[0]

    section.header.paragraphs[0].text = (
        "Header: Password: header-secret"
    )
    section.footer.paragraphs[0].text = (
        "Footer: OTP: 482731"
    )

    document.add_paragraph("Main document content.")

    file_path = tmp_path / "header_footer_document.docx"
    document.save(file_path)

    extracted_text = DOCXParser().parse(file_path)

    assert "Main document content." in extracted_text
    assert "header-secret" in extracted_text
    assert "482731" in extracted_text