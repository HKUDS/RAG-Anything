"""
Specialized processors for different modalities

Includes:
- ContextExtractor: Universal context extraction for multimodal content
- ImageModalProcessor: Specialized processor for image content
- TableModalProcessor: Specialized processor for table content
- EquationModalProcessor: Specialized processor for equation content
- GenericModalProcessor: Processor for other modal content
"""

import ast
import re
import json
from typing import Dict, Any, Tuple, List, Optional
from raganything.modal_ownership import (
    caption_node,
    modal_chunk_id,
    merge_modal_graph,
)
from .token_budget import TokenBudgetError, truncate_table, truncate_text
from pathlib import Path
from dataclasses import dataclass

from lightrag.utils import (
    logger,
    compute_mdhash_id,
)
from lightrag.lightrag import LightRAG
from dataclasses import asdict
from lightrag.kg.shared_storage import get_namespace_data, get_namespace_lock
from lightrag.operate import extract_entities, merge_nodes_and_edges

# Import prompt templates
from raganything.prompt import PROMPTS
from raganything.document_context import (
    get_document_source,
    set_document_source,
    skip_kg_for,
)
from raganything.utils import (
    LIST_BLOCK_TYPES,
    encode_image_to_base64,
    extract_block_text,
    format_table_body,
    table_image_paths,
    get_equation_description,
    get_equation_text_and_format,
    get_table_body,
    _prepend_page_grounding,
    normalize_caption_list,
)


