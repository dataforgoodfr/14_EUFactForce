"""Automatic intake of open-access EJPH research articles (backfill, sync, status).

Each invocation does a bounded amount of work and exits, so a scheduler can run it
repeatedly; progress is kept in the database and a stopped run resumes where it stopped.
"""

from django.core.management.base import BaseCommand, CommandError

from eu_fact_force.ingestion.intake import ejph


class Command(BaseCommand):
    help = "Ingest open-access EJPH research articles: --backfill (year by year), --sync (new articles) or --status."

    def add_arguments(self, parser):
        mode = parser.add_mutually_exclusive_group(required=True)
        mode.add_argument("--backfill", action="store_true", help="Work through the publication years, newest first.")
        mode.add_argument("--sync", action="store_true", help="Ingest articles published since the last sync.")
        mode.add_argument("--status", action="store_true", help="Show progress and outcome counts.")
        parser.add_argument("--max-articles", type=int, help="Stop after this many articles.")
        parser.add_argument("--max-minutes", type=float, help="Stop starting new articles after this long.")
        parser.add_argument("--year", type=int, help="With --backfill, process only this year, even if complete.")
        parser.add_argument(
            "--since-year",
            type=int,
            default=ejph.BACKFILL_FLOOR_YEAR,
            help="With --backfill, the oldest year to reach.",
        )

    def handle(self, *args, **options):
        if options["status"]:
            self._print_status()
            return
        if options["year"] and not options["backfill"]:
            raise CommandError("--year only applies to --backfill.")

        minutes = options["max_minutes"]
        budget = ejph.Budget(
            max_articles=options["max_articles"],
            max_seconds=minutes * 60 if minutes else None,
        )
        if options["backfill"]:
            report = ejph.backfill(budget, floor_year=options["since_year"], year=options["year"])
        else:
            report = ejph.sync(budget)
        self._print_report(report)

    def _print_report(self, report) -> None:
        if report.source_unavailable:
            self.stderr.write(
                "A source was unreachable. The affected articles stay waiting; the next pass retries them."
            )
        if report.stopped_by_budget:
            self.stdout.write("Stopped by the budget; the next run resumes where this one stopped.")
        self.stdout.write(
            self.style.SUCCESS(
                f"Done. full_text={report.full_text} metadata_only={report.metadata_only} "
                f"waiting={report.waiting} failed={report.failed} in_progress={report.in_progress}"
            )
        )

    def _print_status(self) -> None:
        summary = ejph.status_summary()
        self.stdout.write("Year  Complete  Listed  Full text  Metadata only  Waiting  Failed")
        for row in summary["years"]:
            year = row["year"] or "?"
            self.stdout.write(
                f"{year:<5} {'yes' if row['complete'] else 'no':<9} {row['listed']:<7} "
                f"{row['full_text']:<10} {row['metadata_only']:<14} {row['waiting']:<8} {row['failed']}"
            )
        totals = summary["totals"]
        self.stdout.write(
            f"Total: full_text={totals['full_text']} metadata_only={totals['metadata_only']} "
            f"waiting={totals['waiting']} failed={totals['failed']} running={totals['running']}"
        )
        milestone = summary["milestone"]
        self.stdout.write(f"Milestone: {milestone['full_text']}/{milestone['target']} EJPH articles with full text")
        last_sync = summary["last_sync"]
        self.stdout.write(f"Last sync: {last_sync:%Y-%m-%d %H:%M} UTC" if last_sync else "Last sync: never")
