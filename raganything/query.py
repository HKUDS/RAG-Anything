"""
Query functionality for RAGAnything

Contains all query-related methods for both text and multimodal queries
"""

import asyncio
import base64
from contextvars import ContextVar
from dataclasses import dataclass, replace
import hashlib
import json
import re
import time
from pathlib import Path
from typing import Any, AsyncIterator, Dict, List, Literal, TypedDict, overload

from lightrag import QueryParam
from lightrag.utils import always_get_an_event_loop
from raganything.image_signature import SIGNATURE_BYTES, image_mime_type
from raganything.prompt import PROMPTS
from raganything.utils import (
    encode_image_to_base64,
    format_table_body,
    get_equation_text_and_format,
    get_processor_for_type,
    get_table_body,
    normalize_caption_list,
    normalize_chart_item,
    validate_image_file,
)


# Chunk templates use localized field labels. JSON retrieval rows can also
# carry these exact labels as ASCII Unicode escapes.
_IMAGE_LABELS = ("Image Path:", "图片路径：", "圖片路徑：")
_IMAGE_PATH_LABEL = "(?:" + "|".join(re.escape(label) for label in _IMAGE_LABELS) + ")"
_JSON_IMAGE_PATH_LABEL = (
    "(?:"
    + "|".join(
        [_IMAGE_PATH_LABEL]
        + [re.escape(json.dumps(label)[1:-1]) for label in _IMAGE_LABELS[1:]]
    )
    + ")"
)
_IMAGE_PATH_MARKER = re.compile(_JSON_IMAGE_PATH_LABEL, re.IGNORECASE)


class MultimodalCitation(TypedDict):
    """Citation metadata for a multimodal asset referenced in query retrieval."""

    type: str
    path: str


class VisionInputImage(TypedDict):
    """A retrieved image included in this query's vision model input."""

    id: str
    path: str


class QueryResultWithContext(TypedDict):
    """An answer with retrieved references and the images sent for this query."""

    response: str | AsyncIterator[str]
    multimodal_context: list[MultimodalCitation]
    vision_input_images: list[VisionInputImage]


@dataclass(frozen=True)
class _PreparedVisionImage:
    path: str
    encoded_data: str


_ACTIVE_QUERY_CALLBACK_INSTANCES: ContextVar = ContextVar(
    "_active_query_callback_instances",
    default=frozenset(),
)


