"""Review letters, registers, reviewer roles, sheet numbers and the two groups."""

import pytest

from company.groups import document_group, is_comment_register
from company.letters import read_letter
from company.readers import read_document
from company.registers import map_columns, read_register
from company.review_text import parse_date, reviewer_role, sheet_numbers, target_kind
from tests.company_support import demo_file

LETTER = """SAMPLE ENGINEERS PTY LTD (made-up)
3 June 2025
Project: 7 Wattle Road, Exampleton
Re: Structural review of architectural set
We have reviewed the drawings and note the following.
1. Lintel L4 not updated after W6 widened to 2100 on
A-101. Re-size required.
2) Bearing for B2 not shown on S-101 and its continuation
line wraps here.
(3) Tie-down details to be provided.
- Footing to C3 to be confirmed.
a) Slab set-down to wet areas not shown.
Please respond within 7 days.
Kind regards,
Jo Example
Structural Engineer
Sample Engineers Pty Ltd (made-up)
0400 000 000
"""


def _pages(text: str) -> list[dict]:
    return read_document(text.encode(), "letter.txt").pages


def test_a_letter_gives_one_comment_per_numbered_or_bulleted_item():
    items = read_letter(_pages(LETTER), "structural-review-letter.txt")
    assert [(c.number, c.text[:24]) for c in items] == [
        ("1", "Lintel L4 not updated af"),
        ("2", "Bearing for B2 not shown"),
        ("3", "Tie-down details to be p"),
        (None, "Footing to C3 to be conf"),
        ("a", "Slab set-down to wet are"),
    ]
    first = items[0]
    assert first.text.endswith("on A-101. Re-size required.")  # the wrapped line joined
    assert items[1].text.endswith("its continuation line wraps here.")
    assert all(
        "Please respond" not in c.text for c in items
    )  # the closing paragraph is not an item
    assert (first.reviewer, first.reviewer_role) == (
        "Sample Engineers Pty Ltd (made-up)",
        "engineer",
    )
    assert first.project_name == "7 Wattle Road, Exampleton"
    assert first.commented_at.date().isoformat() == "2025-06-03"
    assert (first.sheet_number, first.target_text, first.markup_kind) == (
        "A-101",
        "L4",
        "letter_item",
    )
    assert items[1].sheet_number == "S-101"


def test_the_sample_rfi_letter_reads_eight_requests_from_the_certifier():
    name = "certifier-rfi-letter-14-banksia-ct.pdf"
    items = read_letter(read_document(demo_file(name), name, thumbnails=False).pages, name)
    assert [c.number for c in items] == [str(n) for n in range(1, 9)]
    assert {c.reviewer for c in items} == {"Sample Building Surveying (made-up)"}
    assert {c.reviewer_role for c in items} == {"certifier"}
    assert items[2].sheet_number == "A-301"  # "Detail 3/A-401 referenced on A-301": about A-301
    assert items[5].text.endswith("on A-101. Coordinate.")


def test_a_letter_with_no_items_gives_no_comments():
    assert read_letter(_pages("Dear Sam,\nThanks for the drawings.\nRegards,\nJo\n"), "x.txt") == []


def test_register_columns_are_mapped_by_header_names():
    headers = ["RFI No.", "Job", "Dwg", "Raised by", "Query", "Reply", "Open/Closed", "Date raised"]
    assert map_columns(headers) == {
        "number": 0, "project": 1, "sheet": 2, "reviewer": 3, "text": 4, "response": 5,
        "status": 6, "date": 7,
    }  # fmt: skip


def test_a_register_gives_one_comment_per_row_with_text():
    tables = [
        {
            "sheet": "Log",
            "page": 1,
            "headers": ["No.", "Sheet", "From", "Comment", "Response", "Status", "Date"],
            "rows": [
                ["1", "A-101 rev B", "Sample Constructions", "D3 not in door schedule.", "Added",
                 "Closed", "2025-03-20"],
                ["2", "", "Owner", "Can the sill go to 900?", "", "Open", "20/03/2025"],
                ["3", "A-102", "Certifier", "", "", "", ""],
            ],
        }
    ]  # fmt: skip
    rows = read_register(tables, "rfi-register.csv")
    assert [(c.number, c.sheet_number, c.reviewer_role, c.status_in_source) for c in rows] == [
        ("1", "A-101", "builder", "Closed"),
        ("2", None, "client", "Open"),
    ]
    assert rows[0].response == "Added" and rows[0].target_text == "D3"
    assert rows[1].commented_at.date().isoformat() == "2025-03-20"  # day first
    assert {c.markup_kind for c in rows} == {"register_row"}


def test_the_sample_register_reads_twenty_rows_from_four_reviewers():
    name = "rfi-register-past-jobs.xlsx"
    result = read_document(demo_file(name), name, thumbnails=False)
    rows = read_register(result.tables, name)
    assert len(rows) == 20
    assert {c.reviewer_role for c in rows} == {"certifier", "builder", "engineer", "client"}
    assert len({c.project_name for c in rows}) == 3


@pytest.mark.parametrize(
    ("texts", "role"),
    [
        (("Sample Building Surveying (made-up)",), "certifier"),
        (("Private Certifier",), "certifier"),
        (("Shire of Example planning",), "council"),
        (("Sample Structures (made-up)",), "engineer"),
        (("Sample Constructions",), "builder"),
        (("Owner",), "client"),
        (("Energy assessor",), "consultant"),
        (("X", "engineer-markup-3-ridge-lane"), "engineer"),
        (("Jo", None, "notes"), "other"),
    ],
)
def test_reviewer_roles_come_from_names_then_file_names(texts, role):
    assert reviewer_role(*texts) == role


def test_sheet_numbers_dates_and_target_kinds_in_text():
    assert sheet_numbers("Detail 4/A-302 referenced on A-201 per AS 3740 and AS-3740") == [
        "A-201",
        "A-302",
    ]
    assert parse_date("D:20250312101500+11'00'").isoformat() == "2025-03-12T10:15:00+11:00"
    assert parse_date("17 April 2025").date().isoformat() == "2025-04-17"
    assert parse_date("nonsense") is None
    assert [target_kind(t) for t in ("W5", "D4", "L3", "4/A-302", "GENERAL NOTES", None)] == [
        "window", "door", "lintel", "reference", None, None,
    ]  # fmt: skip


def test_groups_map_new_and_older_kinds():
    register = [{"headers": ["No.", "From", "Comment", "Status"]}]
    schedule = [{"headers": ["Type", "Maker", "Width"]}]
    assert document_group("requirements") == "requirements"
    assert document_group("past_review") == "past_reviews"
    for kind in ("standard", "specification", "details", "other"):
        assert document_group(kind) == "requirements"
    assert document_group("past_project") == "past_reviews"
    assert document_group("spreadsheet", register) == "past_reviews"
    assert document_group("spreadsheet", schedule) == "requirements"
    assert document_group("spreadsheet") == "requirements"
    assert is_comment_register(["Remarks"]) and is_comment_register(["RFI"])
    assert not is_comment_register(["Issue date", "RFI No.", "Drawing"])
