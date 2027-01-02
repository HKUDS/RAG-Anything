# Batch Processing

This document describes the batch processing feature for RAG-Anything, which allows you to process multiple documents in parallel for improved throughput.

## Overview

The batch processing feature allows you to process multiple documents concurrently, significantly improving throughput for large document collections. It provides parallel processing, progress tracking, error handling, and flexible configuration options.

## Key Features

- **Parallel Processing**: Process multiple files concurrently using thread pools
- **Progress Tracking**: Real-time progress bars with `tqdm`
- **Error Handling**: Comprehensive error reporting and recovery
- **Flexible Input**: Support for files, directories, and recursive search
- **Collision-safe Outputs**: Isolated output directories for same-name files
- **Dry Run**: Preview which files would be processed without running parsers
- **Configurable Workers**: Adjustable number of parallel workers
- **Installation Check Bypass**: Optional skip for environments with package conflicts

## Installation

```bash
# Basic installation
pip install raganything[all]

# Required for batch processing
pip install tqdm

# Optional for parser='paddleocr'
pip install raganything[paddleocr]

# Optional for parser='docling' (required for HTML files)
pip install docling
```

## Usage

### Basic Batch Processing

```python
from raganything.batch_parser import BatchParser

# Create batch parser
batch_parser = BatchParser(
    parser_type="mineru",  # or "docling" or "paddleocr"
    max_workers=4,
    show_progress=True,
    timeout_per_file=300,
    skip_installation_check=False  # Set to True if having parser installation issues
)

# Process multiple files
result = batch_parser.process_batch(
    file_paths=["doc1.pdf", "doc2.docx", "folder/"],
    output_dir="./batch_output",
    parse_method="auto",
    recursive=True
)

# Check results
print(result.summary())
print(f"Success rate: {result.success_rate:.1f}%")
print(f"Processing time: {result.processing_time:.2f} seconds")
```

### Output Layout

Each input file is assigned a deterministic subdirectory under `output_dir`:

```
<output_dir>/<file-stem>_<path-hash>/
```

The readable file stem is combined with a short hash of the resolved input path.
This keeps parser artifacts from being overwritten when different directories
contain files with the same name, and gives repeated runs for the same input a
stable output location.

If the directory name would exceed the filesystem component limit, only the
file stem is shortened. The eight-character hash still uses the full resolved
input path. Existing macOS directories with long Unicode names remain reusable
for incremental scans.

When `output_dir` is nested inside a recursively scanned input directory,
the scan skips that output directory. This also applies to dry runs,
incremental runs, and `process_folder_complete()`. It still considers files
passed explicitly to `BatchParser.process_batch()` as inputs.

Before overwriting output, an incremental run removes the old signatures for
files scheduled for reparsing. If the run stops early, the next scan retries
those files without treating partial output as complete.

A non-incremental run invalidates any existing incremental manifest entries for
its input files before parsing, since it can replace their saved artifacts.
The next incremental run reparses those files; unrelated entries are preserved.
Dry runs leave the manifest unchanged, and non-incremental runs do not create a
manifest when none exists.

### Asynchronous Batch Processing

```python
import asyncio
from raganything.batch_parser import BatchParser

async def async_batch_processing():
    batch_parser = BatchParser(
        parser_type="mineru",
        max_workers=4,
        show_progress=True
    )

    # Process files asynchronously
    result = await batch_parser.process_batch_async(
        file_paths=["doc1.pdf", "doc2.docx"],
        output_dir="./output",
        parse_method="auto"
    )

    return result

# Run async processing
result = asyncio.run(async_batch_processing())
```

### Integration with RAG-Anything

```python
from raganything import RAGAnything

rag = RAGAnything()

# Process documents with batch functionality
result = rag.process_documents_batch(
    file_paths=["doc1.pdf", "doc2.docx"],
    output_dir="./output",
    max_workers=4,
    show_progress=True
)

print(f"Processed {len(result.successful_files)} files successfully")
```

### Process Documents with RAG Integration

```python
# Process documents in batch and then add them to RAG
result = await rag.process_documents_with_rag_batch(
    file_paths=["doc1.pdf", "doc2.docx"],
    output_dir="./output",
    max_workers=4,
    show_progress=True
)

print(f"Processed {result['successful_rag_files']} files with RAG")
print(f"Total processing time: {result['total_processing_time']:.2f} seconds")
```