def _restore_latex_escapes(value: Any) -> Any:
    # json.loads turns a single-backslash "\frac" into form feed + "rac" and
    # "\beta" into backspace + "eta"
    if isinstance(value, str):
        value = re.sub(r"\x0c(?=[A-Za-z])", r"\\f", value)
        return re.sub(r"\x08(?=[A-Za-z])", r"\\b", value)
    if isinstance(value, dict):
        return {k: _restore_latex_escapes(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_restore_latex_escapes(v) for v in value]
    return value


# A backslash in a reply that json.loads rejected. Group 1 is an escape that can
# only be JSON: \\, \/, \uXXXX, or \n where no LaTeX command (\nabla, \nRightarrow)
# can start. \t, \r, \b, \f and the other \n are kept as LaTeX.
_BACKSLASH_RE = re.compile(
    r"\\([\\/]|u[0-9a-fA-F]{4}|n(?![a-z]|Left|Right|V[Dd]ash))|\\"
)


# Reasoning blocks before the answer. Only leading ones: the same tags inside
# the answer can be literal text of the described content.
_LEADING_REASONING_RE = re.compile(
    r"(?:\s*<(think|thinking)>.*?</\1>)+", re.IGNORECASE | re.DOTALL
)


def _unescape_quotes(value: str) -> str:
    # For text matched by the string patterns in _extract_fields_with_regex,
    # where every " is part of a \" pair. Only \" is decoded: other backslashes,
    # \\ included, are often LaTeX in these replies (\theta, a \\ row break)
    return value.replace('\\"', '"')


def _caption_text(value: Any, separator: str) -> str:
    """Flatten a caption field that the model did not return as a string."""
    if value is None or value is False:
        return ""
    if isinstance(value, dict):
        value = [
            f"{key}: {text}"
            for key, item in value.items()
            if (text := _caption_text(item, separator))
        ]
    if isinstance(value, list):
        parts = (_caption_text(item, separator) for item in value)
        return separator.join(part for part in parts if part)
    return str(value)


def _caption_fields_to_text(
    response_data: Dict[str, Any], response: str
) -> Dict[str, Any]:
    """Make the caption fields strings before they reach the graph.

    Models also reply with null, lists or objects. LightRAG cannot merge a list,
    and one null node attribute stops NetworkX from saving the whole graph.
    A blank name or type gets the default from _extract_fields_with_regex, and a
    blank summary uses the description.
    """
    description = _caption_text(response_data.get("detailed_description"), "\n")
    response_data["detailed_description"] = description
    entity_data = response_data.get("entity_info")
    if isinstance(entity_data, dict):
        defaults = {
            "entity_name": f"entity_{compute_mdhash_id(response)}",
            "entity_type": "unknown",
            "summary": description,
        }
        for key, default in defaults.items():
            if key in entity_data:
                text = _caption_text(entity_data[key], ", ")
                entity_data[key] = text if text.strip() else default
    return response_data


class ModalCaptionError(RuntimeError):
    """The caption model failed to describe a multimodal item.

    Raised instead of falling back to placeholder content: a failed model call
    (timeout, rate limit, outage) is transient, so the item has to stay
    unprocessed and retryable rather than be indexed as its raw dict.
    """


@dataclass
class ContextConfig:
    """Configuration for context extraction"""

    context_window: int = 1  # Window size for context extraction
    context_mode: str = "page"  # "page", "chunk", "token"
    max_context_tokens: int = 2000  # Maximum context tokens
    include_headers: bool = True  # Whether to include headers/titles
    include_captions: bool = True  # Whether to include image/table captions
    filter_content_types: List[str] = None  # Content types to include

    def __post_init__(self):
        if self.filter_content_types is None:
            self.filter_content_types = ["text"]


class ContextExtractor:
    """Universal context extractor supporting multiple content source formats"""

    def __init__(self, config: ContextConfig = None, tokenizer=None):
        """Initialize context extractor

        Args:
            config: Context extraction configuration
            tokenizer: Tokenizer for accurate token counting
        """
        self.config = config or ContextConfig()
        self.tokenizer = tokenizer

    def extract_context(
        self,
        content_source: Any,
        current_item_info: Dict[str, Any],
        content_format: str = "auto",
    ) -> str:
        """Extract context for current item from content source

        Args:
            content_source: Source content (list, dict, or other format)
            current_item_info: Information about current item (page_idx, index, etc.)
            content_format: Format hint for content source ("minerU", "text_chunks", "auto", etc.)

        Returns:
            Extracted context text
        """
        if not content_source and not self.config.context_window:
            return ""

        try:
            # Use format hint if provided, otherwise auto-detect
            if content_format == "minerU" and isinstance(content_source, list):
                return self._extract_from_content_list(
                    content_source, current_item_info
                )
            elif content_format == "text_chunks" and isinstance(content_source, list):
                return self._extract_from_text_chunks(content_source, current_item_info)
            elif content_format == "text" and isinstance(content_source, str):
                return self._extract_from_text_source(content_source, current_item_info)
            else:
                # Auto-detect content source format
                if isinstance(content_source, list):
                    return self._extract_from_content_list(
                        content_source, current_item_info
                    )
                elif isinstance(content_source, dict):
                    return self._extract_from_dict_source(
                        content_source, current_item_info
                    )
                elif isinstance(content_source, str):
                    return self._extract_from_text_source(
                        content_source, current_item_info
                    )
                else:
                    logger.warning(
                        f"Unsupported content source type: {type(content_source)}"
                    )
                    return ""
        except Exception as e:
            logger.error(f"Error extracting context: {e}")
            return ""

    def _extract_from_content_list(
        self, content_list: List[Dict], current_item_info: Dict
    ) -> str:
        """Extract context from MinerU-style content list

        Args:
            content_list: List of content items with page_idx and type info
            current_item_info: Current item information

        Returns:
            Context text from surrounding pages/chunks
        """
        if self.config.context_mode == "page":
            return self._extract_page_context(content_list, current_item_info)
        elif self.config.context_mode == "chunk":
            return self._extract_chunk_context(content_list, current_item_info)
        else:
            return self._extract_page_context(content_list, current_item_info)

    def _extract_page_context(
        self, content_list: List[Dict], current_item_info: Dict
    ) -> str:
        """Extract context based on page boundaries

        Args:
            content_list: List of content items
            current_item_info: Current item with page_idx

        Returns:
            Context text from surrounding pages
        """
        current_page = current_item_info.get("page_idx", 0)
        window_size = self.config.context_window

        # Merged tables span an inclusive page range. Keep the context window
        # on both sides of the table, including the last continuation page.
        last_page = current_item_info.get("page_idx_end")
        if type(last_page) is not int or last_page < current_page:
            last_page = current_page
        start_page = max(0, current_page - window_size)
        end_page = last_page + window_size + 1

        context_texts = []

        for item in content_list:
            item_page = item.get("page_idx", 0)
            if type(item_page) is not int:
                continue
            item_type = item.get("type", "")

            # Check if item is within context window and matches filter criteria
            if start_page <= item_page < end_page and self._matches_filter(item_type):
                text_content = self._extract_text_from_item(item)
                if text_content and text_content.strip():
                    if item_page != current_page and type(item.get("page_idx")) is int:
                        context_texts.append(f"[Page {item_page + 1}] {text_content}")
                    else:
                        context_texts.append(text_content)

        context = "\n".join(context_texts)
        return self._truncate_context(context)

    def _extract_chunk_context(
        self, content_list: List[Dict], current_item_info: Dict
    ) -> str:
        """Extract context based on content chunks

        Args:
            content_list: List of content items
            current_item_info: Current item with index info

        Returns:
            Context text from surrounding chunks
        """
        current_index = current_item_info.get("index", 0)
        window_size = self.config.context_window

        start_idx = max(0, current_index - window_size)
        end_idx = min(len(content_list), current_index + window_size + 1)

        context_texts = []

        for i in range(start_idx, end_idx):
            if i != current_index:
                item = content_list[i]
                item_type = item.get("type", "")

                if self._matches_filter(item_type):
                    text_content = self._extract_text_from_item(item)
                    if text_content and text_content.strip():
                        context_texts.append(text_content)

        context = "\n".join(context_texts)
        return self._truncate_context(context)

    def _matches_filter(self, item_type: str) -> bool:
        """Return True if items of ``item_type`` belong in the context.

        MinerU list/index blocks are body text (the v2 adapter already emits
        them as ``text``), so the ``text`` filter covers their legacy form too.
        """
        filter_types = self.config.filter_content_types
        return item_type in filter_types or (
            item_type in LIST_BLOCK_TYPES and "text" in filter_types
        )

    def _extract_text_from_item(self, item: Dict) -> str:
        """Extract text content from a content item

        Args:
            item: Content item dictionary

        Returns:
            Extracted text content
        """
        item_type = item.get("type", "")

        if item_type in LIST_BLOCK_TYPES:
            return extract_block_text(item)

        if item_type == "text":
            text = item.get("text", "")
            text_level = item.get("text_level", 0)

            # Add header indication for structured content·
            if self.config.include_headers and text_level > 0:
                return f"{'#' * text_level} {text}"
            return text

        elif item_type == "image" and self.config.include_captions:
            captions = normalize_caption_list(
                item.get("image_caption", item.get("img_caption"))
            )
            if captions:
                return f"[Image: {', '.join(captions)}]"

        elif item_type == "table" and self.config.include_captions:
            captions = normalize_caption_list(item.get("table_caption"))
            if captions:
                return f"[Table: {', '.join(captions)}]"

        return ""

    def _extract_from_dict_source(
        self, dict_source: Dict, current_item_info: Dict
    ) -> str:
        """Extract context from dictionary-based content source

        Args:
            dict_source: Dictionary containing content
            current_item_info: Current item information

        Returns:
            Extracted context text
        """
        # Handle different dictionary structures
        if "content" in dict_source:
            context = str(dict_source["content"])
        elif "text" in dict_source:
            context = str(dict_source["text"])
        else:
            # Try to extract any string values
            text_parts = []
            for value in dict_source.values():
                if isinstance(value, str):
                    text_parts.append(value)
            context = "\n".join(text_parts)

        return self._truncate_context(context)

    def _extract_from_text_source(
        self, text_source: str, current_item_info: Dict
    ) -> str:
        """Extract context from plain text source

        Args:
            text_source: Plain text content
            current_item_info: Current item information

        Returns:
            Truncated text context
        """
        return self._truncate_context(text_source)

    def _extract_from_text_chunks(
        self, text_chunks: List[str], current_item_info: Dict
    ) -> str:
        """Extract context from simple text chunks list

        Args:
            text_chunks: List of text strings
            current_item_info: Current item information with index

        Returns:
            Context text from surrounding chunks
        """
        current_index = current_item_info.get("index", 0)
        window_size = self.config.context_window

        start_idx = max(0, current_index - window_size)
        end_idx = min(len(text_chunks), current_index + window_size + 1)

        context_texts = []
        for i in range(start_idx, end_idx):
            if i != current_index:  # Exclude current chunk
                if i < len(text_chunks):
                    chunk_text = str(text_chunks[i]).strip()
                    if chunk_text:
                        context_texts.append(chunk_text)

        context = "\n".join(context_texts)
        return self._truncate_context(context)

    def _truncate_context(self, context: str) -> str:
        """Truncate context to maximum token limit

        Args:
            context: Context text to truncate

        Returns:
            Truncated context text
        """
        budget = self.config.max_context_tokens
        if not context or budget <= 0:
            return ""

        if self.tokenizer:
            tokens = self.tokenizer.encode(context)
            if len(tokens) <= budget:
                return context
            truncated = self.tokenizer.decode(tokens[:budget])
        else:
            # Use characters as the budget unit when no tokenizer is available.
            if len(context) <= budget:
                return context
            truncated = context[:budget]

        def count(text: str) -> int:
            return len(self.tokenizer.encode(text)) if self.tokenizer else len(text)

        last_period = truncated.rfind(".")
        last_newline = truncated.rfind("\n")
        marker = "..."
        if last_period > len(truncated) * 0.8:
            truncated = truncated[: last_period + 1]
        elif last_newline > len(truncated) * 0.8:
            truncated = truncated[:last_newline]
        else:
            # Count the final text and marker together: adding the marker
            # can change how the tokenizer encodes the last characters.
            prefix = truncate_text(
                truncated,
                budget,
                lambda text: count(text + marker) if text else 0,
                "",
            )
            if prefix.strip():
                return prefix + marker

        return truncate_text(truncated, budget, count, "")


class BaseModalProcessor:
    """Base class for modal processors"""

    @property
    def _prompt_templates(self):
        return getattr(self, "_instance_prompts", PROMPTS)

    def __init__(
        self,
        lightrag: LightRAG,
        modal_caption_func,
        context_extractor: ContextExtractor = None,
    ):
        """Initialize base processor

        Args:
            lightrag: LightRAG instance
            modal_caption_func: Function for generating descriptions
            context_extractor: Context extractor instance
        """
        self._instance_prompts = PROMPTS
        self.lightrag = lightrag
        if modal_caption_func is not None and not callable(modal_caption_func):
            raise TypeError("modal_caption_func must be callable or None")
        self.modal_caption_func = modal_caption_func

        # Use LightRAG's storage instances
        self.text_chunks_db = lightrag.text_chunks
        self.chunks_vdb = lightrag.chunks_vdb
        self.entities_vdb = lightrag.entities_vdb
        self.relationships_vdb = lightrag.relationships_vdb
        self.knowledge_graph_inst = lightrag.chunk_entity_relation_graph

        # Use LightRAG's configuration and functions
        self.embedding_func = lightrag.embedding_func
        self.llm_model_func = lightrag.llm_model_func
        build_global_config = getattr(lightrag, "_build_global_config", None)
        if callable(build_global_config):
            self.global_config = build_global_config()
        else:
            self.global_config = asdict(lightrag)
        self.hashing_kv = lightrag.llm_response_cache
        self.tokenizer = lightrag.tokenizer

        # Initialize context extractor with tokenizer if not provided
        if context_extractor is None:
            self.context_extractor = ContextExtractor(tokenizer=self.tokenizer)
        else:
            self.context_extractor = context_extractor
            # Update tokenizer if context_extractor doesn't have one
            if self.context_extractor.tokenizer is None:
                self.context_extractor.tokenizer = self.tokenizer

        # Content source for context extraction
        self.content_source = None
        self.content_format = "auto"

    def set_content_source(self, content_source: Any, content_format: str = "auto"):
        """Set content source for context extraction

        During document ingestion this source belongs to the current operation
        and its child tasks. Direct processor use keeps the instance default.

        Args:
            content_source: Source content for context extraction
            content_format: Format of content source ("minerU", "text_chunks", "auto")
        """
        if not set_document_source(self, content_source, content_format):
            self.content_source = content_source
            self.content_format = content_format
        logger.info(f"Content source set with format: {content_format}")

    async def _call_caption_model(self, *args, **kwargs):
        """Call the caption model, marking its failures as ``ModalCaptionError``."""
        try:
            return await self.modal_caption_func(*args, **kwargs)
        except Exception as exc:
            raise ModalCaptionError(
                f"{type(self).__name__} caption model call failed: {exc}"
            ) from exc

    def _get_context_for_item(self, item_info: Dict[str, Any]) -> str:
        """Get context for current processing item

        Args:
            item_info: Information about current item (page_idx, index, etc.)

        Returns:
            Context text for the item
        """
        source = get_document_source(self)
        content_source, content_format = (
            source if source is not None else (self.content_source, self.content_format)
        )
        if not content_source:
            return ""

        try:
            context = self.context_extractor.extract_context(
                content_source, item_info, content_format
            )
            if context:
                logger.debug(
                    f"Extracted context of length {len(context)} for item: {item_info}"
                )
            return context
        except Exception as e:
            logger.error(f"Error getting context for item {item_info}: {e}")
            return ""

    async def generate_description_only(
        self,
        modal_content,
        content_type: str,
        item_info: Dict[str, Any] = None,
        entity_name: str = None,
    ) -> Tuple[str, Dict[str, Any]]:
        """
        Generate text description and entity info only, without entity relation extraction.
        Used for batch processing stage 1.

        Args:
            modal_content: Modal content to process
            content_type: Type of modal content
            item_info: Item information for context extraction
            entity_name: Optional predefined entity name

        Returns:
            Tuple of (description, entity_info)
        """
        # Subclasses must implement this method
        raise NotImplementedError("Subclasses must implement this method")

    async def generate_chunk_sections(
        self,
        modal_content,
        content_type: str,
        item_info: Dict[str, Any] = None,
        entity_name: str = None,
    ) -> List[Dict[str, Any]]:
        """Generate one or more chunk sections for a single modal item.

        This is the 1->N counterpart of :meth:`generate_description_only`. Most
        processors map one item to exactly one chunk, so the default simply wraps
        ``generate_description_only`` in a single-element list. Processors that may
        emit several ordered chunks for one item (e.g. long audio/video split into
        time windows) override this to return multiple sections.

        Each section is a dict with keys:
            - ``description``: the section text
            - ``entity_info``: the entity dict for this section
            - ``window_meta``: optional ``{"start", "end", "part", "total"}`` used
              by the chunk template / entity naming; ``None`` for single-section items.

        Returns:
            List of section dicts (at least one element).
        """
        description, entity_info = await self.generate_description_only(
            modal_content, content_type, item_info, entity_name
        )
        return [
            {
                "description": description,
                "entity_info": entity_info,
                "window_meta": None,
            }
        ]

    def _count_tokens(self, text: str) -> int:
        """Best-effort token count, falling back to a char-based estimate."""
        tokenizer = getattr(self, "tokenizer", None)
        if tokenizer is not None and hasattr(tokenizer, "encode"):
            try:
                return len(tokenizer.encode(text))
            except Exception:
                pass
        # Rough fallback (~4 chars/token) when no tokenizer is available
        return max(1, len(text) // 4)

    def _chunk_token_budget(self, default: int = 1200) -> int:
        """Token budget per modal chunk, derived from LightRAG's chunk size."""
        try:
            value = self.global_config.get("chunk_token_size", default)
        except AttributeError:
            value = default
        try:
            value = int(value)
        except (TypeError, ValueError):
            value = default
        return value if value > 0 else default

    async def _create_entity_and_chunk(
        self,
        modal_chunk: str,
        entity_info: Dict[str, Any],
        file_path: str,
        batch_mode: bool = False,
        doc_id: str = None,
        chunk_order_index: int = 0,
    ) -> Tuple[str, Dict[str, Any], Optional[List[Any]]]:
        """Create entity and text chunk"""
        # Create chunk
        chunk_id = modal_chunk_id(str(modal_chunk), doc_id)
        tokens = len(self.tokenizer.encode(modal_chunk))

        # Use provided doc_id or generate one from chunk_id for backward compatibility
        actual_doc_id = doc_id if doc_id else chunk_id

        chunk_data = {
            "tokens": tokens,
            "content": modal_chunk,
            "chunk_order_index": chunk_order_index,
            "full_doc_id": actual_doc_id,  # Use proper document ID
            "file_path": file_path,
        }

        chunk_data.update(
            modal_entity_name=entity_info["entity_name"],
            modal_entity_type=entity_info["entity_type"],
            modal_entity_summary=entity_info["summary"],
        )
        # Store chunk
        await self.text_chunks_db.upsert({chunk_id: chunk_data})

        # Store chunk in vector database for retrieval
        chunk_vdb_data = {
            chunk_id: {
                "content": modal_chunk,
                "full_doc_id": actual_doc_id,
                "tokens": tokens,
                "chunk_order_index": chunk_order_index,
                "file_path": file_path,
            }
        }
        await self.chunks_vdb.upsert(chunk_vdb_data)

        # Process entity and relationship extraction
        chunk_results = await self._process_chunk_for_extraction(
            chunk_id, entity_info["entity_name"], batch_mode
        )

        return (
            entity_info["summary"],
            {
                "entity_name": entity_info["entity_name"],
                "entity_type": entity_info["entity_type"],
                "description": entity_info["summary"],
                "chunk_id": chunk_id,
            },
            chunk_results,
        )

    @staticmethod
    def _strip_thinking_tags(text: str) -> str:
        """Remove <think>/<thinking> tags produced by reasoning models.

        Models such as DeepSeek-R1 and Qwen2.5-think wrap their internal
        chain-of-thought in ``<think>…</think>`` or ``<thinking>…</thinking>``
        blocks before emitting the final answer.  When JSON parsing fails and
        the raw LLM response is used as a fallback, storing the entire response
        (including the reasoning preamble) pollutes the knowledge graph with
        internal model thoughts rather than actual content descriptions.

        This helper strips those blocks so that only the final answer text is
        stored or surfaced to callers.
        """
        import re

        cleaned = re.sub(
            r"<think>.*?</think>", "", text, flags=re.DOTALL | re.IGNORECASE
        )
        cleaned = re.sub(
            r"<thinking>.*?</thinking>", "", cleaned, flags=re.DOTALL | re.IGNORECASE
        )
        return cleaned.strip()

    def _robust_json_parse(self, response: str) -> dict:
        """Robust JSON parsing with multiple fallback strategies"""

        # Strategy 1: Try direct parsing first
        for json_candidate in self._extract_all_json_candidates(response):
            result = self._try_parse_json(json_candidate)
            if result:
                return result

        # Strategy 2: Try with basic cleanup
        for json_candidate in self._extract_all_json_candidates(response):
            cleaned = self._basic_json_cleanup(json_candidate)
            result = self._try_parse_json(cleaned)
            if result:
                return result

        # Strategy 3: Try progressive quote fixing
        for json_candidate in self._extract_all_json_candidates(response):
            fixed = self._progressive_quote_fix(json_candidate)
            result = self._try_parse_json(fixed)
            if result:
                return result

        # Strategy 4: Python-literal dicts (single quotes, True/None), which
        # small local models often emit instead of JSON
        for json_candidate in self._extract_all_json_candidates(response):
            result = self._try_parse_python_literal(json_candidate)
            if result:
                return result

        # Strategy 5: Fallback to regex field extraction
        return self._extract_fields_with_regex(response)

    def _extract_all_json_candidates(self, response: str) -> list:
        """Extract all possible JSON candidates from response"""
        candidates = []

        import re

        # Pre-process: Remove thinking/reasoning tags that some models use
        # This handles models like qwen2.5-think, deepseek-r1 that wrap reasoning in tags
        cleaned_response = re.sub(
            r"<think>.*?</think>", "", response, flags=re.DOTALL | re.IGNORECASE
        )
        cleaned_response = re.sub(
            r"<thinking>.*?</thinking>",
            "",
            cleaned_response,
            flags=re.DOTALL | re.IGNORECASE,
        )

        # Method 1: JSON in code blocks
        json_blocks = re.findall(
            r"```(?:json)?\s*(\{.*?\})\s*```", cleaned_response, re.DOTALL
        )
        candidates.extend(json_blocks)

        # Method 2: Balanced braces
        brace_count = 0
        start_pos = -1
        in_string = False
        escaped = False

        for i, char in enumerate(cleaned_response):
            if in_string:
                if escaped:
                    escaped = False
                elif char == "\\":
                    escaped = True
                elif char == '"':
                    in_string = False
                continue

            if char == '"' and brace_count > 0:
                in_string = True
            elif char == "{":
                if brace_count == 0:
                    start_pos = i
                brace_count += 1
            elif char == "}" and brace_count > 0:
                brace_count -= 1
                if brace_count == 0 and start_pos != -1:
                    candidates.append(cleaned_response[start_pos : i + 1])

        # Method 3: Simple regex fallback
        simple_match = re.search(r"\{.*\}", cleaned_response, re.DOTALL)
        if simple_match:
            candidates.append(simple_match.group(0))

        return candidates

    def _try_parse_json(self, json_str: str) -> dict:
        """Try to parse JSON string, return None if failed"""
        if not json_str or not json_str.strip():
            return None

        try:
            # The caption prompts show multi-line values, so allow raw line breaks
            parsed = json.loads(json_str, strict=False)
        except (json.JSONDecodeError, ValueError):
            return None
        return _restore_latex_escapes(parsed)

    def _try_parse_python_literal(self, text: str) -> Optional[dict]:
        """Parse a Python dict literal; None if it is not a plain dict"""
        # Leave malformed double-quoted JSON to the regex fallback. Python
        # string escapes would turn LaTeX commands into control characters.
        if not re.match(r"\s*\{\s*'", text):
            return None
        try:
            parsed = ast.literal_eval(text.strip())
        except (ValueError, SyntaxError, MemoryError, RecursionError):
            return None
        if not isinstance(parsed, dict):
            return None
        return _restore_latex_escapes(parsed)

    def _basic_json_cleanup(self, json_str: str) -> str:
        """Basic cleanup for common JSON issues"""
        # Remove extra whitespace
        json_str = json_str.strip()

        # Repair typographic delimiters without changing ASCII-quoted content.
        json_str = re.sub(
            r'"(?:\\.|[^"\\])*"|[\u201c\u201d]',
            lambda match: '"' if match.group() in "\u201c\u201d" else match.group(),
            json_str,
        )

        # Fix trailing commas (simple case)
        json_str = re.sub(
            r'"(?:\\.|[^"\\])*"|,(?=\s*[}\]])',
            lambda match: "" if match.group() == "," else match.group(),
            json_str,
        )

        return json_str

    def _progressive_quote_fix(self, json_str: str) -> str:
        """Progressive fixing of quote and escape issues"""
        # Only escape unescaped backslashes before quotes
        json_str = re.sub(r'(?<!\\)\\(?=")', r"\\\\", json_str)

        # Fix unescaped backslashes in string values (more conservative)
        def fix_string_content(match):
            content = match.group(1)
            # \alpha -> \\alpha; escapes that are already valid stay as they are
            content = _BACKSLASH_RE.sub(
                lambda match: match.group() if match.group(1) else r"\\", content
            )
            return f'"{content}"'

        json_str = re.sub(r'"([^"]*(?:\\.[^"]*)*)"', fix_string_content, json_str)
        return json_str

    def _extract_fields_with_regex(self, response: str) -> dict:
        """Extract required fields using regex as last resort"""
        logger.warning("Using regex fallback for JSON parsing")

        # A model can draft the same fields while reasoning, and re.search below
        # takes the first match
        reasoning = _LEADING_REASONING_RE.match(response)
        if reasoning:
            response = response[reasoning.end() :]

        # Extract detailed_description
        desc_match = re.search(
            r'"detailed_description":\s*"((?:\\.|[^"\\])*)"', response, re.DOTALL
        )
        description = _unescape_quotes(desc_match.group(1)) if desc_match else ""

        # Extract entity_name
        name_match = re.search(r'"entity_name":\s*"((?:\\.|[^"\\])*)"', response)
        entity_name = (
            _unescape_quotes(name_match.group(1))
            if name_match
            else f"entity_{compute_mdhash_id(response)}"
        )

        # Extract entity_type
        type_match = re.search(r'"entity_type":\s*"((?:\\.|[^"\\])*)"', response)
        entity_type = _unescape_quotes(type_match.group(1)) if type_match else "unknown"

        # Extract summary
        summary_match = re.search(
            r'"summary":\s*"((?:\\.|[^"\\])*)"', response, re.DOTALL
        )
        summary = (
            _unescape_quotes(summary_match.group(1))
            if summary_match
            else description[:100]
        )

        return {
            "detailed_description": description,
            "entity_info": {
                "entity_name": entity_name,
                "entity_type": entity_type,
                "summary": summary,
            },
        }

    def _extract_json_from_response(self, response: str) -> str:
        """Legacy method - now handled by _extract_all_json_candidates"""
        candidates = self._extract_all_json_candidates(response)
        return candidates[0] if candidates else None

    def _fix_json_escapes(self, json_str: str) -> str:
        """Legacy method - now handled by progressive strategies"""
        return self._progressive_quote_fix(json_str)

    async def _process_chunk_for_extraction(
        self, chunk_id: str, modal_entity_name: str, batch_mode: bool = False
    ):
        """Process chunk for entity and relationship extraction"""
        chunk_data = await self.text_chunks_db.get_by_id(chunk_id)
        if not chunk_data:
            logger.error(f"Chunk {chunk_id} not found")
            return

        # Create text chunk for vector database
        chunk_vdb_data = {
            chunk_id: {
                **chunk_data,
                "full_doc_id": chunk_data.get("full_doc_id", chunk_id),
            }
        }
        await self.chunks_vdb.upsert(chunk_vdb_data)

        # Use this instance's workspace, not LightRAG's process-wide default
        workspace = getattr(self.lightrag, "workspace", None)
        pipeline_status = await get_namespace_data(
            "pipeline_status", workspace=workspace
        )
        pipeline_status_lock = get_namespace_lock(
            "pipeline_status", workspace=workspace
        )

        chunk_results = []
        if skip_kg_for.get() is not self.lightrag:
            chunk_results = await extract_entities(
                chunks={chunk_id: chunk_data},
                global_config=self.global_config,
                pipeline_status=pipeline_status,
                pipeline_status_lock=pipeline_status_lock,
                llm_response_cache=self.hashing_kv,
            )

        # Add "belongs_to" relationships for all extracted entities
        for maybe_nodes, maybe_edges in chunk_results:
            for entity_name in maybe_nodes.keys():
                if entity_name != modal_entity_name:  # Skip self-relationship
                    # Create belongs_to relationship
                    relation_data = {
                        "description": f"Entity {entity_name} belongs to {modal_entity_name}",
                        "keywords": "belongs_to,part_of,contained_in",
                        "source_id": chunk_id,
                        "weight": 10.0,
                        "file_path": chunk_data.get("file_path", "manual_creation"),
                    }
                    # Add to maybe_edges
                    maybe_edges[(entity_name, modal_entity_name)] = [relation_data]

        if "modal_entity_summary" in chunk_data:
            node = caption_node(chunk_id, chunk_data)
            chunk_results.append(({modal_entity_name: [node]}, {}))

        if not batch_mode:
            # Merge with correct file_path parameter
            file_path = chunk_data.get("file_path", "manual_creation")
            doc_id = chunk_data.get("full_doc_id")
            await merge_modal_graph(
                merge_nodes_and_edges,
                self.lightrag,
                chunk_results=chunk_results,
                knowledge_graph_inst=self.knowledge_graph_inst,
                entity_vdb=self.entities_vdb,
                relationships_vdb=self.relationships_vdb,
                global_config=self.global_config,
                doc_id=doc_id,
                pipeline_status=pipeline_status,
                pipeline_status_lock=pipeline_status_lock,
                llm_response_cache=self.hashing_kv,
                entity_chunks_storage=self.lightrag.entity_chunks,
                relation_chunks_storage=self.lightrag.relation_chunks,
                current_file_number=1,
                total_files=1,
                file_path=file_path,
            )

            # Ensure all storage updates are complete
            await self.lightrag._insert_done()

        return chunk_results


class ImageModalProcessor(BaseModalProcessor):
    """Processor specialized for image content"""

    def __init__(
        self,
        lightrag: LightRAG,
        modal_caption_func,
        context_extractor: ContextExtractor = None,
    ):
        """Initialize image processor

        Args:
            lightrag: LightRAG instance
            modal_caption_func: Function for generating descriptions (supporting image understanding)
            context_extractor: Context extractor instance
        """
        super().__init__(lightrag, modal_caption_func, context_extractor)

    def _encode_image_to_base64(self, image_path: str) -> str:
        """Encode image to base64; ``""`` if unreadable or not an image."""
        return encode_image_to_base64(image_path)

    async def generate_description_only(
        self,
        modal_content,
        content_type: str,
        item_info: Dict[str, Any] = None,
        entity_name: str = None,
    ) -> Tuple[str, Dict[str, Any]]:
        """
        Generate image description and entity info only, without entity relation extraction.
        Used for batch processing stage 1.

        Args:
            modal_content: Image content to process
            content_type: Type of modal content ("image")
            item_info: Item information for context extraction
            entity_name: Optional predefined entity name

        Returns:
            Tuple of (enhanced_caption, entity_info)
        """
        if not callable(self.modal_caption_func):
            raise ValueError(
                "Configure a callable model function before generating descriptions"
            )

        try:
            # Parse image content (reuse existing logic)
            if isinstance(modal_content, str):
                try:
                    content_data = json.loads(modal_content)
                except json.JSONDecodeError:
                    content_data = {"description": modal_content}
            else:
                content_data = modal_content

            image_path = content_data.get("img_path")
            captions = normalize_caption_list(
                content_data.get("image_caption", content_data.get("img_caption"))
            )
            footnotes = normalize_caption_list(
                content_data.get("image_footnote", content_data.get("img_footnote"))
            )
            section_path = content_data.get("_section_path", "")

            # Validate image path
            if not image_path:
                raise ValueError(
                    f"No image path provided in modal_content: {modal_content}"
                )

            # Convert to Path object and check if it exists
            image_path_obj = Path(image_path)
            if not image_path_obj.exists():
                raise FileNotFoundError(f"Image file not found: {image_path}")

            # Extract context for current item
            context = ""
            if item_info:
                context = self._get_context_for_item(item_info)

            # Build detailed visual analysis prompt with context
            if context:
                vision_prompt = self._prompt_templates.get(
                    "vision_prompt_with_context",
                    self._prompt_templates["vision_prompt"],
                ).format(
                    context=context,
                    section_path=section_path if section_path else "None",
                    entity_name=entity_name
                    if entity_name
                    else "unique descriptive name for this image",
                    image_path=image_path,
                    captions=", ".join(captions) if captions else "None",
                    footnotes=", ".join(footnotes) if footnotes else "None",
                )
            else:
                vision_prompt = self._prompt_templates["vision_prompt"].format(
                    section_path=section_path if section_path else "None",
                    entity_name=entity_name
                    if entity_name
                    else "unique descriptive name for this image",
                    image_path=image_path,
                    captions=", ".join(captions) if captions else "None",
                    footnotes=", ".join(footnotes) if footnotes else "None",
                )

            # Encode image to base64
            image_base64 = self._encode_image_to_base64(image_path)
            if not image_base64:
                raise RuntimeError(f"Failed to encode image to base64: {image_path}")

            # Call vision model with encoded image
            response = await self._call_caption_model(
                vision_prompt,
                image_data=image_base64,
                system_prompt=self._prompt_templates["IMAGE_ANALYSIS_SYSTEM"],
            )

            # Parse response (reuse existing logic)
            enhanced_caption, entity_info = self._parse_response(response, entity_name)

            return enhanced_caption, entity_info

        except ModalCaptionError:
            raise

        except Exception as e:
            logger.error(f"Error generating image description: {e}")
            # Fallback processing
            fallback_entity = {
                "entity_name": entity_name
                if entity_name
                else f"image_{compute_mdhash_id(str(modal_content))}",
                "entity_type": "image",
                "summary": f"Image content: {str(modal_content)[:100]}",
            }
            return str(modal_content), fallback_entity

    async def process_multimodal_content(
        self,
        modal_content,
        content_type: str,
        file_path: str = "manual_creation",
        entity_name: str = None,
        item_info: Dict[str, Any] = None,
        batch_mode: bool = False,
        doc_id: str = None,
        chunk_order_index: int = 0,
    ) -> Tuple[str, Dict[str, Any], List[Any]]:
        """Process image content with context support"""
        try:
            # Generate description and entity info
            enhanced_caption, entity_info = await self.generate_description_only(
                modal_content, content_type, item_info, entity_name
            )

            # Build complete image content
            if isinstance(modal_content, str):
                try:
                    content_data = json.loads(modal_content)
                except json.JSONDecodeError:
                    content_data = {"description": modal_content}
            else:
                content_data = modal_content

            image_path = content_data.get("img_path", "")
            captions = normalize_caption_list(
                content_data.get("image_caption", content_data.get("img_caption"))
            )
            footnotes = normalize_caption_list(
                content_data.get("image_footnote", content_data.get("img_footnote"))
            )
            section_path = content_data.get("_section_path", "")
            neighbor_text = content_data.get("_neighbor_text", "")

            modal_chunk = self._prompt_templates["image_chunk"].format(
                section_path=section_path if section_path else "None",
                neighbor_text=neighbor_text if neighbor_text else "None",
                image_path=image_path,
                captions=", ".join(captions) if captions else "None",
                footnotes=", ".join(footnotes) if footnotes else "None",
                enhanced_caption=enhanced_caption,
            )

            modal_chunk = _prepend_page_grounding(
                modal_chunk,
                content_data.get("page_idx"),
                content_data.get("page_idx_end"),
            )

            return await self._create_entity_and_chunk(
                modal_chunk,
                entity_info,
                file_path,
                batch_mode,
                doc_id,
                chunk_order_index,
            )

        except Exception as e:
            logger.error(f"Error processing image content: {e}")
            # Fallback processing
            fallback_entity = {
                "entity_name": entity_name
                if entity_name
                else f"image_{compute_mdhash_id(str(modal_content))}",
                "entity_type": "image",
                "summary": f"Image content: {str(modal_content)[:100]}",
            }
            return str(modal_content), fallback_entity, []

    def _parse_response(
        self, response: str, entity_name: str = None
    ) -> Tuple[str, Dict[str, Any]]:
        """Parse model response"""
        try:
            response_data = _caption_fields_to_text(
                self._robust_json_parse(response), response
            )

            description = response_data.get("detailed_description", "")
            entity_data = response_data.get("entity_info", {})

            if not description or not entity_data:
                raise ValueError("Missing required fields in response")

            if not all(
                key in entity_data for key in ["entity_name", "entity_type", "summary"]
            ):
                raise ValueError("Missing required fields in entity_info")

            entity_data["entity_name"] = (
                entity_data["entity_name"] + f" ({entity_data['entity_type']})"
            )
            if entity_name:
                entity_data["entity_name"] = entity_name

            return description, entity_data

        except (json.JSONDecodeError, AttributeError, ValueError) as e:
            logger.error(f"Error parsing image analysis response: {e}")
            logger.debug(f"Raw response: {response}")
            cleaned = self._strip_thinking_tags(response)
            fallback_entity = {
                "entity_name": entity_name
                if entity_name
                else f"image_{compute_mdhash_id(cleaned)}",
                "entity_type": "image",
                "summary": cleaned[:100] + "..." if len(cleaned) > 100 else cleaned,
            }
            return cleaned, fallback_entity


class TableModalProcessor(BaseModalProcessor):
    """Processor specialized for table content"""

    max_table_tokens: int = 0

    def __init__(
        self,
        lightrag: LightRAG,
        modal_caption_func,
        context_extractor: ContextExtractor = None,
        max_table_tokens: int = 0,
    ):
        super().__init__(lightrag, modal_caption_func, context_extractor)
        self.max_table_tokens = max_table_tokens

    def _truncate_table_for_context(self, table_body: str) -> str:
        return truncate_table(table_body, self.max_table_tokens, self._count_tokens)

    async def generate_description_only(
        self,
        modal_content,
        content_type: str,
        item_info: Dict[str, Any] = None,
        entity_name: str = None,
    ) -> Tuple[str, Dict[str, Any]]:
        """
        Generate table description and entity info only, without entity relation extraction.
        Used for batch processing stage 1.

        Args:
            modal_content: Table content to process
            content_type: Type of modal content ("table")
            item_info: Item information for context extraction
            entity_name: Optional predefined entity name

        Returns:
            Tuple of (enhanced_caption, entity_info)
        """
        if not callable(self.modal_caption_func):
            raise ValueError(
                "Configure a callable model function before generating descriptions"
            )

        try:
            # Parse table content (reuse existing logic)
            if isinstance(modal_content, str):
                try:
                    content_data = json.loads(modal_content)
                except json.JSONDecodeError:
                    content_data = {"table_body": modal_content}
            else:
                content_data = modal_content

            table_img_path = "\nTable Image Path: ".join(
                table_image_paths(content_data)
            )
            table_caption = normalize_caption_list(content_data.get("table_caption"))
            table_body = format_table_body(get_table_body(content_data))
            effective_table_body = self._truncate_table_for_context(table_body)
            table_footnote = normalize_caption_list(content_data.get("table_footnote"))

            # Extract context for current item
            context = ""
            if item_info:
                context = self._get_context_for_item(item_info)

            # Build table analysis prompt with context
            if context:
                table_prompt = self._prompt_templates.get(
                    "table_prompt_with_context", self._prompt_templates["table_prompt"]
                ).format(
                    context=context,
                    entity_name=entity_name
                    if entity_name
                    else "descriptive name for this table",
                    table_img_path=table_img_path,
                    table_caption=", ".join(table_caption) if table_caption else "None",
                    table_body=effective_table_body,
                    table_footnote=", ".join(table_footnote)
                    if table_footnote
                    else "None",
                )
            else:
                table_prompt = self._prompt_templates["table_prompt"].format(
                    entity_name=entity_name
                    if entity_name
                    else "descriptive name for this table",
                    table_img_path=table_img_path,
                    table_caption=", ".join(table_caption) if table_caption else "None",
                    table_body=effective_table_body,
                    table_footnote=", ".join(table_footnote)
                    if table_footnote
                    else "None",
                )

            # Call LLM for table analysis
            response = await self._call_caption_model(
                table_prompt,
                system_prompt=self._prompt_templates["TABLE_ANALYSIS_SYSTEM"],
            )

            # Parse response (reuse existing logic)
            enhanced_caption, entity_info = self._parse_table_response(
                response, entity_name
            )

            return enhanced_caption, entity_info

        except (TokenBudgetError, ModalCaptionError):
            raise

        except Exception as e:
            logger.error(f"Error generating table description: {e}")
            # Fallback processing
            fallback_entity = {
                "entity_name": entity_name
                if entity_name
                else f"table_{compute_mdhash_id(str(modal_content))}",
                "entity_type": "table",
                "summary": f"Table content: {str(modal_content)[:100]}",
            }
            return str(modal_content), fallback_entity

    async def process_multimodal_content(
        self,
        modal_content,
        content_type: str,
        file_path: str = "manual_creation",
        entity_name: str = None,
        item_info: Dict[str, Any] = None,
        batch_mode: bool = False,
        doc_id: str = None,
        chunk_order_index: int = 0,
    ) -> Tuple[str, Dict[str, Any], List[Any]]:
        """Process table content with context support"""
        try:
            # Generate description and entity info
            enhanced_caption, entity_info = await self.generate_description_only(
                modal_content, content_type, item_info, entity_name
            )

            # Parse table content for building complete chunk
            if isinstance(modal_content, str):
                try:
                    content_data = json.loads(modal_content)
                except json.JSONDecodeError:
                    content_data = {"table_body": modal_content}
            else:
                content_data = modal_content

            table_img_path = "\nTable Image Path: ".join(
                table_image_paths(content_data)
            )
            table_caption = normalize_caption_list(content_data.get("table_caption"))
            table_body = format_table_body(get_table_body(content_data))
            table_footnote = normalize_caption_list(content_data.get("table_footnote"))

            # Build complete table content
            modal_chunk = self._prompt_templates["table_chunk"].format(
                table_img_path=table_img_path,
                table_caption=", ".join(table_caption) if table_caption else "None",
                table_body=table_body,
                table_footnote=", ".join(table_footnote) if table_footnote else "None",
                enhanced_caption=enhanced_caption,
            )

            modal_chunk = _prepend_page_grounding(
                modal_chunk,
                content_data.get("page_idx"),
                content_data.get("page_idx_end"),
            )

            return await self._create_entity_and_chunk(
                modal_chunk,
                entity_info,
                file_path,
                batch_mode,
                doc_id,
                chunk_order_index,
            )

        except Exception as e:
            logger.error(f"Error processing table content: {e}")
            # Fallback processing
            fallback_entity = {
                "entity_name": entity_name
                if entity_name
                else f"table_{compute_mdhash_id(str(modal_content))}",
                "entity_type": "table",
                "summary": f"Table content: {str(modal_content)[:100]}",
            }
            return str(modal_content), fallback_entity, []

    def _parse_table_response(
        self, response: str, entity_name: str = None
    ) -> Tuple[str, Dict[str, Any]]:
        """Parse table analysis response"""
        try:
            response_data = _caption_fields_to_text(
                self._robust_json_parse(response), response
            )

            description = response_data.get("detailed_description", "")
            entity_data = response_data.get("entity_info", {})

            if not description or not entity_data:
                raise ValueError("Missing required fields in response")

            if not all(
                key in entity_data for key in ["entity_name", "entity_type", "summary"]
            ):
                raise ValueError("Missing required fields in entity_info")

            entity_data["entity_name"] = (
                entity_data["entity_name"] + f" ({entity_data['entity_type']})"
            )
            if entity_name:
                entity_data["entity_name"] = entity_name

            return description, entity_data

        except (json.JSONDecodeError, AttributeError, ValueError) as e:
            logger.error(f"Error parsing table analysis response: {e}")
            logger.debug(f"Raw response: {response}")
            cleaned = self._strip_thinking_tags(response)
            fallback_entity = {
                "entity_name": entity_name
                if entity_name
                else f"table_{compute_mdhash_id(cleaned)}",
                "entity_type": "table",
                "summary": cleaned[:100] + "..." if len(cleaned) > 100 else cleaned,
            }
            return cleaned, fallback_entity


class EquationModalProcessor(BaseModalProcessor):
    """Processor specialized for equation content"""

    max_modal_content_tokens: int = 0

    def __init__(
        self,
        lightrag: LightRAG,
        modal_caption_func,
        context_extractor: ContextExtractor = None,
        max_modal_content_tokens: int = 0,
    ):
        super().__init__(lightrag, modal_caption_func, context_extractor)
        self.max_modal_content_tokens = max_modal_content_tokens

    def _truncate_equation_for_context(self, equation_text: str) -> str:
        budget = self.max_modal_content_tokens
        return truncate_text(
            equation_text,
            budget,
            self._count_tokens,
            f"\n[... equation truncated to ~{budget} tokens ...]",
        )

    async def generate_description_only(
        self,
        modal_content,
        content_type: str,
        item_info: Dict[str, Any] = None,
        entity_name: str = None,
    ) -> Tuple[str, Dict[str, Any]]:
        """
        Generate equation description and entity info only, without entity relation extraction.
        Used for batch processing stage 1.

        Args:
            modal_content: Equation content to process
            content_type: Type of modal content ("equation")
            item_info: Item information for context extraction
            entity_name: Optional predefined entity name

        Returns:
            Tuple of (enhanced_caption, entity_info)
        """
        if not callable(self.modal_caption_func):
            raise ValueError(
                "Configure a callable model function before generating descriptions"
            )

        try:
            # Parse equation content (reuse existing logic)
            if isinstance(modal_content, str):
                try:
                    content_data = json.loads(modal_content)
                except json.JSONDecodeError:
                    content_data = {"equation": modal_content}
            else:
                content_data = modal_content

            equation_text, equation_format = get_equation_text_and_format(content_data)
            effective_equation_text = self._truncate_equation_for_context(equation_text)

            # Extract context for current item
            context = ""
            if item_info:
                context = self._get_context_for_item(item_info)
            description = get_equation_description(content_data)
            if description:
                # The item's own description of its formula, marked like the
                # context extractor's [Image: ...] / [Table: ...] captions.
                context = "\n".join(
                    part for part in (f"[Equation: {description}]", context) if part
                )

            # Build equation analysis prompt with context
            if context:
                equation_prompt = self._prompt_templates.get(
                    "equation_prompt_with_context",
                    self._prompt_templates["equation_prompt"],
                ).format(
                    context=context,
                    equation_text=effective_equation_text,
                    equation_format=equation_format,
                    entity_name=entity_name
                    if entity_name
                    else "descriptive name for this equation",
                )
            else:
                equation_prompt = self._prompt_templates["equation_prompt"].format(
                    equation_text=effective_equation_text,
                    equation_format=equation_format,
                    entity_name=entity_name
                    if entity_name
                    else "descriptive name for this equation",
                )

            # Call LLM for equation analysis
            response = await self._call_caption_model(
                equation_prompt,
                system_prompt=self._prompt_templates["EQUATION_ANALYSIS_SYSTEM"],
            )

            # Parse response (reuse existing logic)
            enhanced_caption, entity_info = self._parse_equation_response(
                response, entity_name
            )

            return enhanced_caption, entity_info

        except (TokenBudgetError, ModalCaptionError):
            raise

        except Exception as e:
            logger.error(f"Error generating equation description: {e}")
            # Fallback processing
            fallback_entity = {
                "entity_name": entity_name
                if entity_name
                else f"equation_{compute_mdhash_id(str(modal_content))}",
                "entity_type": "equation",
                "summary": f"Equation content: {str(modal_content)[:100]}",
            }
            return str(modal_content), fallback_entity

    async def process_multimodal_content(
        self,
        modal_content,
        content_type: str,
        file_path: str = "manual_creation",
        entity_name: str = None,
        item_info: Dict[str, Any] = None,
        batch_mode: bool = False,
        doc_id: str = None,
        chunk_order_index: int = 0,
    ) -> Tuple[str, Dict[str, Any], List[Any]]:
        """Process equation content with context support"""
        try:
            # Generate description and entity info
            enhanced_caption, entity_info = await self.generate_description_only(
                modal_content, content_type, item_info, entity_name
            )

            # Parse equation content for building complete chunk
            if isinstance(modal_content, str):
                try:
                    content_data = json.loads(modal_content)
                except json.JSONDecodeError:
                    content_data = {"equation": modal_content}
            else:
                content_data = modal_content

            equation_text, equation_format = get_equation_text_and_format(content_data)

            # Build complete equation content
            modal_chunk = self._prompt_templates["equation_chunk"].format(
                equation_text=equation_text,
                equation_format=equation_format,
                enhanced_caption=enhanced_caption,
            )

            modal_chunk = _prepend_page_grounding(
                modal_chunk,
                content_data.get("page_idx"),
                content_data.get("page_idx_end"),
            )

            return await self._create_entity_and_chunk(
                modal_chunk,
                entity_info,
                file_path,
                batch_mode,
                doc_id,
                chunk_order_index,
            )

        except Exception as e:
            logger.error(f"Error processing equation content: {e}")
            # Fallback processing
            fallback_entity = {
                "entity_name": entity_name
                if entity_name
                else f"equation_{compute_mdhash_id(str(modal_content))}",
                "entity_type": "equation",
                "summary": f"Equation content: {str(modal_content)[:100]}",
            }
            return str(modal_content), fallback_entity, []

    def _parse_equation_response(
        self, response: str, entity_name: str = None
    ) -> Tuple[str, Dict[str, Any]]:
        """Parse equation analysis response with robust JSON handling"""
        try:
            response_data = _caption_fields_to_text(
                self._robust_json_parse(response), response
            )

            description = response_data.get("detailed_description", "")
            entity_data = response_data.get("entity_info", {})

            if not description or not entity_data:
                raise ValueError("Missing required fields in response")

            if not all(
                key in entity_data for key in ["entity_name", "entity_type", "summary"]
            ):
                raise ValueError("Missing required fields in entity_info")

            entity_data["entity_name"] = (
                entity_data["entity_name"] + f" ({entity_data['entity_type']})"
            )
            if entity_name:
                entity_data["entity_name"] = entity_name

            return description, entity_data

        except (json.JSONDecodeError, AttributeError, ValueError) as e:
            logger.error(f"Error parsing equation analysis response: {e}")
            logger.debug(f"Raw response: {response}")
            cleaned = self._strip_thinking_tags(response)
            fallback_entity = {
                "entity_name": entity_name
                if entity_name
                else f"equation_{compute_mdhash_id(cleaned)}",
                "entity_type": "equation",
                "summary": cleaned[:100] + "..." if len(cleaned) > 100 else cleaned,
            }
            return cleaned, fallback_entity


class GenericModalProcessor(BaseModalProcessor):
    """Generic processor for other types of modal content"""

    async def generate_description_only(
        self,
        modal_content,
        content_type: str,
        item_info: Dict[str, Any] = None,
        entity_name: str = None,
    ) -> Tuple[str, Dict[str, Any]]:
        """
        Generate generic modal description and entity info only, without entity relation extraction.
        Used for batch processing stage 1.

        Args:
            modal_content: Generic modal content to process
            content_type: Type of modal content
            item_info: Item information for context extraction
            entity_name: Optional predefined entity name

        Returns:
            Tuple of (enhanced_caption, entity_info)
        """
        if not callable(self.modal_caption_func):
            raise ValueError(
                "Configure a callable model function before generating descriptions"
            )

        try:
            # Extract context for current item
            context = ""
            if item_info:
                context = self._get_context_for_item(item_info)

            # Build generic analysis prompt with context
            if context:
                generic_prompt = self._prompt_templates.get(
                    "generic_prompt_with_context",
                    self._prompt_templates["generic_prompt"],
                ).format(
                    context=context,
                    content_type=content_type,
                    entity_name=entity_name
                    if entity_name
                    else f"descriptive name for this {content_type}",
                    content=str(modal_content),
                )
            else:
                generic_prompt = self._prompt_templates["generic_prompt"].format(
                    content_type=content_type,
                    entity_name=entity_name
                    if entity_name
                    else f"descriptive name for this {content_type}",
                    content=str(modal_content),
                )

            # Call LLM for generic analysis
            response = await self._call_caption_model(
                generic_prompt,
                system_prompt=self._prompt_templates["GENERIC_ANALYSIS_SYSTEM"].format(
                    content_type=content_type
                ),
            )

            # Parse response (reuse existing logic)
            enhanced_caption, entity_info = self._parse_generic_response(
                response, entity_name, content_type
            )

            return enhanced_caption, entity_info

        except ModalCaptionError:
            raise

        except Exception as e:
            logger.error(f"Error generating {content_type} description: {e}")
            # Fallback processing
            fallback_entity = {
                "entity_name": entity_name
                if entity_name
                else f"{content_type}_{compute_mdhash_id(str(modal_content))}",
                "entity_type": content_type,
                "summary": f"{content_type} content: {str(modal_content)[:100]}",
            }
            return str(modal_content), fallback_entity

    async def process_multimodal_content(
        self,
        modal_content,
        content_type: str,
        file_path: str = "manual_creation",
        entity_name: str = None,
        item_info: Dict[str, Any] = None,
        batch_mode: bool = False,
        doc_id: str = None,
        chunk_order_index: int = 0,
    ) -> Tuple[str, Dict[str, Any], List[Any]]:
        """Process generic modal content with context support"""
        try:
            # Generate description and entity info
            enhanced_caption, entity_info = await self.generate_description_only(
                modal_content, content_type, item_info, entity_name
            )

            # Build complete content
            modal_chunk = self._prompt_templates["generic_chunk"].format(
                content_type=content_type.title(),
                content=str(modal_content),
                enhanced_caption=enhanced_caption,
            )

            if isinstance(modal_content, dict):
                modal_chunk = _prepend_page_grounding(
                    modal_chunk,
                    modal_content.get("page_idx"),
                    modal_content.get("page_idx_end"),
                )

            return await self._create_entity_and_chunk(
                modal_chunk,
                entity_info,
                file_path,
                batch_mode,
                doc_id,
                chunk_order_index,
            )

        except Exception as e:
            logger.error(f"Error processing {content_type} content: {e}")
            # Fallback processing
            fallback_entity = {
                "entity_name": entity_name
                if entity_name
                else f"{content_type}_{compute_mdhash_id(str(modal_content))}",
                "entity_type": content_type,
                "summary": f"{content_type} content: {str(modal_content)[:100]}",
            }
            return str(modal_content), fallback_entity, []

    def _parse_generic_response(
        self, response: str, entity_name: str = None, content_type: str = "content"
    ) -> Tuple[str, Dict[str, Any]]:
        """Parse generic analysis response"""
        try:
            response_data = _caption_fields_to_text(
                self._robust_json_parse(response), response
            )

            description = response_data.get("detailed_description", "")
            entity_data = response_data.get("entity_info", {})

            if not description or not entity_data:
                raise ValueError("Missing required fields in response")

            if not all(
                key in entity_data for key in ["entity_name", "entity_type", "summary"]
            ):
                raise ValueError("Missing required fields in entity_info")

            entity_data["entity_name"] = (
                entity_data["entity_name"] + f" ({entity_data['entity_type']})"
            )
            if entity_name:
                entity_data["entity_name"] = entity_name

            return description, entity_data

        except (json.JSONDecodeError, AttributeError, ValueError) as e:
            logger.error(f"Error parsing {content_type} analysis response: {e}")
            logger.debug(f"Raw response: {response}")
            cleaned = self._strip_thinking_tags(response)
            fallback_entity = {
                "entity_name": entity_name
                if entity_name
                else f"{content_type}_{compute_mdhash_id(cleaned)}",
                "entity_type": content_type,
                "summary": cleaned[:100] + "..." if len(cleaned) > 100 else cleaned,
            }
            return cleaned, fallback_entity
