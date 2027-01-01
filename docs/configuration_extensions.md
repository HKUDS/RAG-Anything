# Model, parser and ingestion options

## Existing LightRAG instances

`RAGAnything(lightrag=existing_rag)` inherits that instance's LLM and embedding
functions. Explicit `llm_model_func` and `embedding_func` arguments take priority.
Provide a separate `vision_model_func` when the inherited model cannot accept
images. Requesting an image/table/equation/generic description without a callable
model raises a configuration error; it does not mark raw metadata as a successful
model description. `check_mineru_installation()` remains a deprecated alias for
`check_parser_installation()`.

## Per-call parser selection

`process_document_complete_lightrag_api(..., parser="docling")` selects a parser
for that call. Concurrent calls can use different parsers and the configured
default is unchanged. For Office files, MinerU applies the selected `parse_method`
to the PDF produced by LibreOffice.

The method returns `False` if LightRAG reports that this submission failed
before the call returns. A busy pipeline can queue the document and return
`True` while indexing is still pending. Check the document status before
assuming the content is available for retrieval.

## Embedding dimensions in OpenAI-compatible examples

Set `EMBEDDING_DIM` to the size of each vector. For an endpoint that accepts
a `dimensions` request parameter, also set `EMBEDDING_SEND_DIM=true` to request
that size. The examples omit the parameter by default. Use a fresh index when
changing vector dimensions.

## Reranking retrieved chunks

Pass an async `rerank_model_func` in `lightrag_kwargs` when creating
`RAGAnything`. LightRAG uses it to reorder retrieved text chunks before building
the answer context. For example, set `COHERE_API_KEY` in your environment to use
LightRAG's Cohere adapter with your existing LLM and embedding functions:

```python
from lightrag.rerank import cohere_rerank
from raganything import RAGAnything

rag = RAGAnything(
    llm_model_func=llm,
    embedding_func=embeddings,
    lightrag_kwargs={"rerank_model_func": cohere_rerank},
)
await rag.process_document_complete(file_path="handbook.pdf")
answer = await rag.aquery("How do I request leave?", mode="naive", enable_rerank=True)
```

Use `enable_rerank=False` on an individual query to skip the reranker.
If you pass an existing `LightRAG` instance to `RAGAnything`, configure
`rerank_model_func` on that instance when you create it.

## ASR

`RAGAnythingConfig(asr_mode="local")` keeps faster-whisper as the default.
`asr_model` and `asr_language` select the model and language. The existing
`WHISPER_MODEL` and `WHISPER_LANGUAGE` environment variables remain supported.

For `asr_mode="online"`, configure `asr_base_url`, `asr_model` and supply
`asr_api_key` at runtime. This calls an OpenAI-compatible
`/audio/transcriptions` endpoint requesting `verbose_json`; the endpoint must
return a JSON transcription containing `text` or `segments`. A model with only
plain JSON/text support needs a custom adapter. Online ASR does not require
faster-whisper. Video still needs its scene and media dependencies.

```python
async def transcribe(audio_path, language=None, model=None):
    return [{"start": 0.0, "end": 2.5, "text": "Revenue is 42."}]

rag = RAGAnything(
    config=RAGAnythingConfig(asr_mode="custom", enable_audio_processing=True),
    asr_model_func=transcribe,
    llm_model_func=llm,
    embedding_func=embeddings,
)
```

Custom callbacks can be sync or async. Async callbacks execute on the caller's
event loop. Direct processor users should await `atranscribe()` in async code.
If a synchronous callback returns a generator, the worker thread that called
it also reads the segments. For video spans without a scene description,
adjacent speech segments retain their separate time ranges.
Audio and video share these ASR settings. Environment equivalents are
`ASR_MODE`, `ASR_MODEL`, `ASR_LANGUAGE`, `ASR_BASE_URL`, and `ASR_API_KEY`.

## Remote MinerU and preprocessed output

Configure `mineru_backend`, `mineru_vlm_url` and `mineru_source` on
`RAGAnythingConfig`, or use `MINERU_BACKEND`, `MINERU_VLM_URL`, `MINERU_SOURCE`.
Explicit parsing kwargs override these defaults. Cache identity includes the
backend options and hashes the VLM URL. MinerU 3.x remains required; these options
do not enable MinerU 4.x.

```python
content, doc_id = await rag.process_preprocessed_output(
    "/data/mineru/report/auto", file_stem="report", file_path="report.pdf"
)
results = await rag.process_preprocessed_directory(
    "/data/mineru", concurrency=2, continue_on_error=False
)
```

