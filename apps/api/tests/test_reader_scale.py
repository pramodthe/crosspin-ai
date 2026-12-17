"""Coordinate maths: sheet to world and back (P7, R3.1) and scale parsing."""

from __future__ import annotations

import random

import pytest

from reader.scale import (
    MM_PER_PT,
    is_not_to_scale,
    parse_scale,
    sheet_to_world,
    world_to_sheet,
)


def test_round_trip_within_a_hundredth_of_a_millimetre():
    rng = random.Random(7)
    for _ in range(2000):
        scale = rng.choice([1, 5, 20, 50, 100, 200, 500, 1250.5])
        origin = [rng.uniform(-500, 2500), rng.uniform(-500, 1700)]
        pt = [rng.uniform(0, 2384), rng.uniform(0, 1684)]
        world = sheet_to_world(pt, origin, scale)
        back = world_to_sheet(world, origin, scale)
        again = sheet_to_world(back, origin, scale)
        assert abs(again[0] - world[0]) <= 0.01 and abs(again[1] - world[1]) <= 0.01
        # and the page point itself comes back within 0.01 mm of paper-at-scale
        assert abs(back[0] - pt[0]) * MM_PER_PT * scale <= 0.01
        assert abs(back[1] - pt[1]) * MM_PER_PT * scale <= 0.01


def test_one_point_at_1_100_is_35_28_mm():
    assert sheet_to_world([1, 0], [0, 0], 100)[0] == pytest.approx(35.278, abs=0.001)


def test_no_scale_gives_no_world_position():
    assert sheet_to_world([10, 10], [0, 0], None) is None
    with pytest.raises(ValueError):
        world_to_sheet([10, 10], [0, 0], 0)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("1:100", 100),
        ("1 : 50", 50),
        ("1:100 @ A1", 100),
        ("SCALE 1:20", 20),
        ("NTS", None),
        ("N.T.S.", None),
        ("AS SHOWN", None),
        ("", None),
        (None, None),
    ],
)
def test_parse_scale(text, expected):
    assert parse_scale(text) == expected


def test_not_to_scale_words():
    assert is_not_to_scale("NTS")
    assert is_not_to_scale("As shown")
    assert not is_not_to_scale("1:100")


def test_imperial_scales_are_converted_to_ratios():
    from reader.scale import parse_scale

    assert parse_scale('1/4" = 1\'-0"') == 48
    assert parse_scale('SCALE: 1/16" =1\'-0"') == 192
    assert parse_scale('1-1/2" =1\'-0"') == 8
    assert parse_scale('3/8" = 1\'-0"') == 32
    assert parse_scale('1" = 20\'-0"') == 240
    assert parse_scale('1/2" = 1\'-6"') == 36
    assert parse_scale("NOT TO SCALE") is None


def test_notes_and_information_sheets_need_no_scale():
    from reader.scale import not_drawn_to_scale

    assert not_drawn_to_scale("PROJECT NOTES")
    assert not_drawn_to_scale("PROJECT INFORMATION")
    assert not_drawn_to_scale("COVER PAGE")
    assert not_drawn_to_scale("SCHEDULES")
    assert not_drawn_to_scale("RENDERS SECONDARY SCHOOL")
    assert not not_drawn_to_scale("SITE PLAN")
    assert not not_drawn_to_scale("GROUND FLOOR PLAN")
