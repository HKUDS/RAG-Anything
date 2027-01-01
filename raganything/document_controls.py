"""Per-document ingestion controls: optional graph extraction and cancellation.

LightRAG 1.4.x has a single pipeline per workspace. Its only cancellation
switch (``pipeline_status["cancellation_requested"]``) stops every document in
that pipeline, and knowledge-graph extraction cannot be turned off for a single
document. Both controls are therefore implemented here, keyed by document, on
top of the one hook all of LightRAG's text ingestion goes through:
``LightRAG._process_extract_entities``.

* A *vector-only* document has its chunks embedded and stored as usual, but its
  chunks are filtered out before entity/relation extraction, so nothing is
  written to the graph for it.
* A *cancelled* document makes the hook raise ``PipelineCancelledException``.
  LightRAG already handles that exception per document: the document is marked
  failed with a "cancelled" message and the pipeline carries on with the rest.

State lives on the LightRAG instance, so every ``RAGAnything`` object that
shares it (and every concurrent ingestion) sees the same controls. The opt-out
also lives in document status metadata until LightRAG deletes the record.

Every ingestion (or queue slot of a batch) is one :class:`Ingestion`. Cancelling
sets a flag on that ingestion only, so one document, one file path or one
resubmission can be stopped without touching the others, even when they share a
basename or a ``doc_id``. A cancelled ingestion only removes what it wrote
itself: a document that was already indexed before it started is left as found.

A cancelled document that cannot be deleted stays ``FAILED``. LightRAG retries
failed documents on its own, but only those whose content it still stores, so
the content is dropped, and chunks shared with another document are handed back
to it. The cancellation therefore holds across restarts.
"""

from __future__ import annotations

import asyncio
import inspect
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from contextvars import ContextVar
from copy import copy
from typing import Any, Awaitable, Callable, TypeVar

from lightrag.exceptions import PipelineCancelledException
from lightrag.utils import logger

from raganything.base import DocStatus

T = TypeVar("T")

_VECTOR_ONLY = "raganything_vector_only"
_CANCELLED = "raganything_cancelled"
_ATTR = "_raganything_document_controls"
CANCELLED_MESSAGE = "Cancelled by user"

# The ingestion the current task is running; only RAG-Anything's own stages read
# it. LightRAG's pipeline tasks may inherit it, so the extraction hook never does.
_current: ContextVar["Ingestion | None"] = ContextVar(
    "raganything_ingestion", default=None
)
# Document whose pre-run status snapshot is being restored after a cancel;
# preserve_controls skips re-stamping _VECTOR_ONLY from the aborted run.
_restoring_doc: ContextVar[str | None] = ContextVar(
    "raganything_restoring_doc", default=None
)


class DocumentCancelledError(Exception):
    """Raised by an ingestion that was cancelled through ``cancel_document``."""


class DocumentControls:
    """The ingestions of one LightRAG instance that can be cancelled."""

    def __init__(self) -> None:
        # Every ingestion that is running or queued.
        self.groups: list[Ingestion] = []
        # Cancelled documents whose data could not be deleted yet (LightRAG busy).
        self.kept: set[str] = set()
        self.hooked = False
        # One hand-back of shared chunks at a time.
        self.releasing = asyncio.Lock()
        # Futures of ingestions that are racing a stage against a cancel.
        self.waiters: set[asyncio.Future] = set()
        # Background retries of deletions LightRAG refused while it was busy.
        self.cleanups: set[asyncio.Task] = set()

    def live(self, *keys: str | None) -> list["Ingestion"]:
        """The ingestions that carry one of ``keys``."""
        wanted = set(_keys(*keys))
        return [g for g in self.groups if wanted.intersection(g.keys)]

    def wake(self) -> None:
        """Tell every ingestion racing a stage that a cancel was requested."""
        for waiter in list(self.waiters):
            loop = waiter.get_loop()
            loop.call_soon_threadsafe(lambda w=waiter: w.done() or w.set_result(None))


def _keys(*keys: str | None) -> list[str]:
    return [key for key in keys if key]


def path_key(file_path: str | os.PathLike | None) -> str | None:
    """The key that tells two files with the same basename apart."""
    return (
        os.path.normcase(os.path.abspath(os.fspath(file_path))) if file_path else None
    )


def is_sealed(record: Any) -> bool:
    """Whether ``record`` is the status of a cancelled document that was kept."""
    return bool(record and (record.get("metadata") or {}).get(_CANCELLED))