This reads MinerU legacy/v2 JSON and resolves its media paths without rerunning
MinerU. Pass a bundle root, document directory or backend directory. A directory
containing multiple documents requires an explicit `file_stem`; multiple matching
backends require a specific output directory. Batch mode expects one document per
subdirectory. Imported output remains caller-owned: deleting the RAG index does
not delete these original files. Keep imported media available for VLM queries;
use `extra_safe_dirs` when they lie outside the configured parser output area.

Legacy MinerU list and index blocks contribute their list items to document text
and nearby image context. Docling titles and section headers supply the heading
levels used for image section paths. Previously indexed documents need to be
reprocessed to include this information.

If the caption model fails for an image, table, equation or generic item, the
batch retries that description once. A persistent failure marks the document
failed before the batch writes any multimodal chunks. Submit the document again
after the model recovers.

## Word equations

For searchable LaTeX, call `extract_omml_equations(path)` from
`raganything.omml_extractor` on the original DOCX file. It reads Strict and
Transitional OOXML, including visible field results and mathematical accents.
It skips deleted text, hidden runs and hidden limits on sums and integrals.

## Cross-page tables

`merge_continued_tables=True` (`MERGE_CONTINUED_TABLES=true`) opts into merging
adjacent-page table fragments with matching columns and an explicit continuation
caption/label. Same-page, unlabelled and conflicting numbered tables stay separate.
Titles such as `表 1 手续费` (fees) and `Students who continued their studies` do
not mark a continuation. Explicit labels such as `Table 1 (continued)` and
`Continued from previous page` can join matching fragments.
When joining HTML tables, rows inside HTML comments stay hidden.
If either fragment contains nested HTML tables, both fragments stay separate to preserve the inner rows and surrounding cells.
Chinese continuation labels include `续表 1`, `續表 1` and `財務狀況表（續）`.
A different title before `（续）` or `（續）` keeps the tables separate.
When an HTML header repeats the same labels with different column spans, both header rows are retained.
The result retains `page_idx`, `page_idx_end` and source images in `table_img_paths`.
Page-based context includes the last page of the merged table. The context
window extends before the first page and after the last page.
Changing this setting invalidates the parse cache. The default is `False`.

## Private prompt templates

```python
config = RAGAnythingConfig(
    prompt_language="zh",
    custom_prompts={"TABLE_ANALYSIS_SYSTEM": "You analyze financial statements."},
)
rag = RAGAnything(config=config, llm_model_func=llm, embedding_func=embeddings)
rag.update_prompts({"TABLE_ANALYSIS_SYSTEM": "Use the supplied accounting definitions."})
```

The language and overrides belong to this instance and reach its processors,
chunk templates and queries. They do not change other instances. With no explicit
language, the instance follows the process-global prompt registry. The existing
module-level `set_prompt_language()` and `update_prompts()` remain process-global.
Templates retain the format fields expected by their original template; context
processing may select a separate `*_with_context` template.

Use `prompt_language="zh-tw"` for Traditional Chinese templates. `zh-Hant` and `zh-HK` also work. To configure graph extraction categories, pass a list such as `entity_types=["machine", "defect"]` to `RAGAnythingConfig`. This updates the underlying LightRAG instance and preserves its other extraction settings. Wrappers sharing a LightRAG instance share those categories.

## Answer language for text queries

To request a Chinese answer from an existing index, pass `user_prompt` to
`aquery` as in the last line below. This leaves stored descriptions unchanged.

When building a new index, `prompt_language="zh"` selects RAG-Anything's
Chinese templates. LightRAG uses a separate language setting for entity extraction
and query keywords. With your existing `llm` and `embeddings` functions, you
can set both on the same instance.

```python
from raganything import RAGAnything, RAGAnythingConfig

rag = RAGAnything(
    config=RAGAnythingConfig(prompt_language="zh"),
    llm_model_func=llm,
    embedding_func=embeddings,
    lightrag_kwargs={"addon_params": {"language": "Chinese"}},
)
await rag.insert_content_list(
    [{"type": "text", "text": "图书馆每周一闭馆。", "page_idx": 0}],
    file_path="hours.txt",
)
answer = await rag.aquery("图书馆哪天闭馆？", user_prompt="请用简体中文回答。")
```

If you pass an existing `LightRAG` instance, set the language in its
`addon_params` when creating it. LightRAG reads `SUMMARY_LANGUAGE` (default
`English`) when it builds the default `addon_params`.

## Retrieved multimodal references

