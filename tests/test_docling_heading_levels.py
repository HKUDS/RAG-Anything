"""Docling titles and section headers keep their heading level.

The section path of an image and the heading markers in multimodal context
are built from ``text_level``, which MinerU sets on headings. Docling marks
headings by label (``title``, ``section_header`` with ``level``) instead, so
the parser must translate them. Documents follow the Docling 2.x export shape.
"""

from types import SimpleNamespace

from raganything.modalprocessors import ContextConfig, ContextExtractor
from raganything.parser import DoclingParser
from raganything.utils import separate_content

PNG_BASE64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGP4z8AAAAMBAQDJ"
    "/pLvAAAAAElFTkSuQmCC"
)


def _text(label, orig, level=None):
    item = {
        "label": label,
        "orig": orig,
        "text": orig,
        "parent": {"$ref": "#/body"},
        "children": [],
        "prov": [{"page_no": 1}],
    }
    if level is not None:
        item["level"] = level
    return item


def _document():
    texts = [
        _text("title", "Field Report"),
        _text("section_header", "Methods", level=1),
        _text("text", "We measured flow at three sites."),
        _text("section_header", "Apparatus", level=2),
        _text("text", "The rig is shown below."),
        _text("section_header", "Results", level=1),
        _text("text", "Flow rose 12%."),
    ]
    picture = {
        "label": "picture",
        "parent": {"$ref": "#/body"},
        "children": [],
        "captions": [],
        "footnotes": [],
        "prov": [{"page_no": 1}],
        "image": {
            "mimetype": "image/png",
            "uri": f"data:image/png;base64,{PNG_BASE64}",
        },
    }
    body = [{"$ref": f"#/texts/{i}"} for i in range(5)]
    body.append({"$ref": "#/pictures/0"})
    body += [{"$ref": "#/texts/5"}, {"$ref": "#/texts/6"}]
    return {
        "body": {"self_ref": "#/body", "children": body},
        "groups": [],
        "texts": texts,
        "pictures": [picture],
        "tables": [],
    }


def _parse_pdf(tmp_path, monkeypatch):
    exported = SimpleNamespace(
        export_to_dict=lambda: _document(), export_to_markdown=lambda: ""
    )
    converter = SimpleNamespace(convert=lambda _: SimpleNamespace(document=exported))
    parser = DoclingParser()
    monkeypatch.setattr(parser, "_get_converter", lambda **kwargs: converter)
    source = tmp_path / "report.pdf"
    source.write_bytes(b"%PDF-1.4\n")
    return parser.parse_pdf(source, output_dir=str(tmp_path / "output"))


def test_headings_get_text_level(tmp_path, monkeypatch):
    items = _parse_pdf(tmp_path, monkeypatch)

    levels = {item["text"]: item.get("text_level") for item in items if "text" in item}
    assert levels == {
        "Field Report": 1,
        "Methods": 2,
        "We measured flow at three sites.": None,
        "Apparatus": 3,
        "The rig is shown below.": None,
        "Results": 2,
        "Flow rose 12%.": None,
    }


def test_image_section_path_follows_docling_headings(tmp_path, monkeypatch):
    items = _parse_pdf(tmp_path, monkeypatch)

    _, multimodal_items = separate_content(items)

    assert len(multimodal_items) == 1
    assert multimodal_items[0]["_section_path"] == (
        "Field Report > Methods > Apparatus"
    )


def test_context_marks_docling_headings(tmp_path, monkeypatch):
    items = _parse_pdf(tmp_path, monkeypatch)
    image_index = next(i for i, item in enumerate(items) if item["type"] == "image")
    extractor = ContextExtractor(ContextConfig(context_mode="page"))

    context = extractor.extract_context(
        items, {"page_idx": 0, "index": image_index}, "minerU"
    )

    assert "# Field Report" in context
    assert "## Methods" in context
    assert "### Apparatus" in context


def test_invalid_section_header_level_defaults_below_title():
    assert DoclingParser._docling_heading_level({"label": "section_header"}) == 2
    assert (
        DoclingParser._docling_heading_level({"label": "section_header", "level": 0})
        == 2
    )
    assert DoclingParser._docling_heading_level({"label": "text"}) is None
