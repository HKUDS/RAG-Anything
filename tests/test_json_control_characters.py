import json

import pytest

from raganything.modalprocessors import BaseModalProcessor, EquationModalProcessor

SEPARATORS = ["\n", "\r\n", "\t"]
SEPARATOR_IDS = ["newline", "crlf", "tab"]

FORMULA = r"The quadratic formula \frac{-b \pm \sqrt{b^2-4ac}}{2a}."
ROOTS = "It gives both roots."


def parse(response):
    processor = BaseModalProcessor.__new__(BaseModalProcessor)
    return processor._robust_json_parse(response)


def reply(separator):
    # The caption prompts show detailed_description over several lines, so a
    # reply can have real line breaks inside the string
    return (
        r'{"detailed_description": "The quadratic formula'
        r" \\frac{-b \\pm \\sqrt{b^2-4ac}}{2a}."
        + separator
        + r'It gives both roots.", "entity_info": {"entity_name":'
        r' "\u6c42\u6839\u516c\u5f0f", "entity_type": "equation",'
        r' "summary": "Both roots of\na x^2 + bx + c = 0"}}'
    )


def expected(separator):
    return {
        "detailed_description": FORMULA + separator + ROOTS,
        "entity_info": {
            "entity_name": "求根公式",
            "entity_type": "equation",
            "summary": "Both roots of\na x^2 + bx + c = 0",
        },
    }


@pytest.mark.parametrize("separator", SEPARATORS, ids=SEPARATOR_IDS)
def test_line_breaks_and_tabs_in_strings_are_parsed_as_json(separator):
    assert parse(reply(separator)) == expected(separator)


@pytest.mark.parametrize("indent", [None, 2])
@pytest.mark.parametrize("separator", SEPARATORS, ids=SEPARATOR_IDS)
def test_escaped_reply_parses_to_the_same_values(separator, indent):
    # With the line break escaped the reply is valid JSON, which main already
    # parses; the result must not change
    values = expected(separator)
    assert parse(json.dumps(values, indent=indent)) == values


def test_equation_reply_with_line_breaks_keeps_entity_name():
    equation = EquationModalProcessor.__new__(EquationModalProcessor)
    description, entity_info = equation._parse_equation_response(reply("\n"))
    assert description == FORMULA + "\n" + ROOTS
    assert entity_info["entity_name"] == "求根公式 (equation)"
