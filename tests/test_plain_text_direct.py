"""Tests for direct plain-text parsing (issue #331).

.txt/.md files are parsed straight into content blocks instead of being
rendered to PDF with ReportLab and re-parsed with the OCR pipeline.
"""

import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from raganything.parser import (  # noqa: E402
    DoclingParser,
    MineruParser,
    PaddleOCRParser,
    Parser,
)
from raganything.utils import separate_content  # noqa: E402

# Image references only become image blocks for real image files.
PNG = b"\x89PNG\r\n\x1a\n"


class TestTextToContentBlocks:
    """The block builder: paragraph splitting, headings, line endings."""

    def test_paragraphs_split_on_blank_lines(self, tmp_path):
        f = tmp_path / "doc.txt"
        f.write_text("First paragraph.\n\nSecond paragraph\nwith a wrapped line.\n")
        blocks = MineruParser().parse_text_file(f)
        assert [b["text"] for b in blocks] == [
            "First paragraph.",
            "Second paragraph\nwith a wrapped line.",
        ]
        assert all(b["type"] == "text" for b in blocks)

    def test_crlf_line_endings_still_split_paragraphs(self, tmp_path):
        # File path: text-mode open translates newlines, so this documents
        # the end-to-end behavior rather than the normalization itself.
        f = tmp_path / "doc.txt"
        f.write_bytes(b"First paragraph.\r\n\r\nSecond paragraph.\r\n")
        blocks = MineruParser().parse_text_file(f)
        assert [b["text"] for b in blocks] == ["First paragraph.", "Second paragraph."]

    def test_block_builder_accepts_raw_crlf_strings(self):
        # Direct string input skips text-mode newline translation; CRLF
        # paragraph breaks must still split, and no \r may leak into blocks.
        blocks = Parser._text_to_content_blocks("A.\r\n\r\nB.", is_markdown=False)
        assert [b["text"] for b in blocks] == ["A.", "B."]

    def test_all_blocks_carry_page_idx_zero(self, tmp_path):
        f = tmp_path / "doc.txt"
        f.write_text("One.\n\nTwo.\n\nThree.\n")
        blocks = MineruParser().parse_text_file(f)
        assert len(blocks) == 3
        assert all(b["page_idx"] == 0 for b in blocks)

    def test_markdown_headings_get_text_level(self, tmp_path):
        f = tmp_path / "doc.md"
        f.write_text("# Title\n\nBody paragraph.\n\n## Section\nSection body.\n")
        blocks = MineruParser().parse_text_file(f)
        assert blocks[0] == {
            "type": "text",
            "text": "Title",
            "text_level": 1,
            "page_idx": 0,
        }
        assert "text_level" not in blocks[1]
        assert blocks[2]["text_level"] == 2
        # A heading directly followed by text (no blank line) still becomes
        # its own block, with the text as a separate paragraph.
        assert blocks[3]["text"] == "Section body."

    def test_markdown_closing_hashes_stay_out_of_image_section_paths(self, tmp_path):
        (tmp_path / "diagram.png").write_bytes(PNG)
        document = tmp_path / "report.md"
        document.write_text(
            "# Report ####\n" "## Results\t### \t\n" "![Revenue chart](diagram.png)\n",
            encoding="utf-8",
        )

        blocks = MineruParser().parse_document(document)
        _, images = separate_content(blocks)

        assert [image["_section_path"] for image in images] == ["Report > Results"]

    @pytest.mark.parametrize(
        "title,expected",
        [
            ("Learning C#", "Learning C#"),
            (r"Escaped \###", r"Escaped \###"),
            ("Title ## suffix", "Title ## suffix"),
            ("Title ###\N{NO-BREAK SPACE}", "Title ###"),
            ("\N{NO-BREAK SPACE}###", "###"),
        ],
    )
    def test_markdown_heading_preserves_literal_hashes(self, tmp_path, title, expected):
        document = tmp_path / "report.md"
        document.write_text(f"## {title}\n", encoding="utf-8")

        assert MineruParser().parse_document(document) == [
            {"type": "text", "text": expected, "text_level": 2, "page_idx": 0}
        ]

    def test_markdown_heading_with_only_closing_hashes_adds_no_text(self, tmp_path):
        document = tmp_path / "report.md"
        document.write_text("## ###\n\nBody.\n", encoding="utf-8")

        assert MineruParser().parse_document(document) == [
            {"type": "text", "text": "Body.", "page_idx": 0}
        ]

    def test_txt_does_not_interpret_hash_as_heading(self, tmp_path):
        f = tmp_path / "doc.txt"
        f.write_text("# not a heading in plain text\n")
        blocks = MineruParser().parse_text_file(f)
        assert blocks[0]["text"] == "# not a heading in plain text"
        assert "text_level" not in blocks[0]

    def test_empty_file_yields_no_blocks(self, tmp_path):
        f = tmp_path / "doc.txt"
        f.write_text("\n\n  \n")
        assert MineruParser().parse_text_file(f) == []


