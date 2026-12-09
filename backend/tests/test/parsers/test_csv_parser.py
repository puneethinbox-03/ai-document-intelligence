
from app.parsers.csv_parser import CSVParser


def test_csv_parser_extracts_quoted_fields_and_delimiters(tmp_path):
    content = (
        'Name,Description,Status\n'
        '"Jane Doe","Customer, priority account",Active\n'
    )

    file_path = tmp_path / "customers.csv"
    file_path.write_text(content, encoding="utf-8")

    extracted = CSVParser().parse(file_path)

    assert "Jane Doe" in extracted
    assert "Customer, priority account" in extracted
    assert "Active" in extracted


def test_csv_parser_extracts_multiline_fields(tmp_path):
    content = (
        "Name,Notes\n"
        '"Customer A","First line\n'
        'Password: MySecret123!\n'
        'Third line"\n'
    )

    file_path = tmp_path / "multiline.csv"
    file_path.write_text(content, encoding="utf-8")

    extracted = CSVParser().parse(file_path)

    assert "Customer A" in extracted
    assert "First line" in extracted
    assert "Password: MySecret123!" in extracted
    assert "Third line" in extracted


def test_csv_parser_preserves_unicode(tmp_path):
    content = (
        "Name,City\n"
        "José García,München\n"
        "山田太郎,東京\n"
    )

    file_path = tmp_path / "unicode.csv"
    file_path.write_text(content, encoding="utf-8")

    extracted = CSVParser().parse(file_path)

    assert "José García" in extracted
    assert "München" in extracted
    assert "山田太郎" in extracted
    assert "東京" in extracted


def test_csv_parser_replaces_invalid_utf8_bytes(tmp_path):
    file_path = tmp_path / "invalid.csv"
    file_path.write_bytes(b"Name,Notes\nCustomer,\xff\n")

    extracted = CSVParser().parse(file_path)

    assert "Customer" in extracted
    assert "\ufffd" in extracted