class QueryMixin:
    """QueryMixin class containing query functionality for RAGAnything"""

    @property
    def _prompt_templates(self):
        return getattr(self, "_instance_prompts", PROMPTS)

    @staticmethod
    def _response_text_length(result: Any) -> int:
        """Return character length of a query response when available as text."""
        response = result.get("response") if isinstance(result, dict) else result
        return len(response) if isinstance(response, str) else 0

    async def _run_with_query_callbacks(
        self,
        query: str,
        mode: str,
        operation,
    ):
        """Run a query coroutine while dispatching callbacks once per outermost call."""
        callback_manager = getattr(self, "callback_manager", None)
        active_instances = _ACTIVE_QUERY_CALLBACK_INSTANCES.get()
        scope = (id(self), id(asyncio.current_task()))
        if callback_manager is None or scope in active_instances:
            return await operation()

        token = _ACTIVE_QUERY_CALLBACK_INSTANCES.set(active_instances | {scope})
        query_start_time = time.time()
        callback_manager.dispatch(
            "on_query_start",
            query=query,
            mode=mode,
        )
        try:
            result = await operation()
        except Exception as exc:
            callback_manager.dispatch(
                "on_query_error",
                query=query,
                mode=mode,
                error=exc,
            )
            raise
        else:
            duration = time.time() - query_start_time
            callback_manager.dispatch(
                "on_query_complete",
                query=query,
                mode=mode,
                duration_seconds=duration,
                result_length=self._response_text_length(result),
            )
            return result
        finally:
            _ACTIVE_QUERY_CALLBACK_INSTANCES.reset(token)

    @staticmethod
    def _fingerprint_local_file(file_path: str) -> str | None:
        """Return a content fingerprint for a readable local file."""
        try:
            path = Path(file_path).expanduser()
            if not path.is_file():
                return None

            digest = hashlib.sha256()
            with path.open("rb") as file:
                for chunk in iter(lambda: file.read(1024 * 1024), b""):
                    digest.update(chunk)
            return digest.hexdigest()
        except (OSError, RuntimeError):
            return None

    @staticmethod
    def _normalize_query_options(options: Dict[str, Any]) -> Dict[str, Any]:
        """Make query options cache-safe without dropping result-affecting values."""
        normalized = dict(options)
        model_func = normalized.get("model_func")
        if model_func is not None:
            normalized["model_func"] = {
                "module": getattr(
                    model_func, "__module__", type(model_func).__module__
                ),
                "qualname": getattr(
                    model_func, "__qualname__", type(model_func).__qualname__
                ),
                "identity": id(model_func),
            }
        return normalized

    def _generate_multimodal_cache_key(
        self, query: str, multimodal_content: List[Dict[str, Any]], mode: str, **kwargs
    ) -> str:
        """
        Generate cache key for multimodal query

        Args:
            query: Base query text
            multimodal_content: List of multimodal content
            mode: Query mode
            **kwargs: Additional parameters

        Returns:
            str: Cache key hash
        """
        # Create a normalized representation of the query parameters
        cache_data = {
            # Ignore pre-retry cache entries, which may contain partial answers.
            "version": 2,
            "query": query.strip(),
            "mode": mode,
        }

        # Normalize multimodal content for stable caching
        normalized_content = []
        if multimodal_content:
            for item in multimodal_content:
                if isinstance(item, dict):
                    normalized_item = {}
                    for key, value in item.items():
                        # File contents affect the answer, so use their digest instead
                        # of the basename. Same-named files may contain different media.
                        if key in [
                            "img_path",
                            "image_path",
                            "file_path",
                        ] and isinstance(value, str):
                            file_fingerprint = self._fingerprint_local_file(value)
                            if file_fingerprint is not None:
                                normalized_item[f"{key}_sha256"] = file_fingerprint
                            else:
                                # Preserve the complete value for unavailable local
                                # paths and URLs so equal basenames cannot collide.
                                normalized_item[key] = value
                        # For large content, create a hash instead of storing directly
                        elif (
                            key in ["table_data", "table_body"]
                            and isinstance(value, str)
                            and len(value) > 200
                        ):
                            normalized_item[f"{key}_hash"] = hashlib.md5(
                                value.encode()
                            ).hexdigest()
                        else:
                            normalized_item[key] = value
                    normalized_content.append(normalized_item)
                else:
                    normalized_content.append(item)

        cache_data["multimodal_content"] = normalized_content

        # Every forwarded query option can affect retrieval or generation.
        # Keep them nested so they cannot overwrite the core cache fields.
        cache_data["query_options"] = self._normalize_query_options(kwargs)

        # Generate hash from the cache data
        cache_str = json.dumps(cache_data, sort_keys=True, ensure_ascii=False)
        cache_hash = hashlib.md5(cache_str.encode()).hexdigest()

        return f"multimodal_query:{cache_hash}"

    @overload
    async def aquery(
        self,
        query: str,
        mode: str = "mix",
        system_prompt: str | None = None,
        return_multimodal_context: Literal[False] = False,
        **kwargs,
    ) -> str | AsyncIterator[str]: ...

    @overload
    async def aquery(
        self,
        query: str,
        mode: str = "mix",
        system_prompt: str | None = None,
        return_multimodal_context: Literal[True] = ...,
        **kwargs,
    ) -> QueryResultWithContext: ...

    async def aquery(
        self, query: str, mode: str = "mix", system_prompt: str | None = None, **kwargs
    ) -> str | QueryResultWithContext | AsyncIterator[str]:
        """
        Pure text query - directly calls LightRAG's query functionality

        Args:
            query: Query text
            mode: Query mode ("local", "global", "hybrid", "naive", "mix", "bypass")
            system_prompt: Optional system prompt to include.
            **kwargs: Other query parameters, will be passed to QueryParam
                - vlm_enhanced: bool, default True when vision_model_func is available.
                  If True, will parse image paths in retrieved context and replace them
                  with base64 encoded images for VLM processing.

        Returns:
            Query result, or an async iterator when stream=True.
        """

        async def _execute_text_query():
            if self.lightrag is None:
                raise ValueError(
                    "No LightRAG instance available. Please process documents first or provide a pre-initialized LightRAG instance."
                )

            # Check if VLM enhanced query should be used
            vlm_enhanced = kwargs.pop("vlm_enhanced", None)
            return_multimodal_context = kwargs.pop("return_multimodal_context", False)

            # Auto-determine VLM enhanced based on availability
            if vlm_enhanced is None:
                vlm_enhanced = (
                    hasattr(self, "vision_model_func")
                    and self.vision_model_func is not None
                )

            # Use VLM enhanced query if enabled and available
            if (
                vlm_enhanced
                and hasattr(self, "vision_model_func")
                and self.vision_model_func
            ):
                return await self.aquery_vlm_enhanced(
                    query,
                    mode=mode,
                    system_prompt=system_prompt,
                    return_multimodal_context=return_multimodal_context,
                    **kwargs,
                )
            elif vlm_enhanced and (
                not hasattr(self, "vision_model_func") or not self.vision_model_func
            ):
                self.logger.warning(
                    "VLM enhanced query requested but vision_model_func is not available, falling back to normal query"
                )

            # Create query parameters
            query_param = QueryParam(mode=mode, **kwargs)

            self.logger.info(f"Executing text query: {query[:100]}...")
            self.logger.info(f"Query mode: {mode}")

            citation_context = ""
            if (
                return_multimodal_context
                and query_param.mode != "bypass"
                and not (query_param.only_need_context or query_param.only_need_prompt)
            ):
                context_param = replace(
                    query_param,
                    only_need_prompt=True,
                    only_need_context=False,
                    stream=False,
                )
                citation_context = await self.lightrag.aquery(
                    query, param=context_param, system_prompt=system_prompt
                )
            # Call LightRAG's query method
            result = await self.lightrag.aquery(
                query, param=query_param, system_prompt=system_prompt
            )

            self.logger.info("Text query completed")
            if return_multimodal_context:
                return {
                    "response": result,
                    "multimodal_context": self.extract_multimodal_citations(
                        result
                        if (
                            query_param.only_need_context
                            or query_param.only_need_prompt
                        )
                        else citation_context
                    ),
                    "vision_input_images": [],
                }
            return result

        return await self._run_with_query_callbacks(query, mode, _execute_text_query)

    async def aquery_with_multimodal(
        self,
        query: str,
        multimodal_content: List[Dict[str, Any]] = None,
        mode: str = "mix",
        system_prompt: str | None = None,
        **kwargs,
    ) -> str:
        """
        Multimodal query - combines text and multimodal content for querying

        Args:
            query: Base query text
            multimodal_content: List of multimodal content, each element contains:
                - type: Content type ("image", "table", "equation", etc.)
                - Other fields depend on type (e.g., img_path, table_data, latex, etc.)
            mode: Query mode ("local", "global", "hybrid", "naive", "mix", "bypass")
            system_prompt: Optional system prompt to include in the query
            **kwargs: Other query parameters, will be passed to QueryParam

        Returns:
            str: Query result

        Examples:
            # Pure text query
            result = await rag.query_with_multimodal("What is machine learning?")

            # Image query
            result = await rag.query_with_multimodal(
                "Analyze the content in this image",
                multimodal_content=[{
                    "type": "image",
                    "img_path": "./image.jpg"
                }]
            )

            # Table query
            result = await rag.query_with_multimodal(
                "Analyze the data trends in this table",
                multimodal_content=[{
                    "type": "table",
                    "table_data": "Name,Age\nAlice,25\nBob,30"
                }]
            )
        """

        async def _execute_multimodal_query():
            # Ensure LightRAG is initialized
            init_result = await self._ensure_lightrag_initialized()
            if not init_result or not init_result.get("success"):
                raise RuntimeError(
                    f"LightRAG initialization failed: {(init_result or {}).get('error', 'unknown error')}"
                )

            self.logger.info(f"Executing multimodal query: {query[:100]}...")
            self.logger.info(f"Query mode: {mode}")

            # If no multimodal content, fallback to pure text query
            if not multimodal_content:
                self.logger.info("No multimodal content provided, executing text query")
                return await self.aquery(
                    query, mode=mode, system_prompt=system_prompt, **kwargs
                )

            # Streaming results are single-use async iterators; never cache them as full answers.
            use_cache = not kwargs.get("stream", False)

            # Generate cache key for multimodal query
            cache_key = None
            if use_cache:
                cache_key = self._generate_multimodal_cache_key(
                    query,
                    multimodal_content,
                    mode,
                    system_prompt=system_prompt,
                    **kwargs,
                )

            # Check cache if available and enabled
            cached_result = None
            if (
                use_cache
                and hasattr(self, "lightrag")
                and self.lightrag
                and hasattr(self.lightrag, "llm_response_cache")
                and self.lightrag.llm_response_cache
            ):
                if self.lightrag.llm_response_cache.global_config.get(
                    "enable_llm_cache", True
                ):
                    try:
                        cached_result = (
                            await self.lightrag.llm_response_cache.get_by_id(cache_key)
                        )
                        if cached_result and isinstance(cached_result, dict):
                            result_content = cached_result.get("return")
                            if result_content:
                                self.logger.info(
                                    f"Multimodal query cache hit: {cache_key[:16]}..."
                                )
                                return result_content
                    except Exception as e:
                        self.logger.debug(
                            f"Error accessing multimodal query cache: {e}"
                        )

            # Process multimodal content to generate enhanced query text
            (
                enhanced_query,
                descriptions_complete,
            ) = await self._process_multimodal_query_content(query, multimodal_content)

            self.logger.info(
                f"Generated enhanced query length: {len(enhanced_query)} characters"
            )

            # Execute enhanced query
            result = await self.aquery(
                enhanced_query, mode=mode, system_prompt=system_prompt, **kwargs
            )

            # Save to cache if available and enabled
            if (
                isinstance(result, str)
                and use_cache
                and descriptions_complete
                and hasattr(self, "lightrag")
                and self.lightrag
                and hasattr(self.lightrag, "llm_response_cache")
                and self.lightrag.llm_response_cache
            ):
                if self.lightrag.llm_response_cache.global_config.get(
                    "enable_llm_cache", True
                ):
                    try:
                        # Create cache entry for multimodal query
                        cache_entry = {
                            "return": result,
                            "cache_type": "multimodal_query",
                            "original_query": query,
                            "multimodal_content_count": len(multimodal_content),
                            "mode": mode,
                        }

                        await self.lightrag.llm_response_cache.upsert(
                            {cache_key: cache_entry}
                        )
                        self.logger.info(
                            f"Saved multimodal query result to cache: {cache_key[:16]}..."
                        )
                    except Exception as e:
                        self.logger.debug(
                            f"Error saving multimodal query to cache: {e}"
                        )

            # Ensure cache is persisted to disk
            if (
                use_cache
                and hasattr(self, "lightrag")
                and self.lightrag
                and hasattr(self.lightrag, "llm_response_cache")
                and self.lightrag.llm_response_cache
            ):
                try:
                    await self.lightrag.llm_response_cache.index_done_callback()
                except Exception as e:
                    self.logger.debug(f"Error persisting multimodal query cache: {e}")

            self.logger.info("Multimodal query completed")
            return result

        return await self._run_with_query_callbacks(
            query, mode, _execute_multimodal_query
        )

    @overload
    async def aquery_vlm_enhanced(
        self,
        query: str,
        mode: str = "mix",
        system_prompt: str | None = None,
        extra_safe_dirs: list[str] | None = None,
        return_multimodal_context: Literal[False] = False,
        **kwargs,
    ) -> str | AsyncIterator[str]: ...

    @overload
    async def aquery_vlm_enhanced(
        self,
        query: str,
        mode: str = "mix",
        system_prompt: str | None = None,
        extra_safe_dirs: list[str] | None = None,
        return_multimodal_context: Literal[True] = ...,
        **kwargs,
    ) -> QueryResultWithContext: ...

    async def aquery_vlm_enhanced(
        self,
        query: str,
        mode: str = "mix",
        system_prompt: str | None = None,
        extra_safe_dirs: list[str] | None = None,
        return_multimodal_context: bool = False,
        **kwargs,
    ) -> str | QueryResultWithContext | AsyncIterator[str]:
        """
        VLM enhanced query - replaces image paths in retrieved context with base64 encoded images for VLM processing

        Args:
            query: User query
            mode: Underlying LightRAG query mode
            system_prompt: Optional system prompt to include
            extra_safe_dirs: Optional list of additional safe directories to allow images from
            return_multimodal_context: If True, include retrieved references and images sent to the VLM.
            **kwargs: Other query parameters

        Returns:
            VLM query result, or dict when return_multimodal_context=True, or an async iterator when stream=True.
        """

        async def _execute_vlm_query():
            # Ensure VLM is available
            if not hasattr(self, "vision_model_func") or not self.vision_model_func:
                raise ValueError(
                    "VLM enhanced query requires vision_model_func. "
                    "Please provide a vision model function when initializing RAGAnything."
                )

            # Ensure LightRAG is initialized
            init_result = await self._ensure_lightrag_initialized()
            if not init_result or not init_result.get("success"):
                raise RuntimeError(
                    f"LightRAG initialization failed: {(init_result or {}).get('error', 'unknown error')}"
                )

            self.logger.info(f"Executing VLM enhanced query: {query[:100]}...")

            query_param = QueryParam(mode=mode, **kwargs)
            # Bypass and retrieval-only requests must return LightRAG's result
            # without image processing or additional answer generation.
            if (
                query_param.mode == "bypass"
                or query_param.only_need_context
                or query_param.only_need_prompt
            ):
                result = await self.lightrag.aquery(
                    query, param=query_param, system_prompt=system_prompt
                )

                if return_multimodal_context:
                    return {
                        "response": result,
                        "multimodal_context": self.extract_multimodal_citations(result)
                        if isinstance(result, str) and query_param.mode != "bypass"
                        else [],
                        "vision_input_images": [],
                    }
                return result

            # 1. Get original retrieval prompt (without generating final answer)
            query_param.only_need_prompt = True
            raw_prompt = await self.lightrag.aquery(query, param=query_param)

            self.logger.debug("Retrieved raw prompt from LightRAG")

            # 2. Extract and process image paths
            enhanced_prompt, prepared_images = await self._process_image_paths_for_vlm(
                raw_prompt, extra_safe_dirs=extra_safe_dirs
            )

            if not prepared_images:
                self.logger.info("No valid images found, falling back to normal query")
                # Fallback to normal query
                query_param = QueryParam(mode=mode, **kwargs)
                res = await self.lightrag.aquery(
                    query, param=query_param, system_prompt=system_prompt
                )
                if return_multimodal_context:
                    return {
                        "response": res,
                        "multimodal_context": self.extract_multimodal_citations(
                            raw_prompt
                        ),
                        "vision_input_images": [],
                    }
                return res

            self.logger.info(f"Processed {len(prepared_images)} images for VLM")

            # 3. Build VLM message format
            messages, vision_input_images = self._build_vlm_messages_with_images(
                enhanced_prompt, query, system_prompt, prepared_images
            )
            # Preserve prior turns before the current multimodal user message.
            if query_param.conversation_history:
                messages[1:1] = query_param.conversation_history

            # 4. Call VLM for question answering
            result = await self._call_vlm_with_multimodal_content(
                messages, stream=query_param.stream
            )

            self.logger.info("VLM enhanced query completed")
            if return_multimodal_context:
                return {
                    "response": result,
                    "multimodal_context": self.extract_multimodal_citations(raw_prompt),
                    "vision_input_images": vision_input_images,
                }
            return result

        return await self._run_with_query_callbacks(query, mode, _execute_vlm_query)

    async def _process_multimodal_query_content(
        self, base_query: str, multimodal_content: List[Dict[str, Any]]
    ) -> tuple[str, bool]:
        """
        Process multimodal query content to generate enhanced query text

        Args:
            base_query: Base query text
            multimodal_content: List of multimodal content

        Returns:
            The enhanced query and whether it can be used to cache an answer.
        """
        self.logger.info("Starting multimodal query content processing...")

        enhanced_parts = [f"User query: {base_query}"]
        descriptions_complete = True

        for i, content in enumerate(multimodal_content):
            content = normalize_chart_item(content)
            content_type = content.get("type", "unknown")
            self.logger.info(
                f"Processing {i + 1}/{len(multimodal_content)} multimodal content: {content_type}"
            )

            try:
                # Get appropriate processor
                processor = get_processor_for_type(self.modal_processors, content_type)

                if processor:
                    # Generate content description
                    (
                        description,
                        succeeded,
                    ) = await self._generate_query_content_description(
                        processor, content, content_type
                    )
                    descriptions_complete = descriptions_complete and succeeded
                    enhanced_parts.append(
                        f"\nRelated {content_type} content: {description}"
                    )
                else:
                    # If no appropriate processor, use basic description
                    basic_desc = str(content)[:200]
                    enhanced_parts.append(
                        f"\nRelated {content_type} content: {basic_desc}"
                    )

            except Exception as e:
                self.logger.error(f"Error processing multimodal content: {str(e)}")
                descriptions_complete = False
                # Continue processing other content
                continue

        enhanced_query = "\n".join(enhanced_parts)
        enhanced_query += self._prompt_templates["QUERY_ENHANCEMENT_SUFFIX"]

        self.logger.info("Multimodal query content processing completed")
        return enhanced_query, descriptions_complete

    async def _generate_query_content_description(
        self, processor, content: Dict[str, Any], content_type: str
    ) -> tuple[str, bool]:
        """
        Generate content description for query

        Args:
            processor: Multimodal processor
            content: Content data
            content_type: Content type

        Returns:
            The content description and whether it was generated without an error.
        """
        try:
            if content_type == "image":
                description = await self._describe_image_for_query(processor, content)
            elif content_type == "table":
                description = await self._describe_table_for_query(processor, content)
            elif content_type == "equation":
                description = await self._describe_equation_for_query(
                    processor, content
                )
            else:
                description = await self._describe_generic_for_query(
                    processor, content, content_type
                )
        except Exception as e:
            self.logger.error(f"Error generating {content_type} description: {str(e)}")
            return f"{content_type} content: {str(content)[:100]}", False

        return description, True

    async def _describe_image_for_query(
        self, processor, content: Dict[str, Any]
    ) -> str:
        """Generate image description for query"""
        image_path = content.get("img_path")
        captions = normalize_caption_list(
            content.get("image_caption", content.get("img_caption", []))
        )
        footnotes = normalize_caption_list(
            content.get("image_footnote", content.get("img_footnote", []))
        )

        if image_path and Path(image_path).exists():
            # If image exists, use vision model to generate description
            image_base64 = processor._encode_image_to_base64(image_path)
            if image_base64:
                prompt = self._prompt_templates["QUERY_IMAGE_DESCRIPTION"]
                description = await processor.modal_caption_func(
                    prompt,
                    image_data=image_base64,
                    system_prompt=self._prompt_templates["QUERY_IMAGE_ANALYST_SYSTEM"],
                )
                return description

        # If image doesn't exist or processing failed, use existing information
        parts = []
        if image_path:
            parts.append(f"Image path: {image_path}")
        if captions:
            parts.append(f"Image captions: {', '.join(captions)}")
        if footnotes:
            parts.append(f"Image footnotes: {', '.join(footnotes)}")

        return "; ".join(parts) if parts else "Image content information incomplete"

    async def _describe_table_for_query(
        self, processor, content: Dict[str, Any]
    ) -> str:
        """Generate table description for query"""
        table_data = format_table_body(get_table_body(content))
        table_caption = ", ".join(normalize_caption_list(content.get("table_caption")))

        prompt = self._prompt_templates["QUERY_TABLE_ANALYSIS"].format(
            table_data=table_data, table_caption=table_caption
        )

        description = await processor.modal_caption_func(
            prompt, system_prompt=self._prompt_templates["QUERY_TABLE_ANALYST_SYSTEM"]
        )

        return description

    async def _describe_equation_for_query(
        self, processor, content: Dict[str, Any]
    ) -> str:
        """Generate equation description for query"""
        latex = str(content.get("latex") or "").strip()
        if not latex:
            latex, _ = get_equation_text_and_format(content)
        equation_caption = ", ".join(
            normalize_caption_list(content.get("equation_caption"))
        )

        prompt = self._prompt_templates["QUERY_EQUATION_ANALYSIS"].format(
            latex=latex, equation_caption=equation_caption
        )

        description = await processor.modal_caption_func(
            prompt,
            system_prompt=self._prompt_templates["QUERY_EQUATION_ANALYST_SYSTEM"],
        )

        return description

    async def _describe_generic_for_query(
        self, processor, content: Dict[str, Any], content_type: str
    ) -> str:
        """Generate generic content description for query"""
        content_str = str(content)

        prompt = self._prompt_templates["QUERY_GENERIC_ANALYSIS"].format(
            content_type=content_type, content_str=content_str
        )

        description = await processor.modal_caption_func(
            prompt,
            system_prompt=self._prompt_templates["QUERY_GENERIC_ANALYST_SYSTEM"].format(
                content_type=content_type
            ),
        )

        return description

    async def _process_image_paths_for_vlm(
        self, prompt: str, extra_safe_dirs: List[str] = None
    ) -> tuple[str, list[_PreparedVisionImage]]:
        """
        Process image paths in prompt, keeping original paths and adding VLM markers

        Args:
            prompt: Original prompt
            extra_safe_dirs: Optional list of additional safe directories

        Returns:
            The processed prompt and the images indexed by its markers.
        """
        enhanced_prompt = prompt
        prepared_images: list[_PreparedVisionImage] = []

        # LightRAG 1.4.x json.dumps each retrieved chunk into the prompt, so the
        # newline after "Image Path: <path>" usually arrives as the two
        # characters backslash and "n". Select the last image suffix within
        # each field, so "chart.png v2.png" never loads the shorter file.
        # Only JSON records interpret transport escapes; literal backslashes
        # in plain-text paths remain part of the filename.
        plain_path_pattern = re.compile(
            rf"{_IMAGE_PATH_LABEL}[ \t]*(?![ \t])((?:(?!{_IMAGE_PATH_LABEL})[^\x00-\x1f])*)",
            re.IGNORECASE | re.MULTILINE,
        )
        json_path_pattern = re.compile(
            rf"{_JSON_IMAGE_PATH_LABEL}[ \t]*(?![ \t])"
            rf"((?:(?!{_JSON_IMAGE_PATH_LABEL})(?:"
            r"\\\\"
            r"|\\(?![\\fnrt]|u00(?:0b|1[c-f]))[^\r\n]"
            r'|[^"\\\x00-\x1f]'
            r"))*)"
            rf'(?={_JSON_IMAGE_PATH_LABEL}|\\(?:[fnrt]|u00(?:0b|1[c-f]))|["\x00-\x1f]|$)',
            re.IGNORECASE | re.MULTILINE,
        )
        image_suffix_pattern = re.compile(
            r"\.(?:jpe?g|png|gif|bmp|webp|tiff?)", re.IGNORECASE
        )
        suffix_delimiter_pattern = re.compile(r'[.,;:)\]]?(?:\\"|["\s]|$)')

        def replace_image_path(match, json_encoded):
            field = match.group(1)
            suffixes = list(image_suffix_pattern.finditer(field))
            if not suffixes or not suffix_delimiter_pattern.match(
                field, suffixes[-1].end()
            ):
                return match.group(0)
            path_end = suffixes[-1].end()
            image_path = field[:path_end].strip()
            if json_encoded:
                image_path = json.loads(f'"{image_path}"')
            self.logger.debug(f"Processing image path: '{image_path}'")

            # Validate path format (basic check)
            if not image_path or len(image_path) < 3:
                self.logger.warning(f"Invalid image path format: {image_path}")
                return match.group(0)  # Keep original

            # Use utility function to validate image file
            is_valid = validate_image_file(image_path)

            # Security check: only allow images from the workspace or output directories
            # to prevent indirect prompt injection from reading arbitrary system files.
            if is_valid:
                abs_image_path = Path(image_path).resolve()
                # Check if it's in the current working directory or subdirectories
                try:
                    is_in_cwd = abs_image_path.is_relative_to(Path.cwd())
                except ValueError:
                    is_in_cwd = False

                # If a config is available, check against working_dir and parser_output_dir
                is_in_safe_dir = is_in_cwd
                if hasattr(self, "config") and self.config:
                    try:
                        is_in_working = abs_image_path.is_relative_to(
                            Path(self.config.working_dir).resolve()
                        )
                        is_in_output = abs_image_path.is_relative_to(
                            Path(self.config.parser_output_dir).resolve()
                        )
                        is_in_safe_dir = is_in_safe_dir or is_in_working or is_in_output
                    except Exception:
                        pass

                # Check against extra safe directories if provided
                if not is_in_safe_dir and extra_safe_dirs:
                    for safe_dir in extra_safe_dirs:
                        try:
                            if abs_image_path.is_relative_to(Path(safe_dir).resolve()):
                                is_in_safe_dir = True
                                break
                        except Exception:
                            continue

                if not is_in_safe_dir:
                    self.logger.warning(
                        f"Blocking image path outside safe directories: {image_path}"
                    )
                    is_valid = False

            if not is_valid:
                self.logger.warning(
                    f"Image validation failed or path unsafe for: {image_path}"
                )
                return match.group(0)  # Keep original if validation fails

            try:
                # Encode image to base64 using utility function
                self.logger.debug(f"Attempting to encode image: {image_path}")
                image_base64 = encode_image_to_base64(image_path)
                if image_base64:
                    prepared_images.append(
                        _PreparedVisionImage(image_path, image_base64)
                    )
                    image_number = len(prepared_images)

                    # Keep original path info and add VLM marker
                    original = match.group(0)
                    path_end_in_match = match.start(1) - match.start() + path_end
                    result = (
                        f"{original[:path_end_in_match]}\n[VLM_IMAGE_{image_number}]"
                        f"{original[path_end_in_match:]}"
                    )
                    self.logger.debug(
                        f"Successfully processed image {image_number}: {image_path}"
                    )
                    return result
                else:
                    self.logger.error(f"Failed to encode image: {image_path}")
                    return match.group(0)  # Keep original if encoding failed

            except Exception as e:
                self.logger.error(f"Failed to process image {image_path}: {e}")
                return match.group(0)  # Keep original

        lines = []
        for line in prompt.split("\n"):
            if not _IMAGE_PATH_MARKER.search(line):
                lines.append(line)
                continue
            try:
                json_encoded = isinstance(json.loads(line), (dict, list))
            except json.JSONDecodeError:
                json_encoded = False
            pattern = json_path_pattern if json_encoded else plain_path_pattern
            lines.append(
                pattern.sub(lambda match: replace_image_path(match, json_encoded), line)
            )
        enhanced_prompt = "\n".join(lines)

        return enhanced_prompt, prepared_images

    def _build_vlm_messages_with_images(
        self,
        enhanced_prompt: str,
        user_query: str,
        system_prompt: str | None,
        prepared_images: list[_PreparedVisionImage],
    ) -> tuple[List[Dict], list[VisionInputImage]]:
        """
        Build VLM message format, using markers to correspond images with text positions

        Args:
            enhanced_prompt: Enhanced prompt with image markers
            user_query: User query

        Returns:
            The model messages and the retrieved image parts inserted into them.
        """
        # Build multimodal content
        content_parts = []
        vision_input_images: list[VisionInputImage] = []

        # Split text at image markers and insert images
        text_parts = enhanced_prompt.split("[VLM_IMAGE_")

        for i, text_part in enumerate(text_parts):
            if i == 0:
                # First text part
                if text_part.strip():
                    content_parts.append({"type": "text", "text": text_part})
            else:
                # Find marker number and insert corresponding image
                marker_match = re.match(r"(\d+)\](.*)", text_part, re.DOTALL)
                if marker_match:
                    image_num = (
                        int(marker_match.group(1)) - 1
                    )  # Convert to 0-based index
                    remaining_text = marker_match.group(2)

                    # Insert corresponding image
                    if 0 <= image_num < len(prepared_images):
                        image = prepared_images[image_num]
                        image_data = image.encoded_data
                        # Decode only enough base64 to identify the existing payload.
                        header_length = ((SIGNATURE_BYTES + 2) // 3) * 4
                        mime_type = image_mime_type(
                            base64.b64decode(image_data[:header_length])
                        )
                        if mime_type is None:
                            raise ValueError("Unsupported image format in VLM message")
                        content_parts.append(
                            {
                                "type": "image_url",
                                "image_url": {
                                    "url": f"data:{mime_type};base64,{image_data}"
                                },
                            }
                        )

                        vision_input_images.append(
                            {
                                "id": f"img_{len(vision_input_images) + 1}",
                                "path": image.path,
                            }
                        )

                    # Insert remaining text
                    if remaining_text.strip():
                        content_parts.append({"type": "text", "text": remaining_text})

        # Add user question
        content_parts.append(
            {
                "type": "text",
                "text": f"\n\nUser Question: {user_query}\n\nPlease answer based on the context and images provided.",
            }
        )
        base_system_prompt = "You are a helpful assistant that can analyze both text and image content to provide comprehensive answers."

        if system_prompt:
            full_system_prompt = base_system_prompt + " " + system_prompt
        else:
            full_system_prompt = base_system_prompt

        return [
            {
                "role": "system",
                "content": full_system_prompt,
            },
            {
                "role": "user",
                "content": content_parts,
            },
        ], vision_input_images

    async def _call_vlm_with_multimodal_content(
        self, messages: List[Dict], stream: bool = False
    ) -> str | AsyncIterator[str]:
        """
        Call VLM to process multimodal content

        Args:
            messages: VLM message format
            stream: Request a streaming response from the vision model.

        Returns:
            VLM response, or an async iterator when streaming is requested.
        """
        try:
            user_message = messages[-1]
            content = user_message["content"]
            system_prompt = messages[0]["content"]
            stream_options = {"stream": True} if stream else {}

            if isinstance(content, str):
                # Pure text mode
                result = await self.vision_model_func(
                    content, system_prompt=system_prompt, **stream_options
                )
            else:
                # Multimodal mode - pass complete messages directly to VLM
                result = await self.vision_model_func(
                    "",  # Empty prompt since we're using messages format
                    messages=messages,
                    **stream_options,
                )

            return result

        except Exception as e:
            self.logger.error(f"VLM call failed: {e}")
            raise

    def extract_multimodal_citations(self, text: str) -> list[MultimodalCitation]:
        """Read asset references from retrieved chunks, preserving complete paths."""
        if not isinstance(text, str) or not text:
            return []
        # LightRAG serializes chunk content and graph descriptions into JSON rows.
        encoded_fields = re.findall(
            r'"(?:content|description)"\s*:\s*("(?:\\.|[^"\\])*")', text
        )
        sources = (
            [json.loads(value) for value in encoded_fields]
            if encoded_fields
            else [text]
        )
        citations = []
        seen = set()
        pattern = re.compile(
            rf"(?:Table Image Path:|table_img_path:|image_path:|{_IMAGE_PATH_LABEL})[ \t]*([^\r\n]+)",
            re.IGNORECASE,
        )
        for source in sources:
            for match in pattern.finditer(source):
                path = match.group(1).strip()
                if len(path) >= 2 and path[0] == path[-1] and path[0] in ('"', "'"):
                    path = path[1:-1]
                if not path or path.lower() == "none" or path in seen:
                    continue
                seen.add(path)
                kind = (
                    "table_image"
                    if match.group(0).lower().startswith(("table image", "table_img"))
                    else "image"
                )
                citations.append({"type": kind, "path": path})
        return citations

    # Synchronous versions of query methods
    @overload
    def query(
        self,
        query: str,
        mode: str = "mix",
        return_multimodal_context: Literal[False] = False,
        **kwargs,
    ) -> str | AsyncIterator[str]: ...

    @overload
    def query(
        self,
        query: str,
        mode: str = "mix",
        return_multimodal_context: Literal[True] = ...,
        **kwargs,
    ) -> QueryResultWithContext: ...

    def query(
        self,
        query: str,
        mode: str = "mix",
        return_multimodal_context: bool = False,
        **kwargs,
    ) -> str | QueryResultWithContext | AsyncIterator[str]:
        """
        Synchronous version of pure text query

        Args:
            query: Query text
            mode: Query mode ("local", "global", "hybrid", "naive", "mix", "bypass")
            return_multimodal_context: If True, returns dict with response and multimodal citations
            **kwargs: Other query parameters, will be passed to QueryParam
                - vlm_enhanced: bool, default True when vision_model_func is available.
                  If True, will parse image paths in retrieved context and replace them
                  with base64 encoded images for VLM processing.

        Returns:
            str or dict: Query result
        """
        loop = always_get_an_event_loop()
        return loop.run_until_complete(
            self.aquery(
                query,
                mode=mode,
                return_multimodal_context=return_multimodal_context,
                **kwargs,
            )
        )

    def query_with_multimodal(
        self,
        query: str,
        multimodal_content: List[Dict[str, Any]] = None,
        mode: str = "mix",
        **kwargs,
    ) -> str:
        """
        Synchronous version of multimodal query

        Args:
            query: Base query text
            multimodal_content: List of multimodal content, each element contains:
                - type: Content type ("image", "table", "equation", etc.)
                - Other fields depend on type (e.g., img_path, table_data, latex, etc.)
            mode: Query mode ("local", "global", "hybrid", "naive", "mix", "bypass")
            **kwargs: Other query parameters, will be passed to QueryParam

        Returns:
            str: Query result
        """
        loop = always_get_an_event_loop()
        return loop.run_until_complete(
            self.aquery_with_multimodal(query, multimodal_content, mode=mode, **kwargs)
        )
