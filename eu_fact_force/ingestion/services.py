"""
Ingestion pipeline services.
"""

import hashlib
import logging
import os
from pathlib import Path

import requests
from django.db import transaction

from eu_fact_force.ingestion.data_collection.collector import fetch_all
from eu_fact_force.ingestion.data_collection.parsers import PARSERS
from eu_fact_force.ingestion.data_collection.parsers.base import doi_to_id
from eu_fact_force.ingestion.embedding import add_embeddings
from eu_fact_force.ingestion.intake.errors import SourceUnavailableError
from eu_fact_force.ingestion.locks import IngestionInProgressError, doi_lock  # noqa: F401  (re-exported for callers)
from eu_fact_force.ingestion.models import (
    Author,
    Document,
    DocumentChunk,
    IngestionRun,
    ParsedArtifact,
    SourceFile,
)
from eu_fact_force.ingestion.parsing import parse_source_file
from eu_fact_force.ingestion.pdf_utils import (
    extract_doi_from_pdf,
    extract_text_by_blocks,
)

PIPELINE_VERSION = "0.1.0"


class DuplicateDOIError(Exception):
    pass


class NoDOIFoundError(Exception):
    pass


def hash_doi(doi: str) -> str:
    return hashlib.sha256(doi.encode()).hexdigest()


def ingest_by_doi(doi: str, pdf_url: str | None = None) -> IngestionRun:
    """
    Ingest a document by DOI. Fetches metadata and attempts to download the PDF.
    Falls back to metadata-only if no PDF can be retrieved.

    Raises DuplicateDOIError if the DOI was already ingested (its latest run succeeded).
    Raises IngestionInProgressError if another process is working on it right now.
    A DOI whose latest run failed, is waiting, or was abandoned is retried.
    """
    with doi_lock(doi):
        document, run = _begin_attempt(doi, IngestionRun.InputType.DOI, doi)
        try:
            pdf_path = _download_pdf(doi, pdf_url)
            return _run_pipeline(doi, pdf_path, document, run)
        except Exception as exc:
            _record_failure(run, exc)
            raise


def ingest_by_pdf(pdf_path: Path) -> IngestionRun:
    """
    Ingest a document from a local PDF file. Extracts the DOI from the PDF text,
    then fetches metadata and stores/parses the file directly without downloading.

    Raises NoDOIFoundError if no DOI can be extracted from the PDF.
    Raises DuplicateDOIError if the extracted DOI was already ingested, and
    IngestionInProgressError if another process is working on it right now.
    """
    doi = extract_doi_from_pdf(extract_text_by_blocks(pdf_path.read_bytes()))
    if doi is None:
        raise NoDOIFoundError(f"Could not extract a DOI from '{pdf_path.name}'.")

    with doi_lock(doi):
        document, run = _begin_attempt(doi, IngestionRun.InputType.PDF_UPLOAD, str(pdf_path))
        try:
            return _run_pipeline(doi, pdf_path, document, run)
        except Exception as exc:
            _record_failure(run, exc)
            raise


def _begin_attempt(doi: str, input_type: str, input_identifier: str) -> tuple[Document, IngestionRun]:
    """Create or reuse the Document for this DOI and start a new run on it.

    "Already ingested" means the latest run succeeded. A document with no run history
    predates run tracking and is also left alone. A failed, waiting or abandoned
    attempt is retried on the same Document, since the DOI is unique.
    The caller must hold the DOI lock, so a run still marked running is abandoned.
    """
    with transaction.atomic():
        document = Document.objects.filter(doi__iexact=doi).first()
        if document is None:
            document = Document.objects.create(doi=doi, title="")
        else:
            latest = document.ingestion_runs.order_by("-created_at", "-id").first()
            if latest is None or latest.status == IngestionRun.Status.SUCCESS:
                raise DuplicateDOIError(f"DOI '{doi}' is already ingested.")
            if latest.status == IngestionRun.Status.RUNNING:
                _mark_abandoned(latest)
            _reset_document(document)
        run = IngestionRun.start(
            document=document,
            input_type=input_type,
            input_identifier=input_identifier,
            pipeline_version=PIPELINE_VERSION,
        )
    return document, run


def _mark_abandoned(run: IngestionRun) -> None:
    run.status = IngestionRun.Status.FAILED
    run.error_stage = run.stage
    run.error_message = "Abandoned: the process working on this run stopped before it finished."
    run.save(update_fields=["status", "error_stage", "error_message"])


def _reset_document(document: Document) -> None:
    """Remove what a failed attempt left behind; older runs stay as history."""
    DocumentChunk.objects.filter(document=document).delete()
    ParsedArtifact.objects.filter(document=document).delete()
    document.authors.clear()
    old_source_file = document.source_file
    document.source_file = None
    document.text_source = ""
    document.license = ""
    document.save(update_fields=["source_file", "text_source", "license"])
    if old_source_file is not None:
        old_source_file.delete()