async def seal_document(lightrag: Any, doc_id: str) -> None:
    """Keep LightRAG's automatic recovery away from a cancelled document.

    LightRAG retries a failed document only while its content is stored: mark
    the status, then drop the content.
    """
    status = lightrag.doc_status
    record = await status.get_by_id(doc_id)
    if not record:
        return
    metadata = {**(record.get("metadata") or {}), _CANCELLED: True}
    await status.upsert(
        {
            doc_id: {
                **record,
                "status": DocStatus.FAILED,
                "error_msg": CANCELLED_MESSAGE,
                "metadata": metadata,
            }
        }
    )
    await status.index_done_callback()
    await lightrag.full_docs.delete([doc_id])
    await lightrag.full_docs.index_done_callback()


async def release_shared_chunks(
    lightrag: Any, doc_id: str, chunk_ids: Any = ()
) -> set[str] | None:
    """Hand the chunks ``doc_id`` shares back to the other documents using them.

    Chunk ids are content hashes, so the last writer of an identical chunk
    becomes its owner. ``chunk_ids`` adds chunks just written for ``doc_id``
    that its status may no longer list. A cancelled document never inherits.
    Returns the released ids (empty if none were shared), or ``None`` if
    ownership could not be proven or restored.
    """
    try:
        async with get_controls(lightrag).releasing:
            return await _release(lightrag, doc_id, set(chunk_ids))
    except Exception as exc:
        logger.warning(
            f"Could not prove chunk ownership for cancelled document {doc_id}: {exc}"
        )
        return None


class _RetainChunks:
    """Filter physical deletes for this one LightRAG call only."""

    def __init__(self, storage, retained):
        self.storage = storage
        self.retained = retained

    def __getattr__(self, name):
        return getattr(self.storage, name)

    async def delete(self, ids):
        if removable := set(ids) - self.retained:
            await self.storage.delete(list(removable))


async def delete_with_shared_chunks(
    lightrag: Any,
    doc_id: str,
    delete_llm_cache: bool,
    before_shared_delete: Callable[[], Awaitable[None]],
):
    """Let LightRAG delete only chunks with no surviving document."""
    # Keep concurrent deletes from choosing an owner that is being removed.
    async with get_controls(lightrag).releasing:
        status = lightrag.doc_status
        record = await status.get_by_id(doc_id)
        listed = (record or {}).get("chunks_list") or []
        graph_shared: set[str] = set()
        shared = await _release(lightrag, doc_id, set(), graph_shared)
        remaining = [key for key in listed if key not in graph_shared]
        success = False
        try:
            if graph_shared:
                await before_shared_delete()
            # When only vector-only documents survive, LightRAG must still see
            # the chunk ID to drop its graph references. Protect just the text
            # and vector rows without modifying the live instance's stores.
            core = lightrag
            if retained := shared - graph_shared:
                core = copy(lightrag)
                core.text_chunks = _RetainChunks(lightrag.text_chunks, retained)
                core.chunks_vdb = _RetainChunks(lightrag.chunks_vdb, retained)
            result = await core.adelete_by_doc_id(
                doc_id, delete_llm_cache=delete_llm_cache
            )
            outcome = (
                result.get("status")
                if isinstance(result, dict)
                else getattr(result, "status", None)
            )
            success = outcome == "success"
        finally:
            # A busy pipeline can refuse deletion. Keep the document's links
            # for a later attempt without undoing any intervening status update.
            if graph_shared and not success:
                current = await status.get_by_id(doc_id)
                if current and current.get("chunks_list") == remaining:
                    await status.upsert(
                        {
                            doc_id: {
                                **current,
                                "chunks_list": listed,
                                "chunks_count": len(listed),
                            }
                        }
                    )
                    await status.index_done_callback()

        if success and shared and not remaining:
            # LightRAG's zero-chunk fast path skips these document indexes.
            for storage in (lightrag.full_entities, lightrag.full_relations):
                await storage.delete([doc_id])
                await storage.index_done_callback()
        return result