Pass `dry_run=True` to preview the parse plan without initializing LightRAG or ingesting documents. The selected files remain in `parse_result.successful_files`, while `rag_results` stays empty and all RAG counters (`successful_rag_files`, `failed_rag_files`, `skipped_rag_files`) are zero.

### Command Line Interface

```bash
# Basic batch processing
python -m raganything.batch_parser examples/sample_docs/ --output ./output --workers 4

# With specific parser
python -m raganything.batch_parser examples/sample_docs/ --output ./output --parser mineru --method auto
python -m raganything.batch_parser examples/sample_docs/ --output ./output --parser paddleocr --method ocr

# Without progress bar
python -m raganything.batch_parser examples/sample_docs/ --output ./output --no-progress

# Only process files directly inside the specified directories
python -m raganything.batch_parser examples/sample_docs/ --output ./output --no-recursive

# Dry run (list supported files without processing)
python -m raganything.batch_parser examples/sample_docs/ --output ./output --dry-run

# Incremental run (skip files unchanged since the last successful batch)
python -m raganything.batch_parser examples/sample_docs/ --output ./output --incremental

# Help
python -m raganything.batch_parser --help
```

Dry runs (`dry_run=True`, CLI `--dry-run`) do not create the output directory
or write the incremental manifest. The output path need not exist or be
writable to preview a batch; actual processing still requires a writable
output directory.

`dry_run=True`（CLI `--dry-run`）不会创建输出目录或写入增量清单。预览时输出路径无需存在或可写；实际处理仍要求输出目录可写。

### Incremental Folder Scans

An empty parse result counts as a failure. Check `failed_files` and `errors` for the affected file. The next incremental scan retries it even if its contents have not changed.

Use `incremental=True` when repeatedly processing the same folder. RAG-Anything
stores a manifest at `.raganything_batch_manifest.json` inside the output
directory and skips files that are unchanged since the last successful run. A
file is skipped only when its content and the parsing configuration match the
manifest and its parse output still exists:

- **Content** — size and modification time; only when those differ is the MD5
  hash recomputed and compared, so large unchanged files are not re-hashed on
  every run.
- **Parsing configuration** — a SHA-256 digest of the parser name, the
  `parse_method`, and the parser options. Built-in options that change the
  parse result (`lang`, `device`, `start_page`, `end_page`, `formula`, `table`,
  `backend`, `source`, `vlm_url`, `include_layout_blocks`, `table_mode`,
  `tables`, `allow_ocr`, `artifacts_path`, `cls`) are normalised the same way
  as the parse cache, so passing a default explicitly (for example
  `include_layout_blocks=False` or `lang=None`) or changing the parser name's
  case does not trigger a reparse. Any other option is kept verbatim, since a
  custom parser may depend on it. Worker count, progress display and scan
  settings are not part of the digest, and raw option values are never written
  to the manifest.
