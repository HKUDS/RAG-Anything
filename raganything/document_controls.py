"""Per-document ingestion controls: optional graph extraction.

LightRAG 1.4.x has a single pipeline per workspace, and knowledge-graph
extraction cannot be turned off for a single document. The control is therefore
implemented here, keyed by document, on top of the one hook all of LightRAG's
text ingestion goes through: ``LightRAG._process_extract_entities``.

A *vector-only* document has its chunks embedded and stored as usual, but its
chunks are filtered out before entity/relation extraction, so nothing is
written to the graph for it.

Live registrations belong to the LightRAG instance, so every ``RAGAnything`` object that
shares it (and every concurrent ingestion) sees the same controls. The opt-out
also lives in document status metadata until LightRAG deletes the record.
"""

from __future__ import annotations

from typing import Any


_VECTOR_ONLY = "raganything_vector_only"
_ATTR = "_raganything_document_controls"


class DocumentControls:
    """The ingestions of one LightRAG instance that are in progress."""

    def __init__(self) -> None:
        self.groups: list[Ingestion] = []
        self.hooked = False

    def live(self, *keys: str | None) -> list["Ingestion"]:
        """The ingestions that carry one of ``keys``."""
        wanted = {key for key in keys if key}
        return [g for g in self.groups if wanted.intersection(g.keys)]


def peek_controls(lightrag: Any) -> DocumentControls | None:
    """The controls of ``lightrag`` if any ingestion has registered them."""
    controls = getattr(lightrag, _ATTR, None)
    return controls if isinstance(controls, DocumentControls) else None


def get_controls(lightrag: Any) -> DocumentControls:
    """The controls of ``lightrag``, creating them and the hook on first use."""
    controls = peek_controls(lightrag)
    if controls is None:
        controls = DocumentControls()
        controls.hooked = _install_extraction_hook(lightrag)
        setattr(lightrag, _ATTR, controls)
    return controls


async def is_vector_only(lightrag: Any, doc_id: str | None) -> bool:
    """Apply the same live and persisted policy to text, captions and retries."""
    controls = peek_controls(lightrag)
    if not controls or not doc_id:
        return False
    if any(group.vector_only for group in controls.live(doc_id)):
        return True
    status = getattr(lightrag, "doc_status", None)
    record = await status.get_by_id(doc_id) if status is not None else None
    return bool(record and (record.get("metadata") or {}).get(_VECTOR_ONLY))


def _install_extraction_hook(lightrag: Any) -> bool:
    original = getattr(lightrag, "_process_extract_entities", None)
    if original is None:  # not a LightRAG this hook knows how to guard
        return False

    status = getattr(lightrag, "doc_status", None)

    if status is not None:
        upsert = status.upsert

        async def preserve_opt_out(data):
            # LightRAG 1.4 replaces metadata even when resetting FAILED to PENDING.
            # Write the flag with the status itself so deletion clears both.
            records = data.copy()
            for doc_id, record in data.items():
                if await is_vector_only(lightrag, doc_id):
                    records[doc_id] = {
                        **record,
                        "metadata": {
                            **(record.get("metadata") or {}),
                            _VECTOR_ONLY: True,
                        },
                    }
            return await upsert(records)

        status.upsert = preserve_opt_out

    async def guarded(chunks: dict[str, Any], *args: Any, **kwargs: Any) -> list:
        doc_ids = {chunk.get("full_doc_id") for chunk in chunks.values()}
        excluded = {
            doc_id
            for doc_id in doc_ids
            if doc_id and await is_vector_only(lightrag, doc_id)
        }
        selected = {
            chunk_id: chunk
            for chunk_id, chunk in chunks.items()
            if chunk.get("full_doc_id") not in excluded
        }
        if not selected:
            return []
        return await original(selected, *args, **kwargs)

    lightrag._process_extract_entities = guarded
    return True


class Ingestion:
    """One ingestion and the keys (doc ids) it is registered under."""

    def __init__(self, owner: Any, vector_only: bool = False) -> None:
        self.owner = owner
        self.vector_only = vector_only
        self.keys: list[str] = []
        self._registered = False

    def add(self, key: str | None) -> None:
        """Register ``key`` (a doc id) once."""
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
        self.keys.append(key)

    def close(self) -> None:
        """Release only the live registrations for this ingestion."""
        controls = peek_controls(getattr(self.owner, "lightrag", None))
        if controls is not None and self in controls.groups:
            controls.groups.remove(self)


class DocumentControlMixin:
    """Per-document controls of :class:`~raganything.RAGAnything`."""

    def _ingestion(self, vector_only: bool = False) -> "Ingestion":
        """Track one ingestion's registrations."""
        return Ingestion(self, vector_only)
