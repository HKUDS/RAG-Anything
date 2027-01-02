import json

import pytest

from raganything.modalprocessors import EquationModalProcessor


def parse(description, entity_name="eq"):
    # Both arguments are JSON source text, as the model wrote it
    processor = EquationModalProcessor.__new__(EquationModalProcessor)
    return processor._parse_equation_response(
        f'{{"detailed_description": "{description}", "entity_info": {{'
        f'"entity_name": "{entity_name}", "entity_type": "equation",'
        ' "summary": "s"}}'
    )


def test_invalid_escape_does_not_garble_unicode_escapes():
    description, entity = parse(r"gain \alpha", r"\u6c42\u6839")
    assert description == r"gain \alpha"
    assert entity["entity_name"] == "求根 (equation)"


@pytest.mark.parametrize(
    "source, expected",
    [
        (r"\alpha = \\frac{1}{2}", r"\alpha = \frac{1}{2}"),
        (r"\alpha = \\sqrt{2}", r"\alpha = \sqrt{2}"),
        (r"Terms:\n- \alpha\n1. k", "Terms:\n- \\alpha\n1. k"),
        (r"Uses \alpha.\nThe gain", "Uses \\alpha.\nThe gain"),
        ("含 \\alpha。\\n其中 k", "含 \\alpha。\n其中 k"),
        (r"gain \(k\) is \\frac{1}{2}", r"gain \(k\) is \frac{1}{2}"),
    ],
)
def test_invalid_escape_keeps_valid_escapes(source, expected):
    with pytest.raises(json.JSONDecodeError):
        json.loads(f'"{source}"')
    assert parse(source)[0] == expected


@pytest.mark.parametrize(
    "source",
    [
        r"\alpha \times \theta \rho \beta \frac{1}{2}",
        r"\alpha \nabla \nu \neq \nRightarrow \nLeftarrow \nVdash \nVDash",
    ],
)
def test_single_backslash_latex_is_still_kept(source):
    assert parse(source)[0] == source


def test_invalid_escape_keeps_quotes_and_unicode_in_the_same_reply():
    source = r"\alpha: \"gain\" = \\frac{1}{2}"
    description, entity = parse(source, r"\u6c42\u6839")
    assert description == r'\alpha: "gain" = \frac{1}{2}'
    assert entity["entity_name"] == "求根 (equation)"


def test_invalid_escape_keeps_windows_line_breaks():
    assert parse(r"\alpha\r\nnext line")[0] == "\\alpha\r\nnext line"
