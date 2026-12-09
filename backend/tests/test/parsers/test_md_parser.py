
from app.parsers.md_parser import MDParser


def test_md_parser_preserves_markdown_structure_and_sensitive_text(
    tmp_path,
):
    content = (
        "# Customer Account\n\n"
        "## Authentication\n\n"
        "- Username: customer@example.com\n"
        "- Password: MySecret123!\n\n"
        "| Field | Value |\n"
        "|---|---|\n"
        "| OTP | 482731 |\n"
    )

    file_path = tmp_path / "document.md"
    file_path.write_text(content, encoding="utf-8")

    extracted = MDParser().parse(file_path)

    assert extracted == content
    assert "# Customer Account" in extracted
    assert "Password: MySecret123!" in extracted
    assert "| OTP | 482731 |" in extracted


def test_md_parser_replaces_invalid_utf8_bytes(tmp_path):
    file_path = tmp_path / "invalid.md"
    file_path.write_bytes(b"# Valid heading\nInvalid: \xff")

    extracted = MDParser().parse(file_path)

    assert "# Valid heading" in extracted
    assert "\ufffd" in extracted
