
from app.parsers.txt_parser import TXTParser


def test_txt_parser_preserves_unicode_and_original_text(tmp_path):
    content = (
        "Customer: José García\n"
        "Password: MySecret123!\n"
        "日本語のテキスト"
    )
    file_path = tmp_path / "document.txt"
    file_path.write_text(content, encoding="utf-8")

    extracted = TXTParser().parse(file_path)

    assert extracted == content
    assert "Password: MySecret123!" in extracted
    assert "José García" in extracted
    assert "日本語のテキスト" in extracted


def test_txt_parser_replaces_invalid_utf8_bytes(tmp_path):
    file_path = tmp_path / "invalid.txt"
    file_path.write_bytes(b"Valid text \xff invalid byte")

    extracted = TXTParser().parse(file_path)

    assert "Valid text" in extracted
    assert "\ufffd" in extracted
