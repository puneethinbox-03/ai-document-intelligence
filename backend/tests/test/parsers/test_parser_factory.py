
from pathlib import Path

from app.parsers.md_parser import MDParser
from app.parsers.txt_parser import TXTParser
from app.parsers.parser_factory import ParserFactory


def test_markdown_extension_uses_markdown_parser():
    parser = ParserFactory.get_parser(Path("report.md"))

    assert isinstance(parser, MDParser)


def test_text_extension_uses_text_parser():
    parser = ParserFactory.get_parser(Path("report.txt"))

    assert isinstance(parser, TXTParser)


def test_markdown_parser_extracts_original_text(tmp_path):
    content = "# Confidential Report\n\nPassword: example-secret"

    markdown_file = tmp_path / "report.md"
    markdown_file.write_text(content, encoding="utf-8")

    parser = ParserFactory.get_parser(markdown_file)
    extracted_text = parser.parse(markdown_file)

    assert extracted_text == content
