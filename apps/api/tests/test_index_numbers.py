"""Sheet numbers as drawing lists and callouts write them."""

from index.numbers import find_sheet, same_sheet


def test_a_stage_code_in_front_names_the_same_sheet():
    assert same_sheet("DD-A2011", "A2011")
    assert same_sheet("DD-A-8301", "A8301")
    assert same_sheet("CD-S-301", "S301")
    assert same_sheet("A-101", "A101") and same_sheet("a 101", "A-101")


def test_other_numbers_do_not_match():
    assert not same_sheet("DD-A2011", "A2012")
    assert not same_sheet("SA101", "A101")  # one letter in front is part of the number
    assert not same_sheet("DD-A2011", "2011")  # a bare number names no sheet
    assert not same_sheet("", "A101") and not same_sheet(None, None)


def test_find_sheet_prefers_an_exact_match():
    numbers = {"DD-A2011", "A2011", "DD-A2012"}
    assert find_sheet("A2011", numbers) == "A2011"
    assert find_sheet("A2012", numbers) == "DD-A2012"
    assert find_sheet("A9999", numbers) is None