async def _release(
    lightrag: Any, doc_id: str, owned: set[str], graph_shared: set[str] | None = None
) -> set[str]:
    status = lightrag.doc_status
    record = await status.get_by_id(doc_id)
    listed = (record or {}).get("chunks_list") or []
    owned.update(listed)
    if record and not owned:
        return set()

    heirs: dict[str, tuple[str, str, str]] = {}  # the oldest other user
    page, seen_self = 1, False
    while True:
        # Sorted by creation: a record updated meanwhile cannot move between
        # pages (MongoDB would ignore "id" and sort by update time).
        records, total = await status.get_docs_paginated(
            page=page, page_size=200, sort_field="created_at", sort_direction="asc"
        )
        seen_self = seen_self or any(other_id == doc_id for other_id, _ in records)
        ids = [other_id for other_id, _ in records if other_id != doc_id]
        # The listing is not enough: some backends (PostgreSQL) leave
        # chunks_list empty in it, so read the records themselves.
        others = await status.get_by_ids(ids) if ids else []
        # A store may log its own failure and answer with nothing (OpenSearch);
        # that is not proof that nobody else uses a chunk.
        if len(others) != len(ids) or not all(others):
            raise RuntimeError("the status store did not return every record")
        for other_id, other in zip(ids, others):
            if is_sealed(other) or other.get("error_msg") == CANCELLED_MESSAGE:
                continue
            heir = (str(other.get("created_at")), other_id, other.get("file_path"))
            for chunk_id in owned.intersection(other.get("chunks_list") or []):
                heirs[chunk_id] = min(heirs.get(chunk_id, heir), heir)
                if graph_shared is not None and not (other.get("metadata") or {}).get(
                    _VECTOR_ONLY
                ):
                    graph_shared.add(chunk_id)
        if page * 200 >= total:
            break
        page += 1
    if seen_self != bool(record):
        raise RuntimeError("the status listing and the record disagree")
    if not heirs:
        return set()

    text_chunks, vectors = lightrag.text_chunks, lightrag.chunks_vdb
    updates = {}
    for chunk_id, row in zip(heirs, await text_chunks.get_by_ids(list(heirs))):
        if not row:
            continue
        vector = await vectors.get_by_id(chunk_id)
        owners = {row.get("full_doc_id"), (vector or {}).get("full_doc_id")}
        if doc_id in owners:  # either store may have been written last
            updates[chunk_id] = {
                **row,
                "full_doc_id": heirs[chunk_id][1],
                "file_path": heirs[chunk_id][2],
            }
            if row.get("full_doc_id") != heirs[chunk_id][1]:
                # Identical text can appear on different pages. Clear the old
                # range explicitly for stores that merge fields on upsert.
                for key in ("page_idx", "page_idx_end"):
                    if key in row:
                        updates[chunk_id][key] = None
    if updates:
        # The vector store first: if it fails, the text row still says who has
        # to be replaced on the next attempt.
        for storage in (vectors, text_chunks):
            await storage.upsert(updates)
            await storage.index_done_callback()

    released = heirs if graph_shared is None else graph_shared
    if record and released:
        remaining = [chunk_id for chunk_id in listed if chunk_id not in released]
        await status.upsert(
            {
                doc_id: {
                    **record,
                    "chunks_list": remaining,
                    "chunks_count": len(remaining),
                }
            }
        )
        await status.index_done_callback()
    return set(heirs)


def peek_controls(lightrag: Any) -> DocumentControls | None:
    """The controls of ``lightrag`` if any ingestion has registered them."""
    controls = getattr(lightrag, _ATTR, None)
    return controls if isinstance(controls, DocumentControls) else None


def get_controls(lightrag: Any) -> DocumentControls:
    """The controls of ``lightrag``, creating them and the hook on first use."""
    controls = peek_controls(lightrag)
    if controls is None:
        controls = DocumentControls()
        controls.hooked = _install_extraction_hook(lightrag, controls)
        setattr(lightrag, _ATTR, controls)
    return controls


async def is_vector_only(lightrag: Any, doc_id: str | None) -> bool:
    """Apply the same live and persisted policy to text, captions and retries."""
    controls = peek_controls(lightrag)
    if not controls or not doc_id:
        return False
    if any(
        group.vector_only and not group.requested and not group.cancelled
        for group in controls.live(doc_id)
    ):
        return True
    status = getattr(lightrag, "doc_status", None)
    record = await status.get_by_id(doc_id) if status is not None else None
    return bool(record and (record.get("metadata") or {}).get(_VECTOR_ONLY))


def _keys_cancelled(controls: DocumentControls, keys: Any) -> bool:
    """Whether every ingestion carrying one of ``keys`` was cancelled.

    A document that a live ingestion still wants is not cancelled just because
    a second, resubmitted ingestion of it was.
    """
    wanted = set(_keys(*keys))
    if wanted.intersection(controls.kept):
        return True
    groups = controls.live(*wanted)
    return bool(groups) and all(g.requested for g in groups)


def is_cancelled(lightrag: Any, *keys: str | None) -> bool:
    """Whether the running ingestion was cancelled (``keys`` serve other callers)."""
    controls = peek_controls(lightrag)
    if controls is None:
        return False
    current = _current.get()
    if current is not None and current in controls.groups:
        return current.requested
    return _keys_cancelled(controls, keys)


def raise_if_cancelled(lightrag: Any, *keys: str | None) -> None:
    """Checkpoint: abort this ingestion if it was cancelled."""
    if is_cancelled(lightrag, *keys):
        raise DocumentCancelledError(CANCELLED_MESSAGE)


async def _finish_cleanup(work: asyncio.Future[T]) -> T:
    """Defer caller cancellation until cleanup finishes, even on repeated timeouts."""
    interrupted = None
    while not work.done():
        try:
            await asyncio.shield(work)
        except asyncio.CancelledError as exc:
            interrupted = exc
    result = work.result()
    if interrupted is not None:
        raise interrupted
    return result


