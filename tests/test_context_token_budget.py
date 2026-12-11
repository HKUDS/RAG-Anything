"""Regression tests for the document context token limit."""

import re

import pytest
from tiktoken import Encoding

from raganything.modalprocessors import ContextConfig, ContextExtractor


class WordTokenizer:
    """Count words and a run of punctuation as separate tokens."""

    def encode(self, text):
        return re.findall(r"\w+|[^\w\s]+", text)

    def decode(self, tokens):
        return " ".join(tokens)


def test_context_truncation_counts_ellipsis_toward_limit():
    extractor = ContextExtractor(ContextConfig(max_context_tokens=5))

    assert extractor.extract_context("abcdefgh", {}, "text") == "ab..."


@pytest.mark.parametrize(
    ("budget", "expected"), [(1, ["alpha"]), (2, ["alpha", "..."])]
)
def test_context_truncation_counts_the_complete_tokenized_result(budget, expected):
    tokenizer = WordTokenizer()
    extractor = ContextExtractor(
        ContextConfig(max_context_tokens=budget), tokenizer=tokenizer
    )

    result = extractor.extract_context("alpha beta gamma", {}, "text")

    assert tokenizer.encode(result) == expected


def test_context_truncation_allows_the_marker_to_merge_with_text():
    ranks = {bytes([value]): value for value in range(256)}
    for token in (b"fo", b"foo", b"foo.", b"foo..", b"foo..."):
        ranks[token] = len(ranks)
    tokenizer = Encoding(
        name="context-test",
        pat_str=r"(?s:.+)",
        mergeable_ranks=ranks,
        special_tokens={},
    )
    extractor = ContextExtractor(ContextConfig(max_context_tokens=1), tokenizer)

    assert extractor.extract_context("foox", {}, "text") == "foo..."


@pytest.mark.parametrize(
    ("budget", "text", "expected"),
    [
        (0, "abcdefgh", ""),
        (2, "abcdefgh", "ab"),
        (3, "abcdefgh", "abc"),
        (5, "abcde", "abcde"),
        (6, "abcde. Next sentence.", "abcde."),
        (6, "abcde\nNext line.", "abcde"),
    ],
)
def test_context_truncation_preserves_limits_and_boundaries(budget, text, expected):
    extractor = ContextExtractor(ContextConfig(max_context_tokens=budget))

    assert extractor.extract_context(text, {}, "text") == expected
