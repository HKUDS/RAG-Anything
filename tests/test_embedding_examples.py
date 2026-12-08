import asyncio
import sys
from functools import partial
from types import SimpleNamespace
from unittest.mock import AsyncMock

import numpy as np
import pytest
from lightrag.llm.openai import openai_embed
from lightrag.utils import EmbeddingFunc

from examples.lmstudio_integration_example import LMStudioRAGIntegration
from examples.ollama_integration_example import OllamaRAGIntegration
from examples.vllm_integration_example import VLLMRAGIntegration


def test_partial_embedding_wrapper_accepts_forwarded_dimensions():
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
        return np.zeros((len(texts), embedding_dim), dtype=float)

    embedding_func = EmbeddingFunc(
        embedding_dim=4,
        max_token_size=32,
        send_dimensions=True,
        func=partial(
            fake_openai_embed,
            model="text-embedding-v4",
            api_key="test-key",
            base_url="https://example.com/v1",
        ),
    )

    result = asyncio.run(embedding_func(["hello", "world"]))

    assert result.shape == (2, 4)
    assert captured == {
        "texts": ["hello", "world"],
        "model": "text-embedding-v4",
        "api_key": "test-key",
        "base_url": "https://example.com/v1",
        "embedding_dim": 4,
        "max_token_size": 32,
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
