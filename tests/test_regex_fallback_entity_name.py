import pytest

from raganything.modalprocessors import (
    BaseModalProcessor,
    EquationModalProcessor,
    ImageModalProcessor,
)


def processor(cls):
    return cls.__new__(cls)


TRUNCATED = [
    '{"detailed_description": "A bar chart of revenue by quarter", "entity_info": {"entity_na',
    '{"detailed_description": "A photo of a bridge at night", "entity_info": {',
]


def test_regex_fallback_keeps_found_entity_name():
    result = processor(BaseModalProcessor)._robust_json_parse(
        '{"detailed_description": "chart", "entity_info": {"entity_name": "Revenue",'
        ' "entity_type": "image", "summary": "rev'
    )
    assert result["entity_info"]["entity_name"] == "Revenue"


def test_truncated_responses_get_distinct_entity_names():
    image = processor(ImageModalProcessor)
    results = [image._parse_response(r) for r in TRUNCATED]
    assert results[0][0] == "A bar chart of revenue by quarter"
    assert results[0][1]["entity_name"] != results[1][1]["entity_name"]

    equation = processor(EquationModalProcessor)
    names = {equation._parse_equation_response(r)[1]["entity_name"] for r in TRUNCATED}
    assert len(names) == 2


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (r"Titled \"Revenue\" by quarter", 'Titled "Revenue" by quarter'),
        (r"a \\\"b\" c", r'a \\"b" c'),
        (r"ends with a backslash \\", r"ends with a backslash \\"),
        (r"x = \frac{\theta}{2}", r"x = \frac{\theta}{2}"),
        (r"1 & 0 \\ 0 & 1", r"1 & 0 \\ 0 & 1"),
    ],
    ids=[
        "escaped-quote",
        "backslash-then-quote",
        "trailing-backslash",
        "latex",
        "latex-row-break",
    ],
)
def test_regex_fallback_reads_escaped_description(value, expected):
    result = processor(BaseModalProcessor)._robust_json_parse(
        '{"detailed_description": "' + value + '", "entity_info": {"entity_na'
    )
    assert result["detailed_description"] == expected


def test_regex_fallback_reads_complete_reply_with_latex():
    # \pi is not a valid JSON escape and strategy 3 turns \" into \\", so no JSON
    # strategy parses this reply and the regex fallback reads it
    result = processor(BaseModalProcessor)._robust_json_parse(
        r'{"detailed_description": "The \"Euler\" identity e^{i\pi} + 1 = 0",'
        r' "entity_info": {"entity_name": "\"Euler\" identity", "entity_type":'
        r' "equation", "summary": "The \"most beautiful\" equation, with \pi"}}'
    )
    assert result == {
        "detailed_description": r'The "Euler" identity e^{i\pi} + 1 = 0',
        "entity_info": {
            "entity_name": '"Euler" identity',
            "entity_type": "equation",
            "summary": r'The "most beautiful" equation, with \pi',
        },
    }


def test_non_json_latex_commands_are_not_python_string_escapes():
    result = processor(BaseModalProcessor)._robust_json_parse(
        r'{"detailed_description": "Plot \"A\" uses \alpha, \theta, \varphi and \pi",'
        r' "entity_info": {"entity_name": "Plot A"}}'
    )
    assert (
        result["detailed_description"]
        == r'Plot "A" uses \alpha, \theta, \varphi and \pi'
    )


DRAFT = (
    '{"detailed_description": "draft: maybe a map", "entity_info": {"entity_name":'
    ' "Draft", "entity_type": "draft", "summary": "draft summary"}}'
)
# No JSON strategy can read this reply, see the LaTeX test above
FINAL = (
    r'{"detailed_description": "The \"Euler\" identity e^{i\pi} + 1 = 0",'
    r' "entity_info": {"entity_name": "Euler identity", "entity_type": "equation",'
    r' "summary": "A famous equation, with \pi"}}'
)


@pytest.mark.parametrize(
    "reasoning",
    [
        f"<think>{DRAFT}</think>",
        f"\n<THINKING>\nFirst try:\n{DRAFT}\n</THINKING>\n\n",
        f"<think>short</think>\n<think>{DRAFT}</think>\n",
    ],
    ids=["think", "thinking", "two-blocks"],
)
def test_regex_fallback_ignores_drafts_in_leading_reasoning(reasoning):
    equation = processor(EquationModalProcessor)
    description, entity = equation._parse_equation_response(reasoning + FINAL)
    assert description == r'The "Euler" identity e^{i\pi} + 1 = 0'
    assert entity == {
        "entity_name": "Euler identity (equation)",
        "entity_type": "equation",
        "summary": r"A famous equation, with \pi",
    }


def test_regex_fallback_does_not_fill_a_truncated_reply_from_the_reasoning():
    reply = '{"detailed_description": "A photo of a bri'
    description, entity = processor(ImageModalProcessor)._parse_response(
        f"<think>{DRAFT}</think>{reply}"
    )
    assert description == reply
    assert entity["summary"] == reply


def test_regex_fallback_keeps_literal_think_tags_in_the_answer():
    text = "A prompt with <think>plan</think> before the answer"
    result = processor(BaseModalProcessor)._robust_json_parse(
        f'<think>{DRAFT}</think>{{"detailed_description": "{text}", "entity_info": {{"en'
    )
    assert result["detailed_description"] == text
