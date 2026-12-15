"""Reading company documents: every file type, header rows, limits and truncation."""

import pytest

from company import readers
from company.ingest import UnsupportedDocument, extract_pages, find_quote
from company.readers import cell_text, guess_kind, read_document
from tests import company_support
from tests.company_support import docx_bytes, pdf_bytes, xlsx_bytes

files_in_tmp = company_support.files_in_tmp  # fixture: uploads under tmp_path


def test_markdown_and_text_are_one_page_of_non_blank_lines():
    result = read_document(b"# Title\n\n1. Every sheet shall be dated.\r\n  \nEnd\n", "qa.md")
    assert result.pages == [
        {"page": 1, "lines": ["# Title", "1. Every sheet shall be dated.", "End"]}
    ]
    assert (result.page_count, result.row_count, result.truncated) == (1, 0, False)
    assert read_document("Café note\n".encode("cp1252"), "n.txt").pages[0]["lines"] == ["Café note"]


def test_word_keeps_paragraphs_and_table_rows_in_order():
    lines = read_document(docx_bytes(), "spec.docx").pages[0]["lines"]
    assert lines == [
        "Specification S-01 (made-up)",
        "Windows shall be aluminium framed to AS 2047.",
        "Type: WT-01; Frame: Aluminium; Glazing: Laminated",
        "Type: WT-02; Glazing: Float",  # the empty cell is left out
        "End of section.",
    ]


def test_excel_sheets_are_pages_and_rows_are_lines_and_table_rows():
    result = read_document(xlsx_bytes(), "windows.xlsx")
    assert [p["title"] for p in result.pages] == ["Windows", "Suppliers"]
    windows, suppliers = result.pages
    # The title row above the header is not a row; the empty row is skipped.
    assert windows["lines"] == [
        "Type: WT-01; Maker: Northgate (made-up); Width: 1200; Checked: 2025-12-01",
        "Type: WT-02; Width: 2400",
    ]
    assert suppliers["lines"] == ["Supplier: Northgate (made-up); Lead time: 4"]
    assert result.tables[0]["headers"] == ["Type", "Maker", "Width", "Checked"]
    assert result.tables[0]["rows"][1] == ["WT-02", "", "2400", ""]
    assert (result.page_count, result.row_count) == (2, 3)
    # Quotes are checked against rows exactly as for any text.
    assert find_quote(result.pages, "Maker: Northgate (made-up)").line == 1
    assert find_quote(result.pages, "Lead time: 4").page == 2


def test_csv_sniffs_the_delimiter_and_finds_the_header_row():
    data = (
        "\ufeffDetails register (made-up)\n"
        "Detail no.;Title;Element type\nTD-14;Lintel up to 2400;Lintel\n"
    )
    result = read_document(data.encode("utf-8"), "details.csv")
    assert result.tables[0]["headers"] == ["Detail no.", "Title", "Element type"]
    assert result.pages[0]["lines"] == [
        "Detail no.: TD-14; Title: Lintel up to 2400; Element type: Lintel"
    ]
    assert result.pages[0]["title"] == "details"
    assert result.row_count == 1


def test_pdf_pages_and_a_drawing_like_page_get_a_thumbnail(files_in_tmp):
    text_page = [f"{n}. Every window shall be checked, item {n}." for n in range(1, 16)]
    result = read_document(pdf_bytes([text_page, ["A-101", "GROUND FLOOR PLAN"]]), "set.pdf")
    assert result.page_count == 2
    assert result.pages[0]["lines"][0] == "1. Every window shall be checked, item 1."
    assert "thumbnail" not in result.pages[0]  # plenty of text: not drawing-like
    assert result.pages[1]["lines"] == ["A-101", "GROUND FLOOR PLAN"]
    assert result.pages[1]["thumbnail"].endswith("set-p2.png")
    assert (
        not read_document(pdf_bytes([["x"]]), "a.pdf", thumbnails=False).pages[0].get("thumbnail")
    )


