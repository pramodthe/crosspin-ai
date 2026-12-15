import pytest

from agents.offline import HELP_TEXT, refusal_text
from agents.wording import STANDING_NOTICE, check_wording, make_honest
from checks.notices import SIGN_OFF


@pytest.mark.parametrize(
    "text",
    [
        "The set complies with the code.",
        "Sheet A-101 is compliant.",
        "This design meets the code.",
        "The schedule is correct.",
        "There are no issues.",
        "The change is safe.",
        "We certify that the set is complete.",
        "The plan is not only clear; the set complies.",
        "Sheet S-101 is not compliant.",  # judging non-compliance is also out (R16.6)
    ],
)
def test_claims_are_caught(text):
    assert check_wording(text)


@pytest.mark.parametrize(
    "text",
    [
        "No linked structural elements were affected. This does not mean the change is safe; it "
        "means no recorded link was found.",
        STANDING_NOTICE,
        'Check A-501 against this passage: "All drawings shall comply with AS 1100".',
        "D4 has no schedule row.",
        HELP_TEXT,
        SIGN_OFF,
        refusal_text("email the engineer"),
        refusal_text("fix the drawing"),
        # Seen from Claude Haiku 5.5 in a live review: a negation, not a claim.
        "This check looks for missing information. It does not certify the set.",
    ],
)
def test_honest_text_passes(text):
    assert check_wording(text) == []


def test_make_honest_replaces_or_annotates():
    assert make_honest("The set complies.", fallback="Check the evidence.") == "Check the evidence."
    assert "does not certify compliance" in make_honest("It is safe.")
    assert make_honest("D4 has no row.") == "D4 has no row."