class TestMarkdownCodeFences:
    @pytest.mark.parametrize(
        "opening,non_closing",
        [
            ("````", "```"),
            ("~~~~", "~~~"),
            ("```", "```python"),
            ("~~~", "~~~python"),
            ("```", "~~~"),
            ("~~~", "```"),
        ],
    )
    def test_non_closing_fence_keeps_headings_and_images_literal(
        self, tmp_path, opening, non_closing
    ):
        # Only real image files (extension and signature) become image blocks.
        image = tmp_path / "diagram.png"
        image.write_bytes(PNG)
        code = (
            f"{opening}markdown\n{non_closing}\n"
            f"# Example heading\n\n![Example](diagram.png)\n{opening}"
        )
        f = tmp_path / "doc.md"
        f.write_text(f"{code}\n\n# Real heading\n\n![Real](diagram.png)\n")

        blocks = MineruParser().parse_text_file(f)

        assert blocks == [
            {"type": "text", "text": code, "page_idx": 0},
            {"type": "text", "text": "Real heading", "text_level": 1, "page_idx": 0},
            {
                "type": "image",
                "img_path": str(image.resolve()),
                "img_caption": ["Real"],
                "img_footnote": [],
                "page_idx": 0,
            },
        ]

    def test_inline_triple_backticks_do_not_open_a_fence(self, tmp_path):
        (tmp_path / "diagram.png").write_bytes(PNG)
        document = tmp_path / "doc.md"
        document.write_text(
            "```pip install x``` installs it.\n\n## Usage\n\n![Chart](diagram.png)\n"
        )

        blocks = MineruParser().parse_text_file(document)

        assert [block["type"] for block in blocks] == ["text", "text", "image"]
        assert blocks[0]["text"] == "```pip install x``` installs it."
        assert blocks[1]["text_level"] == 2

    @pytest.mark.parametrize("marker", ["`", "~"])
    def test_longer_closing_fence_with_whitespace_is_accepted(self, marker):
        code = f"{marker * 4}markdown\n# Literal\n  {marker * 5}"
        blocks = Parser._text_to_content_blocks(
            f"{code} \t\n# Heading", is_markdown=True
        )
        assert blocks == [
            {"type": "text", "text": code, "page_idx": 0},
            {"type": "text", "text": "Heading", "text_level": 1, "page_idx": 0},
        ]

    @pytest.mark.parametrize("marker", ["`", "~"])
    def test_shorter_fence_does_not_close_unterminated_block(self, marker):
        code = f"{marker * 4}markdown\n{marker * 3}\n# Still literal"
        assert Parser._text_to_content_blocks(code, is_markdown=True) == [
            {"type": "text", "text": code, "page_idx": 0}
        ]