def test_unsupported_files_say_what_is_supported():
    with pytest.raises(UnsupportedDocument, match=r"\.xls workbook as \.xlsx"):
        read_document(b"x", "old.xls")
    with pytest.raises(UnsupportedDocument, match="Excel file could not be opened"):
        read_document(b"not a zip", "broken.xlsx")
    with pytest.raises(UnsupportedDocument, match="PDF could not be opened"):
        read_document(b"%PDF-broken", "broken.pdf")
    # The older helper reads the new types too.
    assert extract_pages(b"a,b\n1,2\n", "t.csv")[0]["lines"] == ["a: 1; b: 2"]


def test_row_page_and_line_limits_cut_and_say_so(monkeypatch):
    monkeypatch.setattr(readers, "MAX_ROWS", 2)
    result = read_document(b"Type,Note\nA,x\nB,y\nC,z\nD,w\n", "t.csv")
    assert result.row_count == 2 and result.truncated
    assert result.notes == ["Read the first 2 rows."]
    workbook = read_document(xlsx_bytes(), "w.xlsx")
    assert workbook.row_count == 2 and workbook.truncated
    assert [p["title"] for p in workbook.pages] == ["Windows"]

    monkeypatch.setattr(readers, "MAX_PAGES", 1)
    pdf = read_document(pdf_bytes([["one"], ["two"], ["three"]]), "p.pdf", thumbnails=False)
    assert pdf.page_count == 1 and pdf.truncated
    assert pdf.notes == ["Read the first 1 of 3 pages."]

    monkeypatch.setattr(readers, "MAX_TEXT_LINES", 2)
    text = read_document(b"a\nb\nc\n", "t.txt")
    assert text.pages[0]["lines"] == ["a", "b"] and text.truncated


def test_files_over_the_size_limit(monkeypatch):
    monkeypatch.setattr(readers, "MAX_FILE_BYTES", 10)
    cut = read_document(b"first line\nsecond line\n", "t.md")
    assert cut.truncated and cut.notes[0] == "Read the first 50 MB of the file."
    assert cut.pages[0]["lines"] == ["first line"]
    with pytest.raises(UnsupportedDocument, match="larger than 50 MB"):
        read_document(docx_bytes(), "big.docx")


def test_cells_read_as_people_wrote_them():
    assert [cell_text(v) for v in (None, 1200.0, 2.5, True, "  a  b ")] == [
        "",
        "1200",
        "2.5",
        "yes",
        "a b",
    ]


def test_kind_is_guessed_from_the_name_then_the_text():
    assert guess_kind("Windows schedule.xlsx") == "spreadsheet"
    assert guess_kind("office-qa-checklist.md") == "standard"
    assert guess_kind("TD typical details.pdf") == "details"
    assert guess_kind("hydraulic spec.docx") == "specification"
    assert guess_kind("rfi-log 2025.md") == "past_review"
    assert guess_kind("defect notes.md") == "past_project"
    assert guess_kind("certifier-documentation-requirements.pdf") == "requirements"
    assert guess_kind("engineer markup.pdf") == "past_review"
    assert guess_kind("notes.md") == "other"
    shall = [{"page": 1, "lines": ["1. Walls shall be ...", "2. Doors must ...", "3. Roof shall"]}]
    assert guess_kind("notes.md", shall) == "standard"
    items = [{"page": 1, "lines": ["RFI 3: head height", "Defect 2: lintel"]}]
    assert guess_kind("notes.md", items) == "past_review"
    # Contents decide: a PDF with markups is a past review, a register spreadsheet too.
    assert guess_kind("A-101.pdf", markup_count=3) == "past_review"
    register = [{"headers": ["No.", "Sheet", "From", "Comment", "Status"]}]
    schedule = [{"headers": ["Type", "Maker", "Width"]}]
    assert guess_kind("jobs.xlsx", tables=register) == "past_review"
    assert guess_kind("jobs.xlsx", tables=schedule) == "spreadsheet"
