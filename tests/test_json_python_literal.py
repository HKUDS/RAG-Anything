import pytest

from raganything.modalprocessors import BaseModalProcessor

EXPECTED = {
    "detailed_description": "A bar chart of Q3 revenue, it's up 12%",
    "entity_info": {
        "entity_name": "Q3 revenue chart",
        "entity_type": "image",
        "summary": "Revenue by region",
    },
}


# Small local models (e.g. via Ollama) often answer with a Python dict repr
# instead of JSON: single quotes, escaped apostrophes, True/None.
@pytest.mark.parametrize("fenced", [False, True])
def test_single_quoted_python_dict_is_parsed(fenced):
    processor = BaseModalProcessor.__new__(BaseModalProcessor)
    response = (
        "{'detailed_description': 'A bar chart of Q3 revenue, it\\'s up 12%', "
        "'entity_info': {'entity_name': 'Q3 revenue chart', "
        "'entity_type': 'image', 'summary': 'Revenue by region'}}"
    )
    if fenced:
        response = f"```json\n{response}\n```"

    assert processor._robust_json_parse(response) == EXPECTED


def test_python_literal_with_none_and_true_values():
    processor = BaseModalProcessor.__new__(BaseModalProcessor)
    response = (
        "Here is the analysis: {'detailed_description': 'Table', "
        "'entity_info': {'entity_name': 'T1', 'entity_type': 'table', "
        "'summary': 'rows', 'has_header': True, 'caption': None}}"
    )

    result = processor._robust_json_parse(response)

    assert result["entity_info"]["entity_name"] == "T1"
    assert result["entity_info"]["has_header"] is True
    assert result["entity_info"]["caption"] is None