class TestEncodingHandling:
    def test_gbk_fallback(self, tmp_path):
        f = tmp_path / "doc.txt"
        f.write_bytes("涡轮叶片检测报告。".encode("gbk"))
        blocks = MineruParser().parse_text_file(f)
        assert blocks[0]["text"] == "涡轮叶片检测报告。"

    def test_utf8_bom_is_stripped(self, tmp_path):
        f = tmp_path / "doc.txt"
        f.write_bytes("﻿First paragraph.".encode("utf-8"))
        blocks = MineruParser().parse_text_file(f)
        assert blocks[0]["text"] == "First paragraph."

    def test_cp1252_punctuation_is_not_read_as_latin1(self, tmp_path):
        # GBK rejects these bytes, and latin-1 would accept them as C1
        # control characters, so cp1252 has to be tried before latin-1.
        text = "\u201cQuoted\u201d text \u2013 costs 5 \u20ac."
        f = tmp_path / "doc.txt"
        f.write_bytes(text.encode("cp1252"))
        blocks = MineruParser().parse_text_file(f)
        assert blocks[0]["text"] == text

    def test_latin1_still_reads_what_cp1252_cannot(self, tmp_path):
        # 0x81 is undefined in cp1252 and starts no valid GBK pair here.
        f = tmp_path / "doc.txt"
        f.write_bytes(b"caf\xe9 \x81 menu")
        blocks = MineruParser().parse_text_file(f)
        assert blocks[0]["text"] == "caf\u00e9 \x81 menu"

    @pytest.mark.parametrize(
        "encoding", ["utf-16-le", "utf-16-be", "utf-32-le", "utf-32-be"]
    )
    @pytest.mark.parametrize(
        "parser_cls", [MineruParser, DoclingParser, PaddleOCRParser]
    )
    @pytest.mark.parametrize("suffix", [".txt", ".md"])
    def test_unicode_with_bom(self, tmp_path, encoding, parser_cls, suffix):
        text = "# Bericht\n\nErster Absatz.\n\nZweiter Absatz \u00fcber M\u00fcller \U0001f680.\n"
        f = tmp_path / f"doc{suffix}"
        f.write_bytes(("\ufeff" + text).encode(encoding))
        blocks = parser_cls().parse_document(f)
        assert [(b["text"], b.get("text_level")) for b in blocks] == [
            ("Bericht", 1) if suffix == ".md" else ("# Bericht", None),
            ("Erster Absatz.", None),
            ("Zweiter Absatz \u00fcber M\u00fcller \U0001f680.", None),
        ]

    @pytest.mark.parametrize(
        "encoding", ["utf-8-sig", "utf-16-le", "utf-16-be", "utf-32-le", "utf-32-be"]
    )
    @pytest.mark.parametrize("text", ["", "A"])
    def test_short_bom_marked_files(self, tmp_path, encoding, text):
        f = tmp_path / "doc.txt"
        prefix = "" if encoding == "utf-8-sig" else "\ufeff"
        f.write_bytes((prefix + text).encode(encoding))

        blocks = MineruParser().parse_text_file(f)

        assert blocks == (
            [{"type": "text", "text": "A", "page_idx": 0}] if text else []
        )

    @pytest.mark.parametrize("text", ["\x00A", "\x00AB"])
    def test_utf16_le_starting_with_null_when_utf32_is_invalid(self, tmp_path, text):
        f = tmp_path / "doc.txt"
        f.write_bytes(("\ufeff" + text).encode("utf-16-le"))

        assert MineruParser().parse_text_file(f) == [
            {"type": "text", "text": text, "page_idx": 0}
        ]


class TestNoPdfRoundTrip:
    """The point of the change: text formats must never touch the PDF path."""

    @pytest.mark.parametrize("parser_cls", [MineruParser, PaddleOCRParser])
    def test_parse_document_routes_text_without_pdf_conversion(
        self, tmp_path, monkeypatch, parser_cls
    ):
        f = tmp_path / "doc.txt"
        f.write_text("Direct content.\n")

        def fail(*args, **kwargs):
            raise AssertionError("text parsing must not render a PDF")

        monkeypatch.setattr(Parser, "convert_text_to_pdf", classmethod(fail))
        monkeypatch.setattr(parser_cls, "parse_pdf", fail, raising=False)

        blocks = parser_cls().parse_document(f)
        assert blocks == [{"type": "text", "text": "Direct content.", "page_idx": 0}]

    def test_rejects_non_text_extension(self, tmp_path):
        f = tmp_path / "doc.csv"
        f.write_text("a,b\n")
        with pytest.raises(ValueError):
            MineruParser().parse_text_file(f)

    def test_missing_file_raises(self, tmp_path):
        with pytest.raises(FileNotFoundError):
            MineruParser().parse_text_file(tmp_path / "absent.txt")


