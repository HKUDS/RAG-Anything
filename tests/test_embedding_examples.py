import asyncio
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import numpy as np
import pytest
from lightrag.llm.openai import openai_embed

from examples import raganything_example
from examples.lmstudio_integration_example import LMStudioRAGIntegration
from examples.ollama_integration_example import OllamaRAGIntegration
from examples.vllm_integration_example import VLLMRAGIntegration


@pytest.mark.parametrize("send_dimensions", [None, "false", "true"])
def test_openai_example_embedding_dimensions(monkeypatch, send_dimensions):
    monkeypatch.setenv("EMBEDDING_DIM", "4")
    monkeypatch.setenv("EMBEDDING_MODEL", "text-embedding-v4")
    if send_dimensions is None:
        monkeypatch.delenv("EMBEDDING_SEND_DIM", raising=False)
    else:
        monkeypatch.setenv("EMBEDDING_SEND_DIM", send_dimensions)
    captured = {}

    async def fake_openai_embed(
        texts,
        model,
        api_key,
        base_url=None,
        embedding_dim=None,
        max_token_size=None,
    ):
        captured["texts"] = texts
        captured["model"] = model
        captured["api_key"] = api_key
        captured["base_url"] = base_url
        captured["embedding_dim"] = embedding_dim
        captured["max_token_size"] = max_token_size
        return np.zeros((len(texts), 4), dtype=float)

    monkeypatch.setattr(openai_embed, "func", fake_openai_embed)
    rag = Mock(return_value=AsyncMock())
    monkeypatch.setattr(raganything_example, "RAGAnything", rag)
    asyncio.run(
        raganything_example.process_with_rag(
            "sample.pdf", "output", "test-key", "https://example.com/v1"
        )
    )
    embedding_func = rag.call_args.kwargs["embedding_func"]

    result = asyncio.run(embedding_func(["hello", "world"]))

    assert result.shape == (2, 4)
    assert captured == {
        "texts": ["hello", "world"],
        "model": "text-embedding-v4",
        "api_key": "test-key",
        "base_url": "https://example.com/v1",
        "embedding_dim": 4 if send_dimensions == "true" else None,
        "max_token_size": 8192,
    }


def test_ollama_embedding_wrapper_returns_array(monkeypatch):
    vectors = [[0.1, 0.2], [0.3, 0.4]]
    client = SimpleNamespace(
        embed=AsyncMock(return_value=SimpleNamespace(embeddings=vectors))
    )
    monkeypatch.setitem(
        sys.modules, "ollama", SimpleNamespace(AsyncClient=lambda **_: client)
    )
    integration = OllamaRAGIntegration()
    integration.embedding_dim = 2

    result = asyncio.run(integration._make_embedding_func()(["hello", "world"]))

    assert isinstance(result, np.ndarray)
    np.testing.assert_allclose(result, vectors)
    client.embed.assert_awaited_once_with(
        model=integration.embedding_model, input=["hello", "world"]
    )


@pytest.mark.parametrize(
    "integration_class", [LMStudioRAGIntegration, VLLMRAGIntegration]
)
def test_openai_compatible_embedding_wrappers_return_arrays(
    monkeypatch, integration_class
):
    embedding_func = integration_class().embedding_func_factory()
    dimensions = embedding_func.embedding_dim
    vectors = np.arange(2 * dimensions).reshape(2, dimensions)
    embed = AsyncMock(return_value=vectors)
    monkeypatch.setattr(openai_embed, "func", embed)
    monkeypatch.setattr(openai_embed, "embedding_dim", dimensions)

    result = asyncio.run(embedding_func(["hello", "world"]))

    assert result is vectors
    embed.assert_awaited_once()
    assert embed.await_args.kwargs["max_token_size"] == 8192