async def _cancel_and_drain(work: asyncio.Future) -> None:
    """Cancel a stage once and retrieve its outcome before closing the ingestion."""
    work.cancel()
    await _finish_cleanup(asyncio.gather(work, return_exceptions=True))


async def cancellable(
    lightrag: Any, keys: Any, awaitable: Awaitable[T], scoped: bool = True
) -> T:
    """Await ``awaitable``, abandoning it the moment its ingestion is cancelled.

    Used around the stages that wait on an LLM, so a cancel does not have to wait
    for a call that is already in flight: the stage is cancelled and
    ``DocumentCancelledError`` is raised. Nothing else is touched, so other
    documents keep running. ``scoped=False`` looks only at ``keys`` (for code
    that serves several documents, like LightRAG's extraction hook).
    """
    controls = peek_controls(lightrag)
    if controls is None:
        return await awaitable
    keys = _keys(*keys)

    def stopped() -> bool:
        return (
            is_cancelled(lightrag, *keys) if scoped else _keys_cancelled(controls, keys)
        )

    if stopped():
        if inspect.iscoroutine(awaitable):
            awaitable.close()
        elif isinstance(awaitable, asyncio.Future):
            await _cancel_and_drain(awaitable)
        raise DocumentCancelledError(CANCELLED_MESSAGE)
    work = asyncio.ensure_future(awaitable)
    loop = asyncio.get_running_loop()
    try:
        while not work.done():
            waiter = loop.create_future()
            controls.waiters.add(waiter)
            try:
                await asyncio.wait({work, waiter}, return_when=asyncio.FIRST_COMPLETED)
            finally:
                controls.waiters.discard(waiter)
                waiter.cancel()
            if not work.done() and stopped():
                raise DocumentCancelledError(CANCELLED_MESSAGE)
    except (asyncio.CancelledError, DocumentCancelledError):
        await _cancel_and_drain(work)
        raise
    return work.result()


def cancel_ingestions(lightrag: Any, doc: str) -> bool:
    """Cancel the ingestion(s) of ``doc``; see ``RAGAnything.cancel_document``."""
    controls = peek_controls(lightrag) if lightrag is not None else None
    if controls is None:
        return False
    matches = [
        group
        for group in controls.live(
            doc, path_key(doc) if os.sep in doc or "/" in doc else None
        )
        if group.accepting_cancellation
    ]
    if not matches:
        return False
    paths = {g.path for g in matches if g.path}
    if len(paths) > 1:
        raise ValueError(
            f"{doc!r} matches ingestions of {len(paths)} different files; "
            "pass the doc_id or the full path of the one to cancel"
        )
    for group in matches:
        group.requested = True
    controls.wake()
    return True


def stop_cleanups(lightrag: Any) -> None:
    """Cancel the pending background deletions (on shutdown)."""
    controls = peek_controls(lightrag)
    for task in list(controls.cleanups if controls else ()):
        task.cancel()


def clear_cancelled(lightrag: Any, doc_id: str) -> None:
    """Forget the marker kept for a cancelled document that is being deleted."""
    controls = peek_controls(lightrag)
    if controls is not None and not controls.live(doc_id):
        controls.kept.discard(doc_id)


async def _retain_retry_links(lightrag, doc_id, previous, record):
    """LightRAG retries only the text when another document arrives."""
    if not previous or previous.get("status") not in (
        DocStatus.PENDING,
        DocStatus.PROCESSING,
        DocStatus.FAILED,
    ):
        return record
    if record.get("status") not in (
        DocStatus.PROCESSING,
        DocStatus.PROCESSED,
        DocStatus.FAILED,
    ):
        return record

    listed = record.get("chunks_list") or []
    old = previous.get("chunks_list") or []
    if not old or old == listed:
        return record
    known = set(listed)
    missing = [cid for cid in old if cid not in known]
    if not missing:
        return record
    rows = await lightrag.text_chunks.get_by_ids(missing)
    retained = []
    for cid, row in zip(missing, rows):
        if not row:
            # A persistent vector store can outlive an unflushed text row.
            # Keep its existing link only if the vector belongs to this document.
            row = await lightrag.chunks_vdb.get_by_id(cid)
        elif not (row.get("is_multimodal") or row.get("modal_entity_name")):
            continue
        if row and row.get("full_doc_id") == doc_id:
            retained.append(cid)
    if not retained:
        return record
    return {
        **record,
        "chunks_list": listed + retained,
        "chunks_count": len(listed) + len(retained),
    }