class TestMarkdownImageTargets:
    @pytest.mark.parametrize(
        "text",
        [
            "`![literal](local.png)`",
            "``a ` ![literal](local.png)``",
            "`example\n![literal](local.png)\ncontinued`",
            r"\![literal](local.png)",
            r"\\\![literal](local.png)",
            r"`a \![literal](local.png)`",
            r"\``![literal](local.png)`",
            r"\\`![literal](local.png)`",
            "  `example\n\t![literal](local.png)\ncontinued`",
        ],
    )
    def test_literal_image_syntax_stays_text(self, tmp_path, text):
        (tmp_path / "local.png").write_bytes(PNG)
        document = tmp_path / "doc.md"
        document.write_text(text, encoding="utf-8")

        assert MineruParser().parse_text_file(document) == [
            {"type": "text", "text": text, "page_idx": 0}
        ]

    @pytest.mark.parametrize(
        "prefix",
        ["`unclosed ", r"\`escaped ", r"\\", "``unclosed ` ", r"`a \` "],
    )
    def test_unmatched_or_escaped_backticks_do_not_hide_images(self, tmp_path, prefix):
        image = tmp_path / "local.png"
        image.write_bytes(PNG)
        document = tmp_path / "doc.md"
        document.write_text(f"{prefix}![Real](local.png)", encoding="utf-8")

        blocks = MineruParser().parse_text_file(document)
        assert blocks[0]["text"] == f"{prefix}Real"
        assert blocks[1]["type"] == "image"
        assert blocks[1]["img_path"] == str(image.resolve())

    def test_real_image_next_to_code_and_escaped_reference(self, tmp_path):
        image = tmp_path / "local.png"
        image.write_bytes(PNG)
        document = tmp_path / "doc.md"
        text = r"`![code](local.png)` \![escaped](local.png) and ![Real](local.png)"
        document.write_text(text, encoding="utf-8")

        blocks = MineruParser().parse_text_file(document)
        assert (
            blocks[0]["text"] == r"`![code](local.png)` \![escaped](local.png) and Real"
        )
        assert [b["img_caption"] for b in blocks if b["type"] == "image"] == [["Real"]]

    def test_multiline_code_keeps_real_images_before_and_after_it(self, tmp_path):
        (tmp_path / "local.png").write_bytes(PNG)
        document = tmp_path / "doc.md"
        document.write_text(
            "![Before](local.png) `example\n  ![code](local.png)\n"
            "end` ![After](local.png)",
            encoding="utf-8",
        )

        blocks = MineruParser().parse_text_file(document)
        assert blocks[0]["text"] == "Before `example\n  ![code](local.png)\nend` After"
        assert [b["img_caption"] for b in blocks if b["type"] == "image"] == [
            ["Before"],
            ["After"],
        ]

    @pytest.mark.parametrize("boundary", ["\n\n", "\n# Heading\n", "\n```\nx\n```\n"])
    def test_code_spans_do_not_cross_block_boundaries(self, tmp_path, boundary):
        (tmp_path / "local.png").write_bytes(PNG)
        document = tmp_path / "doc.md"
        document.write_text(
            f"`unclosed{boundary}![Real](local.png) `", encoding="utf-8"
        )

        blocks = MineruParser().parse_text_file(document)
        assert [b["img_caption"] for b in blocks if b["type"] == "image"] == [["Real"]]

    @pytest.mark.parametrize(
        "filename,target",
        [
            ("figure 1.png", "figure%201.png"),
            ("图表.png", "%E5%9B%BE%E8%A1%A8.png"),
            ("100%.png", "100%25.png"),
            ("figure#1.png", "figure%231.png"),
            ("figure#1.png", "figure#1.png"),
            ("figure#1.png", "figure%231.png?v=2#preview"),
            ("figure 1.png", "<figure%201.png?rev=4>"),
            ("plain.png", "plain.png#preview"),
            ("figure%20literal.png", "figure%2520literal.png"),
            ("a%2Bb.png", "a%2Bb.png"),
            ("figure%20literal.png", "figure%20literal.png"),
            ("plot+1.png", "plot+1.png"),
            ("plain.png", "plain.png"),
            ("figure 1.png", "<figure%201.png>"),
            ("Screenshot (1).png", "<Screenshot (1).png>"),
            ("image(1).png", "image(1).png"),
            ("figure (1).png", "figure%20(1).png"),
        ],
    )
    def test_local_image_targets_resolve_to_file(self, tmp_path, filename, target):
        image = tmp_path / filename
        image.write_bytes(PNG)
        document = tmp_path / "doc.md"
        document.write_text(f'![Figure]({target} "Figure%20title")\n', encoding="utf-8")

        assert MineruParser().parse_text_file(document) == [
            {
                "type": "image",
                "img_path": str(image.resolve()),
                "img_caption": ["Figure", "Figure%20title"],
                "img_footnote": [],
                "page_idx": 0,
            }
        ]

    def test_absolute_encoded_image_target_is_not_joined_to_source_dir(self, tmp_path):
        image = tmp_path / "figure 1.png"
        image.write_bytes(PNG)
        source_dir = tmp_path / "docs"
        source_dir.mkdir()
        document = source_dir / "doc.md"
        target = image.as_posix().replace(" ", "%20")
        document.write_text(f"![Figure]({target})", encoding="utf-8")

        blocks = MineruParser().parse_text_file(document)

        assert blocks[0]["type"] == "image"
        assert blocks[0]["img_path"] == str(image.resolve())

    def test_parenthesized_target_inside_a_sentence(self, tmp_path):
        # The destination ends at its own closing parenthesis, so text in
        # parentheses later on the same line is not swallowed into it.
        image = tmp_path / "image(1).png"
        image.write_bytes(PNG)
        document = tmp_path / "doc.md"
        document.write_text(
            "See ![plot](image(1).png) (details below).", encoding="utf-8"
        )

        assert MineruParser().parse_text_file(document) == [
            {"type": "text", "text": "See plot (details below).", "page_idx": 0},
            {
                "type": "image",
                "img_path": str(image.resolve()),
                "img_caption": ["plot"],
                "img_footnote": [],
                "page_idx": 0,
            },
        ]

    def test_title_with_parentheses(self, tmp_path):
        image = tmp_path / "plot.png"
        image.write_bytes(PNG)
        document = tmp_path / "doc.md"
        document.write_text('![plot](plot.png "Figure (a)")', encoding="utf-8")

        blocks = MineruParser().parse_text_file(document)

        assert blocks[0]["img_path"] == str(image.resolve())
        assert blocks[0]["img_caption"] == ["plot", "Figure (a)"]

    @pytest.mark.parametrize(
        "target",
        [
            "missing%20image.png",
            "https://example.com/figure%201.png",
            "<missing (1).png>",
        ],
    )
    def test_unresolved_image_targets_remain_literal(self, tmp_path, target):
        text = f"![Figure]({target})"
        document = tmp_path / "doc.md"
        document.write_text(text, encoding="utf-8")

        assert MineruParser().parse_text_file(document) == [
            {"type": "text", "text": text, "page_idx": 0}
        ]


class TestMarkdownImageAltIsSingleLine:
    """Alt text never spans lines, so scanning stays linear and per-line."""

    def test_unclosed_alt_does_not_swallow_next_line_image(self, tmp_path):
        (tmp_path / "real.png").write_bytes(b"\x89PNG\r\n\x1a\nfake")
        md = tmp_path / "doc.md"
        md.write_text("intro ![broken alt\n![real](real.png) after\n", encoding="utf-8")

        blocks = MineruParser().parse_text_file(md)

        images = [b for b in blocks if b["type"] == "image"]
        assert [img["img_caption"] for img in images] == [["real"]]

    def test_unclosed_alt_on_many_lines_stays_fast(self, tmp_path):
        md = tmp_path / "pathological.md"
        md.write_text("![a\n" * 10000, encoding="utf-8")

        start = time.perf_counter()
        MineruParser().parse_text_file(md)

        # Quadratic scanning took seconds here; linear scanning takes ~10 ms.
        assert time.perf_counter() - start < 1.0