- **Output directory** — the file's own output directory,
  `<output_dir>/<stem>_<hash>/` (`<hash>` is the first 8 hex digits of the MD5
  of the file's resolved path), must still exist. If it was deleted, the file's
  manifest entry is dropped and the file is reparsed, while other unchanged
  files are still skipped. A dry run (`dry_run=True`, CLI `--dry-run`) lists
  such files as to be processed without recreating their output directory or
  writing the manifest.

Changing the parser, `parse_method` or a result-affecting option reparses the
affected files. After upgrading, manifests written by older versions have no
configuration digest, so every file is reparsed once. Runs that pass `vlm_url`
also reparse once, because the URL now enters the digest as its SHA-256 hash
instead of verbatim. A file whose reparse fails is removed from the manifest so
the next run retries it, and options that cannot be serialised to JSON disable
reuse for that run.

```python
result = batch_parser.process_batch(
    file_paths=["./documents"],
    output_dir="./output",
    recursive=True,
    incremental=True,
)

print(f"Processed: {len(result.successful_files)}")
print(f"Skipped unchanged: {len(result.skipped_files)}")
```

When using `process_documents_with_rag_batch(..., incremental=True)`, unchanged
parsing does not imply that the document has been indexed in the current RAG
workspace. The RAG phase retries files with missing, failed, or incomplete
indexing status, including after a parse-only batch or when reusing parser
output in a new workspace. It resolves document IDs from the parse cache; if
this workspace has no cached parse, it parses the file once to identify it.

Only documents whose text and multimodal processing are both complete are
skipped during the RAG phase. `force_multimodal_reprocess=True` bypasses this
skip. The parse statistics remain in `parse_result`; `skipped_rag_files` counts
already indexed documents, whose `rag_results` entry has `status="skipped"`
and `processed=False`. These skips count as neither successful nor failed RAG
operations; the `on_batch_complete` callback also receives their `skipped` count.
When a text retry succeeds and multimodal work was already complete, the
document is marked fully processed again, but that multimodal work is skipped
only if its completion flag survived the retry. LightRAG rewrites the
`doc_status` record of a `failed`, `pending` or `processing` document when it
reprocesses the text, which drops the flag on the default JSON storage, so such
a document repeats its multimodal processing. A `handling` document (text
already indexed) keeps the flag, and its completion status is restored without
repeating that work. A failed text retry or completion-status write remains a
RAG failure.

If batch multimodal processing fails, individual processing is attempted. If
any item still fails during individual processing, the document stays `failed`
and the caller receives an exception. Successfully stored chunks remain in `chunks_list`;
the document's multimodal completion flag is cleared so a normal retry can
recover, even after a failed forced reprocess. A parse-cache hit whose local
media file has been removed triggers reparsing; HTTP, HTTPS and S3 references
are not checked for local existence.

The built-in parsers keep missing Markdown image references as text. With
default content-based IDs, the next RAG scan after a local image arrives indexes
the updated content under a new ID. The earlier document remains in the index.
If you supply a fixed `doc_id` for a completed document, pass
`force_multimodal_reprocess=True` to process the new image.

## Configuration

### Environment Variables

```env
# Batch processing configuration
MAX_CONCURRENT_FILES=4  # Default max_workers for RAGAnything batch methods; at least 1
SUPPORTED_FILE_EXTENSIONS=.pdf,.docx,.doc,.pptx,.ppt,.xlsx,.xls,.txt,.md
RECURSIVE_FOLDER_PROCESSING=true
OUTPUT_DIR=./parsed_output
```

### BatchParser Parameters

- **parser_type**: `"mineru"`, `"docling"`, or `"paddleocr"` (default: `"mineru"`)
- **max_workers**: Number of parallel workers, at least 1; `0` or less raises `ValueError` (default: `4`)
- **show_progress**: Show progress bar (default: `True`)
- **timeout_per_file**: Per-file time limit in seconds from when a worker starts
  the file (default: `300`)
- **skip_installation_check**: Skip parser installation check (default: `False`)

The timer excludes time spent waiting in the worker queue. When the limit expires,
that file is reported as failed. What happens to its parser depends on the parser:

- **MinerU** is a separate process. RAG-Anything stops it, together with the local
  server it starts, so the worker can go on with the next file. The stop itself can
  take up to 30 seconds. In a program that ignores Ctrl-C, such as a Celery worker,
  only the MinerU command is killed and its server ends after its current work.
  Raise `timeout_per_file` for long documents, and on the first run if MinerU still
  has to download its models. A `timeout` passed to
  `process_batch()` replaces this limit for MinerU: `timeout=None` lets it finish,
  but the file is still reported as failed after `timeout_per_file` seconds.
- **Docling, PaddleOCR and custom parsers** run in a thread of the Python process,
  which cannot be stopped. They continue until they return and can delay the overall
  batch call.

`process_documents_batch()`, its async version and `process_documents_with_rag_batch()`
always use the default of 300 seconds; `process_folder_complete()` has no limit.
LibreOffice converts Office files first, with its own limit,
`LIBREOFFICE_CONVERT_TIMEOUT` (default: `600` seconds); the MinerU limit starts
after that.

### Multimodal ingestion concurrency

Parsing workers and multimodal ingestion have separate limits:

- `BatchParser.max_workers` controls parallel file parsing. Increasing it does not
  increase image-description concurrency inside one document.
- `LightRAG.max_parallel_insert` also limits concurrent multimodal item section
  generation in RAG-Anything's type-aware batch path, reached by
  `insert_content_list()` and `process_document_complete()`. This includes image
  descriptions. The limit is taken from the LightRAG instance; RAG-Anything falls
  back to `2` only when that attribute is absent.
- `llm_model_max_async` controls LightRAG's wrapped LLM calls, including the later
  entity-extraction and graph-merge stages. Multimodal description generation
  calls the `llm_model_func` or `vision_model_func` supplied to `RAGAnything`
  directly, outside that wrapper, so `llm_model_max_async` does not throttle
  those direct calls. An already wrapped model function, including one inherited
  from an existing LightRAG instance, can still impose its own limit.

When RAG-Anything creates LightRAG, set the item limit through `lightrag_kwargs`
(alongside your existing model and embedding configuration):

```python
rag = RAGAnything(
    llm_model_func=llm_model_func,
    vision_model_func=vision_model_func,
    embedding_func=embedding_func,
    lightrag_kwargs={"max_parallel_insert": 4},
)
```

If you supply `RAGAnything(lightrag=existing_lightrag, ...)`, configure
`max_parallel_insert` on that LightRAG instance instead; `lightrag_kwargs` does not
reconfigure an existing instance. LightRAG 1.4.16 defaults this setting to `2`,
with an environment override via `MAX_PARALLEL_INSERT`; check your installed
LightRAG version and effective instance value. Use a positive integer.

The semaphore is created **per multimodal batch call**, not globally or per
RAG-Anything instance. The limits can therefore multiply:

- `process_folder_complete()` processes up to `max_workers` files concurrently,
  defaulting to `MAX_CONCURRENT_FILES` (`config.max_concurrent_files`). Each file
  has its own multimodal batch semaphore, so concurrent image/table caption calls
  can reach `MAX_CONCURRENT_FILES × max_parallel_insert` with the default worker
  setting, or `max_workers × max_parallel_insert` when overridden.
- Video scene description creates a second semaphore of `max_parallel_insert`
  for each video. A batch with enough video items and scenes can therefore issue
  up to `max_parallel_insert²` concurrent VLM calls. Concurrent files can multiply
  that further.

These bounds assume enough ready work and no additional model/provider limiter.
The item semaphore covers section generation, not the subsequent entity
extraction and graph merge stages, which use LightRAG's wrapped LLM. Those stages
can make additional LLM calls, so this setting neither reduces call count nor
guarantees one call per image or a particular speedup. Tune conservatively
against provider rate limits and measure both call counts and stage timings on
a small representative document.

#### Vector-only batches

Pass `extract_knowledge_graph=False` to `process_folder_complete` or
`process_documents_with_rag_batch` to index a batch of new documents without
creating graph nodes or edges. This applies to text and multimodal items alike.
Captions, speech transcription and embeddings still run. The setting follows
each document through retries and forced multimodal reprocessing until deletion.

#### Cancelling a batch item

While a batch is running, call `rag.cancel_document(full_path)` from another
task. Prefer a full path when different folders contain files with the same
name. A request accepted for one file leaves the others running.
Once a file finishes, it leaves the cancellation queue. You can resubmit it
while other files in that batch are still running.

- `process_folder_complete` includes the cancelled file in its failure log when
  statistics are enabled.
- `process_documents_with_rag_batch` registers files for cancellation during
  the RAG stage after batch parsing. The file's entry in `rag_results` has
  `status="cancelled"` and `processed=False`.

If LightRAG is busy, cleanup can run in the background. A new submission of the
same document waits for pending cleanup. Finalizing the stores stops outstanding
cleanup tasks. A cancelled record retained because it shared text with another
document can be deleted explicitly or cleared by resubmitting the file.

单个文件处理结束后就会退出取消队列，同批次的其他文件仍在处理时也可以重新提交该文件。
若不同目录下有同名文件，建议使用完整路径取消。

#### Reducing multimodal LLM call count

代码、音频和视频片段会保留解析器提供的标题和脚注。使用 `packed` 模式时，
描述之间的空行也计入 token 预算。单条超出预算的描述会单独成组，内容保持完整。

Concurrency settings change wall clock, not how many LLM calls a page issues.
The default `multimodal_kg_extraction_mode=legacy` extracts each full retrieval
chunk and retains `belongs_to` enrichment. Packing is opt-in with
`MULTIMODAL_KG_EXTRACTION_MODE=packed`:

- Each image/table still gets **one** vision/caption call.
- Full templated chunks (including neighbor text) are stored for retrieval.
- Entity extraction runs on **description-only** text packed into
  `chunk_token_size` units, so extract/merge calls scale with caption tokens
  rather than roughly linearly with image count. The budget includes the blank lines
  between descriptions. A single description that exceeds the budget stays
  intact in its own pack.
- Code, audio and video chunks keep captions and footnotes supplied by the parser.
- Packed extraction chunks are stored and tracked for source resolution and deletion.
  They add retrieval candidates and omit `belongs_to` enrichment, so evaluate
  retrieval quality before enabling packing.
- Set `MULTIMODAL_KG_EXTRACTION_MODE=per_item` for description-only extraction
  per multimodal chunk, or `skip` to store vision results without
  multimodal extract/merge (lowest call count).

Optional `MAX_PARALLEL_MODAL_ITEMS` (or `RAGAnythingConfig.max_parallel_modal_items`)
limits vision/caption concurrency independently of `max_parallel_insert`.


Text indexing goes through LightRAG's single document pipeline per workspace. A
file whose text arrives while a pipeline run is busy is queued and indexed by
that run (queued files fetched together are indexed in parallel, up to
`max_parallel_insert`), using the `split_by_character` settings of the insert
that started the run; RAG-Anything waits for its text before going on to the
file's multimodal content. If LightRAG fails a file's text (for example, the LLM
is unavailable) and no run is left to retry it, `process_document_complete()` and
`insert_content_list()` raise and the document stays `failed` in `doc_status`;
LightRAG retries failed documents on its next pipeline run, such as when the file
is processed again. If the last pipeline run was cancelled by the user, they raise
instead of restarting it.

## Supported File Types

- **PDF files**: `.pdf`
- **Office documents**: `.doc`, `.docx`, `.ppt`, `.pptx`, `.xls`, `.xlsx`
- **Images**: `.png`, `.jpg`, `.jpeg`, `.bmp`, `.tiff`, `.tif`, `.gif`, `.webp`
- **Text files**: `.txt`, `.md`
- **HTML files** (Docling parser only): `.html`, `.htm`, `.xhtml`. With MinerU or PaddleOCR, `BatchParser` and the batch CLI skip HTML (a file passed explicitly is logged as "Unsupported file type"), while `parse_document()` and `process_document_complete()` raise a `ValueError` (the parser CLI exits with that error) telling you to select Docling (`RAGAnythingConfig(parser="docling")`, `PARSER=docling` or `--parser docling`), because converting HTML to PDF with LibreOffice would fetch remote URLs and embed local files referenced by the page. With Docling, `BatchParser`, the CLI, `process_documents_batch()` and `process_documents_with_rag_batch()` discover them automatically; `process_folder_complete()` filters on `SUPPORTED_FILE_EXTENSIONS`, so pass `file_extensions=[".html", ".htm", ".xhtml"]` (or add them to that variable). Docling does not fetch `<img>` sources, so HTML images are not analysed; their caption (or alt text) is indexed as text.

## API Reference

### BatchProcessingResult

```python
@dataclass
class BatchProcessingResult:
    successful_files: List[str]      # Successfully processed files
    failed_files: List[str]          # Failed files
    total_files: int                 # Total number of files
    processing_time: float           # Total processing time in seconds
    errors: Dict[str, str]           # Error messages for failed files
    output_dir: str                  # Output directory used
    dry_run: bool                    # True if run was a dry-run
    skipped_files: List[str]         # Unchanged files skipped in incremental mode

    def summary(self) -> str:        # Human-readable summary

    @property
    def success_rate(self) -> float: # Success rate as percentage
```

### BatchParser Methods

```python
class BatchParser:
    def __init__(self, parser_type: str = "mineru", max_workers: int = 4, ...):
        """Initialize batch parser"""

    def get_supported_extensions(self) -> List[str]:
        """Get list of supported file extensions"""

    def filter_supported_files(self, file_paths: List[str], recursive: bool = True) -> List[str]:
        """Filter files to only supported types"""

    def process_batch(self, file_paths: List[str], output_dir: str, ...) -> BatchProcessingResult:
        """Process files in batch"""

    async def process_batch_async(self, file_paths: List[str], output_dir: str, ...) -> BatchProcessingResult:
        """Process files in batch asynchronously"""
```

## Performance Considerations

### Memory Usage
- Each worker uses additional memory
- Recommended: 2-4 workers for most systems
- Monitor memory usage with large files

### CPU Usage
- Parallel processing utilizes multiple cores
- Optimal worker count depends on CPU cores and file sizes
- I/O may become bottleneck with many small files

### Recommended Settings
- **Small files** (< 1MB): Higher worker count (6-8)
- **Large files** (> 100MB): Lower worker count (2-3)
- **Mixed sizes**: Start with 4 workers and adjust

## Troubleshooting

### Common Issues

#### Memory Errors
```python
# Solution: Reduce max_workers
batch_parser = BatchParser(max_workers=2)
```

#### Timeout Errors
```python
# Solution: Increase timeout_per_file
batch_parser = BatchParser(timeout_per_file=600)  # 10 minutes
```

#### Parser Installation Issues
```python
# Solution: Skip installation check
batch_parser = BatchParser(skip_installation_check=True)
```

#### File Not Found Errors
- Check file paths and permissions
- Ensure input files exist
- Verify directory access rights

### Debug Mode

Enable debug logging for detailed information:

```python
import logging
logging.basicConfig(level=logging.DEBUG)

# Create batch parser with debug logging
batch_parser = BatchParser(parser_type="mineru", max_workers=2)
```

### Error Handling

The batch processor provides comprehensive error handling:

```python
result = batch_parser.process_batch(
    file_paths=["doc1.pdf", "doc2.docx"],
    output_dir="./batch_output",
)

# Check for errors
if result.failed_files:
    print("Failed files:")
    for file_path in result.failed_files:
        error_message = result.errors.get(file_path, "Unknown error")
        print(f"  - {file_path}: {error_message}")

# Process only successful files
for file_path in result.successful_files:
    print(f"Successfully processed: {file_path}")
```

## Examples

### Process Entire Directory

```python
from pathlib import Path

# Process all supported files in a directory
batch_parser = BatchParser(max_workers=4)
directory_path = Path("./documents")

result = batch_parser.process_batch(
    file_paths=[str(directory_path)],
    output_dir="./processed",
    recursive=True  # Include subdirectories
)

print(f"Processed {len(result.successful_files)} out of {result.total_files} files")
```

### Filter Files Before Processing

```python
# Get all files in directory
all_files = ["doc1.pdf", "image.png", "spreadsheet.xlsx", "unsupported.xyz"]

# Filter to supported files only
supported_files = batch_parser.filter_supported_files(all_files)
print(f"Will process {len(supported_files)} out of {len(all_files)} files")

# Process only supported files
result = batch_parser.process_batch(
    file_paths=supported_files,
    output_dir="./output"
)
```

### Custom Error Handling

```python
def process_with_retry(file_paths, max_retries=3):
    """Process files with retry logic"""

    for attempt in range(max_retries):
        result = batch_parser.process_batch(file_paths, "./output")

        if not result.failed_files:
            break  # All files processed successfully

        print(f"Attempt {attempt + 1}: {len(result.failed_files)} files failed")
        file_paths = result.failed_files  # Retry failed files

    return result
```

## Best Practices

1. **Start with default settings** and adjust based on performance
2. **Monitor system resources** during batch processing
3. **Use appropriate worker counts** for your hardware
4. **Handle errors gracefully** with retry logic
5. **Test with small batches** before processing large collections
6. **Use skip_installation_check** if facing parser installation issues
7. **Enable progress tracking** for long-running operations
8. **Set appropriate timeouts** based on expected file processing times

## Conclusion

The batch processing feature significantly improves RAG-Anything's throughput for large document collections. It provides flexible configuration options, comprehensive error handling, and seamless integration with the existing RAG-Anything pipeline.