def _install_extraction_hook(lightrag: Any, controls: DocumentControls) -> bool:
    original = getattr(lightrag, "_process_extract_entities", None)
    if original is None:  # not a LightRAG this hook knows how to guard
        return False

    status = getattr(lightrag, "doc_status", None)

    if status is not None:
        upsert = status.upsert

        async def preserve_controls(data):
            # LightRAG 1.4 replaces metadata even when resetting FAILED to PENDING.
            # Write the flags with the status itself so deletion clears both.
            records = data.copy()
            restoring = _restoring_doc.get()
            for doc_id, record in data.items():
                previous = await status.get_by_id(doc_id)
                sealed = is_sealed(previous)
                if doc_id == restoring and not sealed:
                    continue
                record = await _retain_retry_links(lightrag, doc_id, previous, record)
                records[doc_id] = record
                flags = {}
                if await is_vector_only(lightrag, doc_id):
                    flags[_VECTOR_ONLY] = True
                if sealed:
                    # Nothing LightRAG writes later lifts a cancellation.
                    flags[_CANCELLED] = True
                    record = {
                        **record,
                        "status": DocStatus.FAILED,
                        "error_msg": CANCELLED_MESSAGE,
                    }
                if flags:
                    records[doc_id] = {
                        **record,
                        "metadata": {**(record.get("metadata") or {}), **flags},
                    }
            return await upsert(records)

        status.upsert = preserve_controls

    async def guarded(chunks: dict[str, Any], *args: Any, **kwargs: Any) -> list:
        selected = {}
        owners: set[str] = set()
        for chunk_id, chunk in chunks.items():
            doc_id = chunk.get("full_doc_id")
            if doc_id and doc_id not in owners and status is not None:
                if is_sealed(await status.get_by_id(doc_id)):
                    # LightRAG has just written its chunks again: take back the
                    # content and the shared chunks, and extract nothing.
                    try:
                        await seal_document(lightrag, doc_id)
                    except Exception as exc:
                        logger.warning(f"Could not drop content of {doc_id}: {exc}")
                    await release_shared_chunks(
                        lightrag,
                        doc_id,
                        [
                            key
                            for key, value in chunks.items()
                            if value.get("full_doc_id") == doc_id
                        ],
                    )
                    raise PipelineCancelledException(CANCELLED_MESSAGE)
            owners.update(_keys(doc_id))
            if doc_id and _keys_cancelled(controls, [doc_id]):
                raise PipelineCancelledException(CANCELLED_MESSAGE)
            if not await is_vector_only(lightrag, doc_id):
                selected[chunk_id] = chunk
        if not selected:
            return []
        try:
            # A cancel interrupts the extraction LLM calls instead of waiting for them.
            results = await cancellable(
                lightrag, owners, original(selected, *args, **kwargs), scoped=False
            )
        except DocumentCancelledError as exc:
            raise PipelineCancelledException(CANCELLED_MESSAGE) from exc
        return results

    lightrag._process_extract_entities = guarded
    return True


