"""
Batch processing functionality for RAGAnything

Contains methods for processing multiple documents in batch mode
"""

import asyncio
import logging
from pathlib import Path
from typing import List, Dict, Any, Optional, TYPE_CHECKING
import time

from .batch_inputs import iter_batch_candidates
from .batch_parser import BatchParser, BatchProcessingResult
from .base import DocStatus
from .document_controls import DocumentCancelledError
from .parse_options import apply_mineru_config_defaults

if TYPE_CHECKING:
    from .config import RAGAnythingConfig


class BatchMixin:
    """BatchMixin class containing batch processing functionality for RAGAnything"""

    # Type hints for mixin attributes (will be available when mixed into RAGAnything)
    config: "RAGAnythingConfig"
    logger: logging.Logger

    # Type hints for methods that will be available from other mixins
    async def _ensure_lightrag_initialized(self) -> None: ...
    async def process_document_complete(self, file_path: str, **kwargs) -> None: ...

    # ==========================================
    # ORIGINAL BATCH PROCESSING METHOD (RESTORED)
    # ==========================================

    async def process_folder_complete(
        self,
        folder_path: str,
        output_dir: str = None,
        parse_method: str = None,
        display_stats: bool = None,
        split_by_character: str | None = None,
        split_by_character_only: bool = False,
        file_extensions: Optional[List[str]] = None,
        recursive: bool = None,
        max_workers: int = None,
        extract_knowledge_graph: bool | None = None,
    ):
        """
        Process all supported files in a folder

        Args:
            folder_path: Path to the folder containing files to process
            output_dir: Directory for parsed outputs (optional)
            parse_method: Parsing method to use (optional)
            display_stats: Whether to display statistics (optional)
            split_by_character: Character to split by (optional)
            split_by_character_only: Whether to split only by character (optional)
            file_extensions: List of file extensions to process (optional)
            recursive: Whether to process folders recursively (optional)
            max_workers: Maximum number of workers for concurrent processing (optional)
            extract_knowledge_graph: ``False`` indexes every file for vector
                retrieval only, without graph extraction (optional)

        Files waiting for a worker can be cancelled with ``cancel_document``; a
        cancelled file is reported in ``failed_files`` and does not stop the others.
        """
        if output_dir is None:
            output_dir = self.config.parser_output_dir
        if parse_method is None:
            parse_method = self.config.parse_method
        if display_stats is None:
            display_stats = True
        if file_extensions is None:
            file_extensions = self.config.supported_file_extensions
        if recursive is None:
            recursive = self.config.recursive_folder_processing
        if max_workers is None:
            max_workers = self.config.max_concurrent_files
        if max_workers < 1:
            raise ValueError("max_workers must be greater than zero")

        init_result = await self._ensure_lightrag_initialized()
        if not init_result or not init_result.get("success"):
            raise RuntimeError(
                f"LightRAG initialization failed: {(init_result or {}).get('error', 'unknown error')}"
            )

        # Get all files in the folder
        folder_path_obj = Path(folder_path)
        if not folder_path_obj.exists():
            raise FileNotFoundError(f"Folder not found: {folder_path}")

        # Collect files once and compare normalized suffixes so discovery is
        # case-insensitive on every platform.
        normalized_extensions = {
            ext.lower() if ext.startswith(".") else f".{ext.lower()}"
            for ext in file_extensions
        }
        output_path = Path(output_dir)
        candidates = iter_batch_candidates(folder_path_obj, recursive, output_path)
        files_to_process = [
            path
            for path in candidates
            if path.is_file() and path.suffix.lower() in normalized_extensions
        ]

        if not files_to_process:
            self.logger.warning(f"No supported files found in {folder_path}")
            return

        self.logger.info(
            f"Found {len(files_to_process)} files to process in {folder_path}"
        )

        # Create output directory if it doesn't exist
        output_path.mkdir(parents=True, exist_ok=True)

        # Process files with controlled concurrency
        semaphore = asyncio.Semaphore(max_workers)
        tasks = []

        def file_key(file_path: Path) -> str:
            if len(file_path.relative_to(folder_path_obj).parents) > 1:
                return str(file_path.relative_to(folder_path_obj))
            return self._get_file_reference(str(file_path))

        # Register queued files so ``cancel_document`` reaches them; a failed
        # initialization is reported per file by the workers below, as before.
        try:
            init_result = await self._ensure_lightrag_initialized()
        except Exception:
            init_result = {"success": False}
        lightrag = getattr(self, "lightrag", None)
        queued = {}
        if lightrag is not None and (
            not isinstance(init_result, dict) or init_result.get("success", True)
        ):
            for file_path in files_to_process:
                slot = self._ingestion(queued=True)
                slot.add(file_key(file_path))
                slot.add_path(file_path)
                queued[file_path] = slot

        async def process_single_file(file_path: Path):
            async with semaphore:
                is_in_subdir = (
                    lambda file_path, dir_path: (
                        len(file_path.relative_to(dir_path).parents) > 1
                    )
                )(file_path, folder_path_obj)

                try:
                    await self.process_document_complete(
                        str(file_path),
                        output_dir=(
                            output_dir
                            if not is_in_subdir
                            else str(
                                output_path
                                / file_path.parent.relative_to(folder_path_obj)
                            )
                        ),
                        parse_method=parse_method,
                        split_by_character=split_by_character,
                        split_by_character_only=split_by_character_only,
                        file_name=(
                            None
                            if not is_in_subdir
                            else str(file_path.relative_to(folder_path_obj))
                        ),
                        extract_knowledge_graph=extract_knowledge_graph,
                    )
                    return True, str(file_path), None
                except Exception as e:
                    self.logger.error(f"Failed to process {file_path}: {str(e)}")
                    return False, str(file_path), str(e)
                finally:
                    # A new submission must not inherit this file's cancellation.
                    if slot := queued.pop(file_path, None):
                        slot.close()

        try:
            # Create tasks for all files
            for file_path in files_to_process:
                task = asyncio.create_task(process_single_file(file_path))
                tasks.append(task)

            # Wait for all tasks to complete
            results = await asyncio.gather(*tasks, return_exceptions=True)
        finally:
            for slot in queued.values():
                slot.close()

        # Process results
        successful_files = []
        failed_files = []
        for path, result in zip(files_to_process, results):
            # gather returns a cancelled child here. Cancelling the folder
            # itself still raises at the await above.
            if isinstance(result, asyncio.CancelledError):
                failed_files.append((str(path), "cancelled"))
            elif isinstance(result, Exception):
                failed_files.append((str(path), str(result)))
            else:
                success, file_path, error = result
                if success:
                    successful_files.append(file_path)
                else:
                    failed_files.append((file_path, error))

        # Display statistics if requested
        if display_stats:
            self.logger.info("Processing complete!")
            self.logger.info(f"  Successful: {len(successful_files)} files")
            self.logger.info(f"  Failed: {len(failed_files)} files")
            if failed_files:
                self.logger.warning("Failed files:")
                for file_path, error in failed_files:
                    self.logger.warning(f"  - {file_path}: {error}")

    # ==========================================
    # NEW ENHANCED BATCH PROCESSING METHODS
    # ==========================================

    def process_documents_batch(
        self,
        file_paths: List[str],
        output_dir: Optional[str] = None,
        parse_method: Optional[str] = None,
        max_workers: Optional[int] = None,
        recursive: Optional[bool] = None,
        show_progress: bool = True,
        incremental: bool = False,
        **kwargs,
    ) -> BatchProcessingResult:
        """
        Process multiple documents in batch using the new BatchParser

        Args:
            file_paths: List of file paths or directories to process
            output_dir: Output directory for parsed files
            parse_method: Parsing method to use
            max_workers: Maximum number of workers for parallel processing
            recursive: Whether to process directories recursively
            show_progress: Whether to show progress bar
            incremental: Whether to skip files unchanged since the last successful batch run
            **kwargs: Additional arguments passed to the parser

        Returns:
            BatchProcessingResult: Results of the batch processing
        """
        # Use config defaults if not specified
        if output_dir is None:
            output_dir = self.config.parser_output_dir
        if parse_method is None:
            parse_method = self.config.parse_method
        if max_workers is None:
            max_workers = self.config.max_concurrent_files
        if recursive is None:
            recursive = self.config.recursive_folder_processing

        # Create batch parser
        batch_parser = BatchParser(
            parser_type=self.config.parser,
            max_workers=max_workers,
            show_progress=show_progress,
            skip_installation_check=True,  # Skip installation check for better UX
        )

        apply_mineru_config_defaults(self.config, kwargs)
        return batch_parser.process_batch(
            file_paths=file_paths,
            output_dir=output_dir,
            parse_method=parse_method,
            recursive=recursive,
            incremental=incremental,
            **kwargs,
        )

    async def process_documents_batch_async(
        self,
        file_paths: List[str],
        output_dir: Optional[str] = None,
        parse_method: Optional[str] = None,
        max_workers: Optional[int] = None,
        recursive: Optional[bool] = None,
        show_progress: bool = True,
        incremental: bool = False,
        **kwargs,
    ) -> BatchProcessingResult:
        """
        Asynchronously process multiple documents in batch

        Args:
            file_paths: List of file paths or directories to process
            output_dir: Output directory for parsed files
            parse_method: Parsing method to use
            max_workers: Maximum number of workers for parallel processing
            recursive: Whether to process directories recursively
            show_progress: Whether to show progress bar
            incremental: Whether to skip files unchanged since the last successful batch run
            **kwargs: Additional arguments passed to the parser

        Returns:
            BatchProcessingResult: Results of the batch processing
        """
        # Use config defaults if not specified
        if output_dir is None:
            output_dir = self.config.parser_output_dir
        if parse_method is None:
            parse_method = self.config.parse_method
        if max_workers is None:
            max_workers = self.config.max_concurrent_files
        if recursive is None:
            recursive = self.config.recursive_folder_processing

        # Create batch parser
        batch_parser = BatchParser(
            parser_type=self.config.parser,
            max_workers=max_workers,
            show_progress=show_progress,
            skip_installation_check=True,  # Skip installation check for better UX
        )

        apply_mineru_config_defaults(self.config, kwargs)
        return await batch_parser.process_batch_async(
            file_paths=file_paths,
            output_dir=output_dir,
            parse_method=parse_method,
            recursive=recursive,
            incremental=incremental,
            **kwargs,
        )

    def get_supported_file_extensions(self) -> List[str]:
        """Get list of supported file extensions for batch processing"""
        try:
            batch_parser = BatchParser(parser_type=self.config.parser)
            return batch_parser.get_supported_extensions()
        except Exception:
            self.logger.exception("Failed to get list of supported file extensions")
            return []

    def filter_supported_files(
        self, file_paths: List[str], recursive: Optional[bool] = None
    ) -> List[str]:
        """
        Filter file paths to only include supported file types

        Args:
            file_paths: List of file paths to filter
            recursive: Whether to process directories recursively

        Returns:
            List of supported file paths
        """
        if recursive is None:
            recursive = self.config.recursive_folder_processing

        batch_parser = BatchParser(parser_type=self.config.parser)
        return batch_parser.filter_supported_files(file_paths, recursive)

    async def process_documents_with_rag_batch(
        self,
        file_paths: List[str],
        output_dir: Optional[str] = None,
        parse_method: Optional[str] = None,
        max_workers: Optional[int] = None,
        recursive: Optional[bool] = None,
        show_progress: bool = True,
        incremental: bool = False,
        **kwargs,
    ) -> Dict[str, Any]:
        """
        Process documents in batch and then add them to RAG

        This method combines document parsing and RAG insertion:
        1. First, parse all documents using batch processing
        2. Then, process each successfully parsed document with RAG

        Args:
            file_paths: List of file paths or directories to process
            output_dir: Output directory for parsed files
            parse_method: Parsing method to use
            max_workers: Maximum number of workers for parallel processing
            recursive: Whether to process directories recursively
            show_progress: Whether to show progress bar
            incremental: Whether to skip files unchanged since the last successful batch run
            **kwargs: Additional arguments passed to the parser

        Returns:
            Dict containing both parse results and RAG processing results
        """
        start_time = time.time()
        callback_manager = getattr(self, "callback_manager", None)
        total_files = len(file_paths)

        if callback_manager is not None:
            callback_manager.dispatch(
                "on_batch_start",
                file_count=total_files,
            )

        # Use config defaults if not specified
        if output_dir is None:
            output_dir = self.config.parser_output_dir
        if parse_method is None:
            parse_method = self.config.parse_method
        if max_workers is None:
            max_workers = self.config.max_concurrent_files
        if recursive is None:
            recursive = self.config.recursive_folder_processing

        self.logger.info("Starting batch processing with RAG integration")

        # dry_run only shapes the parse plan; never forward it to ingestion.
        dry_run = kwargs.pop("dry_run", False)

        # Keep ingestion options out of parser calls and the parse manifest.
        parser_kwargs = {
            key: value
            for key, value in kwargs.items()
            if key
            not in {
                "display_stats",
                "split_by_character",
                "split_by_character_only",
                "doc_id",
                "file_name",
                "force_multimodal_reprocess",
                "extract_knowledge_graph",
            }
        }

        # Step 1: Parse documents in batch
        parse_result = await self.process_documents_batch_async(
            file_paths=file_paths,
            output_dir=output_dir,
            parse_method=parse_method,
            max_workers=max_workers,
            recursive=recursive,
            show_progress=show_progress,
            incremental=incremental,
            dry_run=dry_run,
            **parser_kwargs,
        )

        # Step 2: Process with RAG
        # Initialize RAG system
        if not parse_result.dry_run:
            init_result = await self._ensure_lightrag_initialized()
            if not init_result or not init_result.get("success"):
                raise RuntimeError(
                    f"LightRAG initialization failed: {(init_result or {}).get('error', 'unknown error')}"
                )

        # Then, process each successful file with RAG
        rag_results = {}

        rag_files = (
            []
            if parse_result.dry_run
            else parse_result.successful_files + parse_result.skipped_files
        )
        parse_skipped = set(parse_result.skipped_files)
        if rag_files:
            self.logger.info(f"Processing {len(rag_files)} files with RAG")

            # Queued files can be cancelled with ``cancel_document`` before their
            # turn comes up.
            lightrag = getattr(self, "lightrag", None)
            queued = {}
            for file_path in rag_files if lightrag is not None else []:
                slot = self._ingestion(queued=True)
                slot.add(self._get_file_reference(file_path))
                slot.add_path(file_path)
                queued[file_path] = slot

            try:
                # Process files with RAG (this could be parallelized in the future)
                for file_path in rag_files:
                    try:
                        verify_retry_completion = False
                        if file_path in parse_skipped:
                            # A parse manifest says nothing about ingestion in this
                            # workspace. Resolve the document ID via the parse cache
                            # (or parse once if this workspace has no cached result).
                            _, parsed_doc_id = await self.parse_document(
                                file_path,
                                output_dir=output_dir,
                                parse_method=parse_method,
                                display_stats=False,
                                **parser_kwargs,
                            )
                            doc_id = kwargs.get("doc_id")
                            if doc_id is None:
                                doc_id = parsed_doc_id
                            status = await self.lightrag.doc_status.get_by_id(doc_id)
                            multimodal_complete = (
                                status
                                and await self._get_multimodal_processed_flag(
                                    doc_id, status
                                )
                            )
                            if (
                                status
                                and status.get("status") == DocStatus.PROCESSED
                                and multimodal_complete
                                and not kwargs.get("force_multimodal_reprocess", False)
                            ):
                                rag_results[file_path] = {
                                    "status": "skipped",
                                    "processed": False,
                                }
                                continue
                            verify_retry_completion = (
                                multimodal_complete
                                and status.get("status") != DocStatus.PROCESSED
                                and not kwargs.get("force_multimodal_reprocess", False)
                            )

                        # Process the successfully parsed file with RAG
                        await self.process_document_complete(
                            file_path,
                            output_dir=output_dir,
                            parse_method=parse_method,
                            **kwargs,
                        )

                        if verify_retry_completion:
                            # process_document_complete skips the completed
                            # multimodal stage and restores PROCESSED itself; a
                            # retry that still did not end PROCESSED (e.g. the
                            # completion-status write failed) is a RAG failure.
                            status = await self.lightrag.doc_status.get_by_id(doc_id)
                            if (
                                not status
                                or status.get("status") != DocStatus.PROCESSED
                            ):
                                raise RuntimeError(
                                    f"RAG retry did not complete document {doc_id}"
                                )

                        # Get some statistics about the processed content
                        # This would require additional tracking in the RAG system
                        rag_results[file_path] = {
                            "status": "success",
                            "processed": True,
                        }

                    except DocumentCancelledError as e:
                        self.logger.info(f"Cancelled processing of {file_path}")
                        rag_results[file_path] = {
                            "status": "cancelled",
                            "error": str(e),
                            "processed": False,
                        }
                    except Exception as e:
                        self.logger.error(
                            f"Failed to process {file_path} with RAG: {str(e)}"
                        )
                        rag_results[file_path] = {
                            "status": "failed",
                            "error": str(e),
                            "processed": False,
                        }
                    finally:
                        if slot := queued.pop(file_path, None):
                            slot.close()
            finally:
                for slot in queued.values():
                    slot.close()

        processing_time = time.time() - start_time

        successful_rag_files = len([r for r in rag_results.values() if r["processed"]])
        failed_rag_files = len(
            [r for r in rag_results.values() if r["status"] == "failed"]
        )
        skipped_rag_files = len(
            [r for r in rag_results.values() if r["status"] == "skipped"]
        )

        if callback_manager is not None:
            callback_manager.dispatch(
                "on_batch_complete",
                total_files=total_files,
                successful=successful_rag_files,
                failed=failed_rag_files,
                skipped=skipped_rag_files,
                duration_seconds=processing_time,
            )

        return {
            "parse_result": parse_result,
            "rag_results": rag_results,
            "total_processing_time": processing_time,
            "successful_rag_files": successful_rag_files,
            "failed_rag_files": failed_rag_files,
            "skipped_rag_files": skipped_rag_files,
        }