```python
result = await rag.aquery("What changed?", return_multimodal_context=True)
answer = result["response"]
assets = result["multimodal_context"]  # [{"type": "image", "path": "..."}, ...]
vision_inputs = result["vision_input_images"]  # [{"id": "img_1", "path": "..."}, ...]
```

By default queries still return a string or async iterator. With this flag they
return a dictionary, including when `stream=True`: iterate `result["response"]`.
References come from retrieved context, not paths generated in the answer. They
list retrieved assets rather than proving which facts the answer uses. Text-only
queries request a retrieval prompt in addition to the answer, so this opt-in adds
retrieval work. VLM queries reuse their retrieval prompt. Commas, `#`, spaces and
JSON-escaped characters in paths are preserved. Bypass queries have no references.

When plain text and JSON retrieval rows are interleaved, references from both appear in order, with duplicate paths listed once. The first and subsequent page images of a table use `type="table_image"`. Literal text such as `[VLM_IMAGE_1]` stays in the prompt and does not insert an image.

`vision_input_images` lists the retrieved images added to the current VLM message,
in message order. The IDs are local to the response. Its entries do not show
which images the model relied on. The list is empty for text queries, text
fallback, bypass, and retrieval-only queries. Paths are local to the SDK host.

Query callbacks also cover vision queries, multimodal queries and cache hits.
They receive the original query once per call. For streaming responses,
completion marks the return of the iterator and the reported text length is zero.

The Ollama example supports `--multimodal` and `OLLAMA_VISION_MODEL`, sending
images through Ollama's OpenAI-compatible chat endpoint. Embeddings still use the
native Ollama embedding API. See [container usage](docker_deployment.md) for the
optional CPU batch image.

# 模型、解析与导入配置

传入已有 `LightRAG` 时，RAG-Anything 会继承它的 LLM 和向量函数；显式传入的函数
优先。已有文本模型不能看图时，仍应单独提供 `vision_model_func`。缺少可调用模型
时，图片、表格、公式及通用内容的描述生成会明确报错，不会把原始元数据当成完成
的模型分析。旧 `check_mineru_installation()` 接口作为弃用别名保留。

`process_document_complete_lightrag_api` 在返回前确认本次入库失败时会返回
`False`。流水线繁忙时，文档进入队列后就可能返回 `True`。如需确认能否检索，
请查看文档的处理状态。

音频默认仍为本地 faster-whisper。`asr_mode="online"` 需要运行时提供端点、模型和
凭据，端点应支持 `/audio/transcriptions` 的 `verbose_json` 响应。只支持其他响应
格式的服务请使用自定义适配器。`asr_mode="custom"` 配合 `asr_model_func` 支持同步
和异步转写函数；异步函数在调用方事件循环中执行。直接使用处理器时，在异步代码
中调用 `await processor.atranscribe(...)`。音视频共用这些设置；视频在线转写仍需
安装场景识别、媒体处理依赖。配置字段和对应环境变量见上文。
同步回调返回生成器时，系统会在调用该回调的工作线程中读取各段。视频中没有
场景描述的部分，首尾相接的语音片段会保留各自的时间范围。

远程 MinerU 可配置 `mineru_backend`、`mineru_vlm_url`、`mineru_source`，单次解析参数
优先于配置，缓存会区分这些选项。仍只支持 MinerU 3.x。已有 MinerU 结果可通过
`process_preprocessed_output()` 或 `process_preprocessed_directory()` 直接导入，
不用重新 OCR。单目录包含多个文档时必须指定 `file_stem`，多个后端结果同时匹配时
需要指定具体目录；批量导入要求每个子目录对应一个文档。外部导入文件仍归调用方
管理，删除索引不会删除这些原始文件。VLM 查询仍需保留媒体文件，并按需传入
`extra_safe_dirs`。

旧版 MinerU 列表和目录的条目会进入正文和邻近图片的上下文。Docling 标题和章节
标题提供图片章节路径所需的层级。已有索引需重新处理对应文档才能纳入这些信息。

图片、表格、公式和通用条目的描述模型调用失败时，批处理会重试该条目一次。
如果仍然失败，文档会标记为失败，此批次的多模态 chunk 尚未写入。模型恢复后
可重新提交文档。

如需可检索的 LaTeX，可对原始 DOCX 调用 `raganything.omml_extractor` 中的
`extract_omml_equations(path)`。该函数支持 Strict 和 Transitional 两种 OOXML
格式，保留可见域结果和数学重音符号，跳过已删除或隐藏的文字及隐藏的求和、积分上下限。