class Ingestion:
    """One ingestion (or one queue slot of a batch): its keys and how it ended.

    ``requested`` is set by ``cancel_document``. ``preexisting`` is the record of
    a document that was already there when the ingestion started; such a
    document is not the ingestion's to delete.
    """

    def __init__(
        self, owner: Any, vector_only: bool = False, queued: bool = False
    ) -> None:
        self.owner = owner
        self.vector_only = vector_only
        self.queued = queued  # a slot waiting for its turn, not running yet
        self.keys: list[str] = []
        self.path: str | None = None
        self.doc_id: str | None = None
        self.requested = False
        self.accepting_cancellation = True
        self.cancelled = self.cleaned = False
        self.preexisting: dict[str, Any] | None = None
        self.claimed = False  # ``preexisting`` is known
        self.delivered_elsewhere = False  # another submission succeeded
        self._registered = False
        self._token = None

    def add(self, key: str | None) -> None:
        """Register ``key`` (a doc id or file reference) once."""
        lightrag = getattr(self.owner, "lightrag", None)
        if not key or key in self.keys or lightrag is None:
            return
        controls = get_controls(lightrag)
        if self.vector_only and not controls.hooked:
            raise RuntimeError(
                "extract_knowledge_graph=False needs LightRAG's "
                "_process_extract_entities, which this LightRAG does not have; "
                "the document would silently get a knowledge graph."
            )
        if not self._registered:
            self._registered = True
            controls.groups.append(self)
            if not self.queued:
                self._token = _current.set(self)
        self.keys.append(key)

    def add_path(self, file_path: str | os.PathLike | None) -> None:
        """Register the file itself, which tells same-named files apart."""
        key = path_key(file_path)
        if not key or self.path:
            return
        self.path = key
        self.add(key)
        controls = peek_controls(getattr(self.owner, "lightrag", None))
        if (
            controls is not None
            and not self.queued
            and any(g.queued and g.requested and g.path == key for g in controls.groups)
        ):
            self.requested = True  # cancelled while it waited for its turn

    async def claim(self, doc_id: str | None) -> None:
        """Note what ``doc_id`` already holds, before this ingestion writes to it.

        Call it once the id is known and before the first write. A document that
        is already there is not this ingestion's to delete; the debris of an
        earlier cancelled run is removed first, so this run starts clean.
        """
        if not doc_id or doc_id == self.doc_id:
            return
        self.doc_id = doc_id
        record = await self.owner.lightrag.doc_status.get_by_id(doc_id)
        if (
            record
            and record.get("status") == DocStatus.FAILED
            and record.get("error_msg") == CANCELLED_MESSAGE
        ):
            await self.owner._settle_cancelled_document(doc_id, self.keys)
            record = None
        controls = peek_controls(self.owner.lightrag)
        writing = [
            g
            for g in (controls.live(doc_id) if controls else [])
            if g is not self and g.claimed and g.accepting_cancellation
        ]
        if writing and not any(g.delivered_elsewhere for g in writing):
            # The record may be theirs, half written: it was there before only
            # if it was there before them.
            self.preexisting = writing[0].preexisting
        elif record:
            snapshot = dict(record)
            if isinstance(snapshot.get("metadata"), dict):
                snapshot["metadata"] = dict(snapshot["metadata"])
            self.preexisting = snapshot
        self.claimed = True

    async def failed(
        self,
        exc: Exception | asyncio.CancelledError,
        doc_id: str | None,
        file_name: str,
    ) -> Exception:
        """Record a failed ingestion; a cancelled one is also cleaned up.

        Returns ``exc``, or a ``DocumentCancelledError`` if the document was
        cancelled (whatever error the cancel surfaced as).
        """
        if isinstance(exc, asyncio.CancelledError):
            # A caller timeout alone cannot authorize deletion. Before claim()
            # completes we also cannot tell whether the document predated us.
            if not self.requested or not self.claimed:
                raise exc
        elif not self.requested and not isinstance(exc, DocumentCancelledError):
            return await self._record_failure(exc, doc_id, file_name)

        error = (
            exc
            if isinstance(exc, DocumentCancelledError)
            else DocumentCancelledError(CANCELLED_MESSAGE)
        )
        await _finish_cleanup(
            asyncio.create_task(self._record_failure(error, doc_id, file_name))
        )
        if isinstance(exc, asyncio.CancelledError):
            raise exc
        return error

    async def _record_failure(
        self, error: Exception, doc_id: str | None, file_name: str
    ) -> Exception:
        owner = self.owner
        cancelled = isinstance(error, DocumentCancelledError)
        self.cancelled = cancelled
        self.doc_id = doc_id or self.doc_id
        if await self.wanted_elsewhere():
            # Fail the caller without invalidating a peer's work. If all
            # submissions fail, the last one still records the failure.
            self.cleaned = True
            return error
        if cancelled and self.preexisting is not None:
            # There before this ingestion started: leave its data as found.
            status = self.preexisting.get("status")
            # A pending or processing record may be another run's work in
            # progress (a direct LightRAG insert): leave it to that run.
            if status not in (DocStatus.PENDING, DocStatus.PROCESSING):
                await self._restore_record(doc_id)
            if status == DocStatus.FAILED:
                # LightRAG would retry it on its own: keep it cancelled.
                try:
                    await seal_document(owner.lightrag, doc_id)
                    await release_shared_chunks(owner.lightrag, doc_id)
                except Exception as exc:
                    owner.logger.warning(f"Could not seal cancelled {doc_id}: {exc}")
            self.cleaned = True
            return error
        if doc_id is not None:
            try:
                await owner._upsert_doc_status(
                    doc_id, file_name, status=DocStatus.FAILED, error_msg=str(error)
                )
            except Exception as status_exc:
                owner.logger.warning(
                    f"Failed to persist failed state for {doc_id}: {status_exc}"
                )
        if cancelled:
            self.cleaned = await owner._discard_cancelled_document(doc_id)
        return error

    async def wanted_elsewhere(self) -> bool:
        """Whether a peer owns the document's current status."""
        if not self.doc_id:
            return False
        controls = peek_controls(getattr(self.owner, "lightrag", None))
        if controls and any(
            g is not self
            and g.doc_id == self.doc_id
            and not g.requested
            and not g.queued
            for g in controls.groups
        ):
            return True
        # A delayed parser can start a forced reprocess *after* the peer
        # committed. That new HANDLING record still needs its own failure.
        return self.delivered_elsewhere and (
            self.cancelled or await self.owner.is_document_fully_processed(self.doc_id)
        )

    async def _restore_record(self, doc_id: str | None) -> None:
        """Put back the status record this ingestion may have touched."""
        controls = peek_controls(self.owner.lightrag)
        if not doc_id or self.preexisting is None or controls is None:
            return
        if any(g is not self for g in controls.live(doc_id)):
            return  # another ingestion is working on it; the record is theirs
        try:
            status = self.owner.lightrag.doc_status
            if await status.get_by_id(doc_id) != self.preexisting:
                token = _restoring_doc.set(doc_id)
                try:
                    await status.upsert({doc_id: self.preexisting})
                finally:
                    _restoring_doc.reset(token)
                await status.index_done_callback()
        except Exception as exc:
            self.owner.logger.warning(
                f"Could not restore the record of {doc_id} after a cancel: {exc}"
            )

    def close(self) -> None:
        """Release this ingestion; keep the marker of an undeleted cancelled document."""
        controls = peek_controls(getattr(self.owner, "lightrag", None))
        if controls is not None:
            if self in controls.groups:
                controls.groups.remove(self)
            if self.cancelled and not self.cleaned and self.doc_id:
                controls.kept.add(self.doc_id)
        if self._token is not None:
            try:
                _current.reset(self._token)
            except ValueError:  # closed from another context
                pass
            self._token = None

    def delivered(self) -> None:
        """Protect the committed document after this ingestion leaves the group."""
        controls = peek_controls(getattr(self.owner, "lightrag", None))
        if controls is not None and self.doc_id:
            for other in controls.groups:
                if other is not self and other.doc_id == self.doc_id:
                    other.delivered_elsewhere = True


