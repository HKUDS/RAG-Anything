# RAG-Anything on Ascend

This example connects RAG-Anything 1.3.1 to two model services running on
Ascend. It sends text completion requests to an OpenAI-compatible chat
server and sends vector requests to the deployment's binary embedding service.
The RAG client, retrieval, and local index can run on a CPU host that can
reach both services.

## 1. Prepare the model services

- On the Ascend host, install the driver, firmware and CANN version required
  by the model runtime for your device. Run `npu-smi info` to verify device
  visibility. If serving chat with vLLM Ascend, follow its
  [device-specific quick start](https://docs.vllm.ai/projects/ascend/en/latest/getting_started/quick_start.html)
  and use an image and model supported by your device. Record the deployed
  image digest, driver and CANN versions when collecting run evidence.
- Expose the served chat model through `POST /v1/chat/completions` and note
  the served model name. The model must return text for entity extraction
  as well as for the final answer.
- Start the deployment's vector encoder on its configured Ascend device. Its
  `GET /healthz` must return `status: "ready"`, a nonempty `identity`, and
  integer `dimensions`. Its authenticated `POST /encode` must accept
  `{"texts": ["..."], "query": false}` with the `X-API-Key` header. The
  response body contains row-major little-endian float32 values and has
  `X-Embedding-Rows`, `X-Embedding-Dimensions`, and
  `X-Embedding-Identity` response headers. Query requests set `query` to
  `true`, preserving the encoder's distinct document and query modes.

Keep the service endpoints on your deployment network. Use the model names,
keys, and encoder token limit from that deployment. The example connects to
existing services and assumes the model weights are already provisioned.

## 2. Install the RAG client

Run this from the root of the Ascend branch or tag checkout. Use a separate
Python 3.11 environment to keep the client dependencies independent of the
CANN and PyTorch packages in the model servers.

```sh
python3.11 -m venv .venv
. .venv/bin/activate
python -m pip install -r examples/ascend/requirements.txt -e .
```

The requirements pin LightRAG to 1.4.16 and retain a compatible version of
the MinerU dependency declared by RAG-Anything 1.3.1. The example inserts
pre-parsed text and requires no parser model weights. LightRAG may download
tokenizer data on the first run, so pre-populate its tiktoken cache for an
offline client.

## 3. Run the smoke test

Set `ASCEND_EMBEDDING_API_KEY` in the environment from your deployment's secret
store. Set `ASCEND_CHAT_API_KEY` if the chat service requires a bearer token.
Fill the following variables using the actual service settings before running:

```sh
python examples/ascend/smoke.py \
  --chat-url "$ASCEND_CHAT_URL" \
  --chat-model "$ASCEND_CHAT_MODEL" \
  --embedding-url "$ASCEND_EMBEDDING_URL" \
  --embedding-max-tokens "$ASCEND_EMBEDDING_MAX_TOKENS"
```

Set `ASCEND_CHAT_URL` to the chat API base including `/v1`, and
`ASCEND_EMBEDDING_URL` to the base hosting `/healthz` and `/encode`.
Set `ASCEND_EMBEDDING_MAX_TOKENS` to the encoder's per-input limit.

The script creates a temporary index, inserts a synthetic text fixture, checks
that retrieval returns its unique verification code, and checks that the
generated answer contains the same code. A passing run prints
`ASCEND_SMOKE_OK` and exits with status zero. For device evidence, pair that
output and `git rev-parse HEAD` with device and model-service logs from the same
run. The smoke covers text indexing, vector retrieval, and generation.