跨页表格合并默认关闭。启用后只合并相邻页、有明确续表标记且列数匹配的表格，
保留起止页码及各页图片路径。同页表格、无标记表格和编号冲突的表格不会合并。
按页提取上下文时，范围包含续表的最后一页，并从表格首页和末页向两侧扩展。
标题中的“手续费”或 `Students who continued their studies` 不会触发合并。
`Table 1 (continued)` 和 `Continued from previous page` 等明确标记可以触发合并。
合并 HTML 表格时会忽略注释中的行。表头文字相同但跨列分组不同时，会保留两行表头。
任一片段中含有嵌套 HTML 表格时，两个片段会保持独立，以保留内层表格和外层单元格的内容。
支持简繁体中文续表标记，例如 `续表 1`、`續表 1` 和 `財務狀況表（續）`。如果 `（续）` 或 `（續）` 前的表名和上一页不同，两个表会保持独立。
切换开关会使原解析缓存失效。

`prompt_language` 和 `custom_prompts` 对当前实例生效，并用于实际处理器、chunk
模板和查询；不会污染其他实例。未指定语言时沿用全局提示词设置。模块级语言切换
和 `update_prompts()` 仍然影响全局。修改模板时保留其所需的格式字段；启用上下文
时还可能使用单独的 `*_with_context` 模板。

使用 `prompt_language="zh-tw"` 可切换到繁体中文模板，也支持 `zh-Hant` 和 `zh-HK`。如需自定义图谱实体类型，可向 `RAGAnythingConfig` 传入 `entity_types=["machine", "defect"]`。该选项更新底层 LightRAG 实例的抽取类型，并保留其余设置。共用该实例的封装也共用这些实体类型。

已有索引时，可在 `aquery` 中传入 `user_prompt="请用简体中文回答。"`，指定
本次回答的语言。已存储的描述不会随之改变。新建索引时，`prompt_language="zh"`
选择 RAG-Anything 的中文模板。实体抽取和查询关键词的语言由 LightRAG 单独控制。
可在创建实例前设置环境变量 `SUMMARY_LANGUAGE=Chinese`，或按[中文问答示例](#answer-language-for-text-queries)
在 `addon_params` 中指定语言。

查询默认返回类型不变。显式设置 `return_multimodal_context=True` 后返回字典，
流式答案位于 `result["response"]`；素材引用来自检索上下文，不依赖模型在答案中
输出路径。这些引用表示检索到了哪些素材，不代表逐条事实证明。普通文本查询会多
获取一次检索提示词，因此有额外检索开销；VLM 查询复用已有提示词。路径中的逗号、
井号、空格及 JSON 转义均会保留，bypass 模式没有检索引用。

检索结果同时含有普通文本和 JSON 记录时，两者的图片引用按出现顺序合并，同一路径只保留一次。跨页表格的首页和后续页图片均标记为 `table_image`。检索文本中的 `[VLM_IMAGE_1]` 等字样按原文保留，不会触发插图。

`vision_input_images` 按消息顺序列出本次发给视觉模型的检索图片。ID 仅在本次
响应内有效，无法据此判断模型采用了哪张图。普通文本查询、文本回退、bypass
和仅检索查询返回空列表。路径指向 SDK 所在主机上的文件。

视觉查询、多模态查询和缓存命中均触发查询回调，每次调用记录一次原始问题。
流式查询在返回迭代器时触发完成回调，报告的文本长度为零。

Ollama 示例的 `--multimodal` 会使用 `OLLAMA_VISION_MODEL`，通过兼容 OpenAI 的
聊天接口传图，向量仍走 Ollama 原生接口。容器运行方式见[容器文档](docker_deployment.md)。

## Opt-in body budgets / 显式内容预算

`max_table_tokens=0` and `max_modal_content_tokens=0` disable truncation by default.
Set a positive value (or `MAX_TABLE_TOKENS` / `MAX_MODAL_CONTENT_TOKENS`) to limit
only the table/formula body sent for model description. Other prompt/context text
still consumes tokens. Counts use LightRAG's configured tokenizer (or a character
estimate when unavailable). Counting includes omission markers; table headers and
complete rows are preserved. A budget too small for required structure raises
`TokenBudgetError`. Original content in stored chunks remains complete.

默认两个预算均为 `0`，不截断。显式设置正数后才限制发给描述模型的表格或公式正文，
省略标记也计入预算；提示词和上下文另占 tokens。表格保留完整表头及行，预算不足以
容纳必要结构时会明确报错。入库 chunk 仍保留原始完整内容。