class DocumentControlMixin:
    """Public per-document controls of :class:`~raganything.RAGAnything`."""

    def cancel_document(self, doc: str) -> bool:
        """Cancel queued or running ingestion of one document, and only that one.

        Args:
            doc: The ``doc_id``, the full path of the file, or the file reference
                (the name the document was submitted with). Prefer the
                ``doc_id`` or the full path. If a name is shared by ingestions
                of different files (the same basename in different folders),
                nothing is cancelled and ``ValueError`` asks for the full path
                or the ``doc_id``; submitting the same file twice is one file.

        Returns:
            ``True`` if an ingestion of ``doc`` was running or queued and has
            been asked to stop. The stages that wait on an LLM (entity
            extraction, multimodal captions and extraction) and the parser
            return at once and their results are discarded; the other stages
            stop at their next checkpoint. Two things cannot be aborted from
            outside and finish on their own, with their output discarded: the
            parser thread, and a request that LightRAG's LLM workers already
            sent for entity extraction (bounded by LightRAG's LLM timeout).
            Captioning requests are cancelled outright. ``False`` if nothing
            for ``doc`` is active.

        The ingestion raises :class:`DocumentCancelledError`. Its document is
        marked failed with ``"Cancelled by user"`` and the data it had already
        written is removed (``adelete_by_doc_id``). A document that was already
        indexed before the cancelled ingestion started (a resubmission) is left
        as it was. If LightRAG cannot delete right now because its pipeline is
        busy, the failed record stays until it can; submitting the document
        again first waits for that deletion. Before a file is parsed only its
        file reference and path are known, unless ``doc_id`` was passed in.
        """
        return cancel_ingestions(getattr(self, "lightrag", None), doc)

    def _ingestion(
        self, vector_only: bool = False, queued: bool = False
    ) -> "Ingestion":
        """Track one ingestion's registrations and its cancellation outcome."""
        return Ingestion(self, vector_only, queued)

    @asynccontextmanager
    async def _document_scope(
        self,
        doc_id: str,
        file_name: str,
        vector_only: bool = False,
        file_path: str | None = None,
        on_error: Callable[[BaseException], None] | None = None,
    ) -> AsyncIterator[None]:
        """Register one ingestion; turn a cancellation into a clean abort."""
        ingestion = self._ingestion(vector_only)
        try:
            ingestion.add(file_name)
            ingestion.add_path(file_path or file_name)
            ingestion.add(doc_id)
            await ingestion.claim(doc_id)  # before the first checkpoint can abort
            self._raise_if_cancelled(doc_id, file_name)
            yield
        except (Exception, asyncio.CancelledError) as exc:
            error = await ingestion.failed(exc, doc_id, file_name)
            if on_error is not None:
                on_error(error)
            if error is exc:
                raise
            raise error from exc
        finally:
            ingestion.close()

    def _cancellable(self, keys: Any, awaitable: Awaitable[T]) -> Awaitable[T]:
        """``awaitable``, abandoned as soon as the running ingestion is cancelled."""
        return cancellable(getattr(self, "lightrag", None), keys, awaitable)

    def _raise_if_cancelled(self, *keys: str | None) -> None:
        raise_if_cancelled(getattr(self, "lightrag", None), *keys)

    def _current_ingestion(self, doc_id: str) -> Ingestion | None:
        ingestion = _current.get()
        if (
            ingestion is not None
            and ingestion.owner is self
            and ingestion.doc_id == doc_id
        ):
            return ingestion
        return None

    async def _commit_document(self, doc_id: str) -> None:
        """Reject cancellation before writing, but notify peers only after success."""
        ingestion = self._current_ingestion(doc_id)
        if ingestion is not None:
            ingestion.accepting_cancellation = False
        await self._mark_multimodal_processing_complete(doc_id)
        if ingestion is not None:
            ingestion.delivered()

    async def _settle_cancelled_document(
        self, doc_id: str, keys: Any, delays: tuple[float, ...] = (0.5, 1, 2, 4) * 60
    ) -> None:
        """Delete the leftover of an earlier cancelled run before ingesting ``doc_id`` again.

        LightRAG refuses deletions while its pipeline is busy; wait for it (a
        cancel of this ingestion ends the wait).
        """
        if await release_shared_chunks(self.lightrag, doc_id) is None:
            raise RuntimeError(
                f"The cancelled earlier run of {doc_id} may share chunks with another "
                "document; delete it explicitly after resolving ownership"
            )
        for delay in (0, *delays):
            if delay:
                await self._cancellable(keys, asyncio.sleep(delay))
            result = await self.adelete_by_doc_id(doc_id)
            if result.get("status") in {"success", "not_found"}:
                controls = peek_controls(self.lightrag)
                if controls is not None:
                    controls.kept.discard(doc_id)
                return
            if (result.get("lightrag_result") or {}).get("status") != "not_allowed":
                break
        raise RuntimeError(
            f"The cancelled earlier run of {doc_id} could not be removed: "
            f"{result.get('message')}"
        )

    async def _discard_cancelled_document(self, doc_id: str | None) -> bool:
        """Remove what a cancelled ingestion wrote; ``True`` if nothing is left.

        LightRAG refuses deletions while its pipeline is busy with other
        documents, and a document that shares chunks is kept for explicit
        cleanup. Either way it stays failed ("Cancelled by user") and is sealed
        against LightRAG's automatic retries.
        """
        if not doc_id:
            return True
        try:
            await seal_document(self.lightrag, doc_id)
        except Exception as exc:
            self.logger.warning(
                f"Could not protect cancelled document {doc_id} from retries: {exc}"
            )
        shared = await release_shared_chunks(self.lightrag, doc_id)
        if shared is None or shared:
            self.logger.warning(
                f"Cancelled document {doc_id} shares chunks with another document; "
                "it was kept as failed for explicit cleanup"
            )
            return False
        try:
            result = await self.adelete_by_doc_id(doc_id)
        except Exception as exc:
            self.logger.warning(
                f"Could not clean up cancelled document {doc_id}: {exc}"
            )
            return False
        if result.get("status") in {"success", "not_found"}:
            return True
        lightrag_status = (result.get("lightrag_result") or {}).get("status")
        if lightrag_status == "not_allowed":
            # LightRAG is busy with other documents: delete once it is idle.
            self._schedule_cleanup(doc_id)
        else:
            self.logger.warning(
                f"Cancelled document {doc_id} was kept as failed: "
                f"{result.get('message')}"
            )
        return False

    def _schedule_cleanup(self, doc_id: str) -> None:
        controls = get_controls(self.lightrag)
        task = asyncio.ensure_future(self._retry_discard(doc_id))
        controls.cleanups.add(task)
        task.add_done_callback(controls.cleanups.discard)
        self.logger.info(
            f"LightRAG is busy; cancelled document {doc_id} will be deleted "
            "when it is idle"
        )

    async def _retry_discard(
        self, doc_id: str, delays: tuple[float, ...] = (1, 2, 4, 8, 15) * 40
    ) -> None:
        """Delete a cancelled document once LightRAG accepts the deletion."""
        controls = peek_controls(self.lightrag)
        for delay in delays:
            await asyncio.sleep(delay)
            record = await self.lightrag.doc_status.get_by_id(doc_id)
            # Stop if it was deleted, or resubmitted and no longer the cancelled run.
            if (
                controls is None
                or controls.live(doc_id)
                or not record
                or record.get("error_msg") != CANCELLED_MESSAGE
            ):
                return
            if await release_shared_chunks(self.lightrag, doc_id) is None:
                break
            result = await self.adelete_by_doc_id(doc_id)
            if result.get("status") in {"success", "not_found"}:
                return
            if (result.get("lightrag_result") or {}).get("status") != "not_allowed":
                break
        self.logger.warning(f"Cancelled document {doc_id} could not be deleted")
