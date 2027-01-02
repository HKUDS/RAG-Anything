"""The layout settings of MarkdownConfig reach the WeasyPrint PDF."""

import pytest

pytest.importorskip("weasyprint")
pypdf = pytest.importorskip("pypdf")

from raganything.enhanced_markdown import EnhancedMarkdownConverter, MarkdownConfig

INCH = 72  # PDF points

# Without the padding of the default CSS, text starts right at the page margin.
NO_PADDING = "body { margin: 0; padding: 0; }"


def _layout(tmp_path, **settings):
    """Page size, left edge of the text and line spacing, in points."""
    output = tmp_path / "out.pdf"
    converter = EnhancedMarkdownConverter(MarkdownConfig(**settings))
    assert converter.convert_markdown_to_pdf(
        "first  \nsecond", str(output), method="weasyprint"
    )

    page = pypdf.PdfReader(output).pages[0]
    positions = {}

    def visitor(text, cm, tm, font, font_size):
        if text.strip():
            x, y = tm[4], tm[5]
            positions[text.strip()] = (
                x * cm[0] + y * cm[2] + cm[4],
                x * cm[1] + y * cm[3] + cm[5],
            )

    page.extract_text(visitor_text=visitor)
    left, first_y = positions["first"]
    size = (float(page.mediabox.width), float(page.mediabox.height))
    return size, left, first_y - positions["second"][1]


def test_page_and_text_settings_are_applied(tmp_path):
    size, left, line_spacing = _layout(
        tmp_path,
        page_size="Letter",
        margin="0.5in",
        font_size="10pt",
        line_height="2",
        custom_css=NO_PADDING,
    )

    assert size == pytest.approx((8.5 * INCH, 11 * INCH), abs=0.1)
    assert left == pytest.approx(0.5 * INCH, abs=0.1)
    assert line_spacing == pytest.approx(20, abs=0.1)


def test_documented_defaults_are_applied(tmp_path):
    size, left, line_spacing = _layout(tmp_path, custom_css=NO_PADDING)

    assert size == pytest.approx((595.28, 841.89), abs=0.1)  # A4
    assert left == pytest.approx(INCH, abs=0.1)
    assert line_spacing == pytest.approx(12 * 1.5, abs=0.1)


def test_settings_override_the_default_css(tmp_path):
    _, _, line_spacing = _layout(tmp_path, font_size="10pt", line_height="3")

    assert line_spacing == pytest.approx(30, abs=0.1)


def test_table_and_image_settings_are_applied():
    converter = EnhancedMarkdownConverter(
        MarkdownConfig(image_max_width="60%", table_style="width: 50%;")
    )
    html = converter._process_markdown_content("text")

    assert "img { max-width: 60%; }" in html
    assert "table { width: 50%; }" in html


@pytest.mark.parametrize("source", ["custom_css", "css_file"])
def test_own_css_wins_over_the_settings(source, tmp_path):
    css = NO_PADDING + "@page { margin: 2in }"
    if source == "css_file":
        path = tmp_path / "own.css"
        path.write_text(css, encoding="utf-8")
        css = str(path)

    size, left, _ = _layout(
        tmp_path, page_size="Letter", margin="0.5in", **{source: css}
    )

    assert size == pytest.approx((8.5 * INCH, 11 * INCH), abs=0.1)
    assert left == pytest.approx(2 * INCH, abs=0.1)