def _run_pipeline(
    doi: str, pdf_path: Path | None, document: Document, run: IngestionRun
) -> IngestionRun:
    metadata = _acquire_metadata(doi, document, run)

    if pdf_path is None:
        run.status = IngestionRun.Status.SUCCESS
        run.success_kind = IngestionRun.SuccessKind.METADATA_ONLY
        run.stage = IngestionRun.Stage.DONE
        run.save(update_fields=["status", "success_kind", "stage"])
        return run

    source_file = _store_source_file(doi, pdf_path, document, run)
    parse_result = _parse_artifact(document, source_file, metadata, run)
    _chunk_and_embed(document, parse_result["chunks"], run)

    run.status = IngestionRun.Status.SUCCESS
    run.success_kind = IngestionRun.SuccessKind.FULL
    run.stage = IngestionRun.Stage.DONE
    run.save(update_fields=["status", "success_kind", "stage"])
    return run


def _record_failure(run: IngestionRun, exc: Exception) -> None:
    unreachable = isinstance(exc, SourceUnavailableError)
    run.status = IngestionRun.Status.WAITING if unreachable else IngestionRun.Status.FAILED
    run.error_stage = run.stage
    run.error_message = str(exc)
    run.save(update_fields=["status", "error_stage", "error_message"])


def _acquire_metadata(doi: str, document: Document, run: IngestionRun) -> dict:
    metadata = fetch_all(doi)
    keywords = metadata.get("keywords", [])
    document.title = metadata.get("title") or ""
    document.keywords = keywords if isinstance(keywords, list) else []
    document.save(update_fields=["title", "keywords"])
    document.authors.set(Author.from_list(metadata.get("authors", [])))
    run.raw_provider_payload = metadata
    run.save(update_fields=["raw_provider_payload"])
    return metadata


def _store_source_file(
    doi: str, pdf_path: Path, document: Document, run: IngestionRun
) -> SourceFile:
    run.stage = IngestionRun.Stage.STORE
    run.save(update_fields=["stage"])

    source_file = SourceFile.create_from_file(file_path=pdf_path, doi=doi)
    document.source_file = source_file
    document.save(update_fields=["source_file"])
    run.source_file = source_file
    run.save(update_fields=["source_file"])
    return source_file


def _parse_artifact(
    document: Document, source_file: SourceFile, metadata: dict, run: IngestionRun
) -> dict:
    run.stage = IngestionRun.Stage.PARSE
    run.save(update_fields=["stage"])

    parse_result = parse_source_file(source_file)
    ParsedArtifact.objects.create(
        document=document,
        docling_output=parse_result["docling_output"],
        postprocessed_text=parse_result["postprocessed_text"],
        metadata_extracted=metadata,
        parser_config=parse_result["parser_config"],
    )
    return parse_result


def _chunk_and_embed(document: Document, chunks: list[str], run: IngestionRun) -> None:
    run.stage = IngestionRun.Stage.CHUNK
    run.save(update_fields=["stage"])

    chunk_objs = [
        DocumentChunk(document=document, content=chunk, order=order)
        for order, chunk in enumerate(chunks, start=1)
    ]
    DocumentChunk.objects.bulk_create(chunk_objs)
    chunk_objs = list(DocumentChunk.objects.filter(document=document).order_by("order"))
    add_embeddings(chunk_objs)


def _download_pdf_from_url(pdf_url: str, output_path: Path) -> bool:
    """
    Try to download a PDF from a direct URL using browser-like headers. Returns True on success.
    """
    try:
        response = requests.get(pdf_url, timeout=30)
        response.raise_for_status()
        if response.content.startswith(b"%PDF"):
            with open(output_path, "wb") as fh:
                fh.write(response.content)
            return True
        logging.warning(
            "Content at %s is not a valid PDF (possibly a paywall page).", pdf_url
        )
    except Exception as exc:
        logging.warning("Failed to download PDF from %s: %s", pdf_url, exc)
    return False


def _download_pdf(doi: str, pdf_url: str | None) -> Path | None:
    """Download PDF from a direct URL or by trying each parser. Returns local path or None."""
    pdf_dir = Path(__file__).parents[2] / "data" / "data_collection" / "pdf"
    os.makedirs(pdf_dir, exist_ok=True)
    output_path = pdf_dir / f"{doi_to_id(doi)}.pdf"

    if pdf_url and _download_pdf_from_url(pdf_url, output_path):
        return output_path

    for parser in PARSERS:
        try:
            if parser.download_pdf(doi, pdf_dir):
                return output_path
        except Exception as exc:
            logging.warning("%s PDF error: %s", parser.__class__.__name__, exc)
    return None
