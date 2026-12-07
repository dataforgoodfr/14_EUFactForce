import csv
import logging
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from eu_fact_force.ingestion.intake import ejph
from eu_fact_force.ingestion.services import DuplicateDOIError, IngestionInProgressError, ingest_by_doi

logger = logging.getLogger(__name__)

EJPH_SEED = Path(__file__).resolve().parents[4] / "data/seed/ejph.csv"


def _parse_csv_rows(rows: list[dict], stderr_write) -> tuple[list[tuple[str, str | None]], int]:
    """Validate and deduplicate CSV rows. Skips rows with missing or duplicate DOIs (within the CSV only — DB-level duplicates are caught later by ingest_by_doi)."""
    seen_dois: set[str] = set()
    to_ingest: list[tuple[str, str | None]] = []
    skipped_no_doi = 0

    for i, row in enumerate(rows, start=2):
        doi = (row.get("doi") or "").strip()
        if not doi:
            stderr_write(f"Row {i}: missing doi — skipped")
            skipped_no_doi += 1
            continue
        if doi in seen_dois:
            stderr_write(f"Row {i}: duplicate doi '{doi}' in CSV — skipped")
            continue
        seen_dois.add(doi)
        pdf_url = (row.get("pdf_url") or "").strip() or None
        to_ingest.append((doi, pdf_url))

    return to_ingest, skipped_no_doi


class Command(BaseCommand):
    help = "Seed the database with the fixed EJPH article list, or from a CSV of DOIs."

    def add_arguments(self, parser):
        parser.add_argument("--csv", help="Load this CSV of DOIs instead of the EJPH seed list.")
        parser.add_argument("--limit", type=int, metavar="N", help="Load only the first N rows.")
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Print what would be ingested without writing to the database.",
        )

    def handle(self, *args, **options):
        limit = options["limit"]
        if limit is not None and limit < 1:
            raise CommandError("--limit must be at least 1.")
        if options["csv"]:
            self._handle_csv(options["csv"], options["dry_run"], limit)
        else:
            self._seed_ejph(options["dry_run"], limit)

    def _seed_ejph(self, dry_run: bool, limit: int | None) -> None:
        with open(EJPH_SEED, newline="", encoding="utf-8") as fh:
            rows = list(csv.DictReader(fh))[:limit]
        if dry_run:
            self.stdout.write(f"Dry run — the first {len(rows)} article(s) of {EJPH_SEED.name} would be loaded.")
            return
        report = ejph.load_listed_dois(rows)
        if report.source_unavailable:
            self.stderr.write("A source was unreachable. Run the command again to load the rest.")
        self.stdout.write(
            self.style.SUCCESS(
                f"Done. full_text={report.full_text} metadata_only={report.metadata_only} "
                f"waiting={report.waiting} failed={report.failed} in_progress={report.in_progress}"
            )
        )

    def _handle_csv(self, csv_path: str, dry_run: bool, limit: int | None) -> None:
        try:
            with open(csv_path, newline="", encoding="utf-8") as fh:
                reader = csv.DictReader(fh)
                if "doi" not in (reader.fieldnames or []):
                    raise CommandError(f"CSV must have a 'doi' column, got: {reader.fieldnames}")
                rows = list(reader)[:limit]
        except FileNotFoundError:
            raise CommandError(f"File not found: {csv_path}")

        to_ingest, skipped_no_doi = _parse_csv_rows(rows, self.stderr.write)

        if dry_run:
            self.stdout.write(f"Dry run — {len(to_ingest)} DOI(s) would be ingested:")
            for doi, pdf_url in to_ingest:
                suffix = f"  (pdf_url={pdf_url})" if pdf_url else ""
                self.stdout.write(f"  {doi}{suffix}")
            if skipped_no_doi:
                self.stdout.write(f"  ({skipped_no_doi} row(s) skipped: missing doi)")
            return

        self._run_ingestion(to_ingest, skipped_no_doi)

    def _run_ingestion(self, to_ingest: list, skipped_no_doi: int) -> None:
        ingested = 0
        duplicates = 0
        in_progress = 0
        errors = 0

        for doi, pdf_url in to_ingest:
            try:
                ingest_by_doi(doi, pdf_url=pdf_url)
                ingested += 1
                self.stdout.write(f"Ingested: {doi}")
            except DuplicateDOIError:
                duplicates += 1
                self.stderr.write(f"Duplicate (already in DB): {doi}")
            except IngestionInProgressError:
                in_progress += 1
                self.stderr.write(f"In progress (another process is ingesting it): {doi}")
            except Exception as exc:
                errors += 1
                self.stderr.write(f"Error ingesting '{doi}': {exc}")
                logger.exception("Ingestion failed for DOI %s", doi)

        self.stdout.write(
            self.style.SUCCESS(
                f"Done. ingested={ingested} duplicates={duplicates} in_progress={in_progress} errors={errors} skipped_no_doi={skipped_no_doi}"
            )
        )
