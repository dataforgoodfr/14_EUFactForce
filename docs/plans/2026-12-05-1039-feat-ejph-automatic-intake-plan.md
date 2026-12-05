---
title: Automatic EJPH Intake - Plan
type: feat
date: 2026-12-05
topic: ejph-automatic-intake
artifact_contract: ce-unified-plan/v1
product_contract_source: ce-brainstorm
execution: code
---

# Automatic EJPH Intake - Plan

## Goal Capsule

- **Objective:** The EU Fact Force database fills itself with the open-access research articles of the European Journal of Public Health (EJPH), searchable by their full text, and stays current without anyone running a seed by hand.
- **Means:** Scheduled management commands list EJPH works from OpenAlex and fetch structured full text from NCBI's PubMed Central service (KTD2, KTD3).
- **Product authority:** The user's decisions in the invoking conversation (annotated `session-settled:` below) and the verified facts under Dependencies / Assumptions. The surrounding areas listed under How This Work Fits Together are not active scope.
- **Execution profile:** `execution: code`; `ce-work` implements the units in dependency order; `lfg` ships the result as a pull request.
- **Open blockers:** None for planning. Outside the build, EUPHA or Data For Good still has to confirm the licence terms for storing and showing the text (see Dependencies / Assumptions); R14 keeps that reversible.

---

## Product Contract

### Summary

Every open-access EJPH research article is ingested automatically, with no relevance filter and no sign-off. The intake starts from the most recent articles and backfills year by year as processing capacity allows, and a weekly sync picks up new articles. The first milestone is 100 EJPH articles with full text in the database. Source outages and failed attempts never leave an article stuck: the next pass retries it.

### Problem Frame

The database holds 23 hand-picked vaccines-autism articles, only 8 of them with full text. Getting them in took repeated manual seeding, because PDF downloads from PMC and other hosts are refused for scripts, because one failed ingestion left a half-built record that blocked every retry until someone deleted rows by hand, and because several sources were unreachable at various points. The README promises 100-150 articles across three narratives, and the project's own evidence pack says new EJPH articles are meant to arrive by API. None of that exists yet.

<!-- ce-section: work-relationships -->
### How This Work Fits Together

This plan covers the automatic EJPH intake only. The breakdown below is the current understanding, not a committed roadmap.

- Local setup and onboarding (README quick start broken: the MinIO image is gone from Docker Hub, `.env` values are not passed into the container, the embedding model download stalls). Can proceed independently of this plan.
- Results visibility after a seed or sync, beyond the minimum progress view in R13. Enables a maintainer to trust this plan's output; still to decide how far it goes.
- Search behavior when the corpus has nothing good on a claim. Depends on this plan having produced a corpus; still to decide.
- Non-open-access and non-EJPH articles (the 12 seed articles whose PDFs are blocked, other journals such as WHO and ECDC). Still to decide.

### Actors

- A1. Maintainer: starts or schedules the intake, watches its progress, and fixes what it reports.
- A2. Health communicator: searches the database and relies on what was ingested being full text from a trusted source.

### Key Decisions

- **Source decides what enters, topic does not.** EJPH is EUPHA's own journal, so being in EJPH is the fit test. (session-settled: user-directed — chosen over relevance scoring with a borderline review list, and over keyword matching: the user wants nothing to stop an EJPH article from entering.) Governs R1, R2.
- **Backfill year by year, then keep syncing.** (session-settled: user-directed — chosen over a one-off load of the latest 100, and over latest-100-then-sync-only: a growing corpus and an automatic arrival path.) Governs R4, R5.
- **Official full text first, PDF only as fallback, through official channels only.** (session-settled: user-directed — chosen over PDF-only and over keeping both: official text is cleaner and avoids slow PDF parsing, accepting that retrieval numbers measured on parsed PDFs no longer describe the live corpus exactly.) Governs R7, R8, R9.
- **A failed or abandoned attempt is retried automatically, and an attempt still marked running is retried only after proving nothing is working on it.** (session-settled: user-directed — chosen over never creating a record until success, over an explicit retry button, and over a fixed timeout: failed ingestions blocked retries and needed manual database cleanup, and a long parse must never be killed by a clock.) Governs R10, R11.
- **Every open-access licence is accepted, including the few no-derivatives ones.** (session-settled: user-directed — chosen over CC BY only and over CC BY plus CC BY-NC: the largest corpus, taken with the legal terms for non-commercial and no-derivatives use still unconfirmed by EUPHA or Data For Good.) Governs R1, R14.
- **A source being down means "try later", not "this article failed".** Governs R12.

### Requirements

**What enters**

- R1. Every EJPH open-access research article is eligible for ingestion, whatever its topic.
- R2. Articles that are not open access, or are not research articles (for example conference abstracts), are not ingested.
- R3. An article already in the database is never ingested twice, whichever entry point brought it in (this intake, the seed command, the web form).

**How articles arrive**

- R4. The backfill works from the most recent publication year backwards, one year at a time, and records which years are complete so it resumes where it stopped.
- R5. A weekly sync ingests articles published since the previous sync.
- R6. The first milestone is 100 EJPH articles with full text in the database, with progress toward it visible to the maintainer.

**Where the text comes from**

- R7. Full text comes first from the official full-text service for PubMed Central copies. When an article has no such copy, the PDF is tried through official links only. When neither works, the article is stored as metadata-only and listed as such.
- R8. Full text that arrives as structured text goes through the same chunking and embedding as text from a PDF, and each article records which source its text came from.
- R9. No request imitates a browser or otherwise works around a site's block on automated clients.

**Failure, retry, and outages** (shared by every ingestion entry point, not only this intake)

- R10. A DOI whose last attempt failed is retried automatically the next time anyone submits it (intake, seed command, web form, PDF upload). The earlier failure stays in the article's run history, and a failed attempt never leaves a record that the duplicate check treats as already ingested.
- R11. A run still marked running is retried only when the new attempt shows nothing is working on it. When something is, the caller is told ingestion is in progress and no second run starts.
- R12. An unreachable or slow source leaves the affected articles waiting, never failed. The intake continues with other work and picks the waiting ones up on a later pass.

**Visibility**

- R13. A maintainer can see, per publication year, how much of the backfill is done, and across all articles how many hold full text, are metadata-only, are waiting on a source, or failed.

**Licensing**

- R14. Each ingested article's licence is stored with it, so the corpus can later be narrowed to a stricter licence set, or individual articles removed, without re-fetching anything.

### Key Flows

- F1. Backfill pass
  - **Trigger:** The maintainer starts the backfill, or the schedule fires.
  - **Actors:** A1
  - **Steps:** List the open-access EJPH research articles of the next incomplete year; skip any already in the database; ingest the rest, newest first; mark the year complete only when every article in it is full text, metadata-only, or failed for a reason that retrying cannot fix.
  - **Outcome:** Progress advances year by year and survives a stop.
  - **Covered by:** R1, R2, R3, R4, R6, R12

- F2. Retrying a failed DOI
  - **Trigger:** Anyone submits a DOI whose last run failed or was abandoned.
  - **Actors:** A1
  - **Steps:** Check whether anything is still working on the last run; if not, start a new run and keep the old failure in history; if so, report "in progress".
  - **Outcome:** No manual database cleanup, no duplicate work.
  - **Covered by:** R10, R11

### Acceptance Examples

- AE1. **Covers R10.** Given a DOI whose last run failed at the author step, when someone submits it again, a new run starts, the old failure is still in its history, and no duplicate-DOI error is shown.
- AE2. **Covers R11.** Given a run marked running whose process was killed, when the DOI is submitted again, the new attempt proceeds. Given a run marked running that is parsing a long PDF, the same submission reports "in progress" and starts nothing.
- AE3. **Covers R12.** Given the full-text service is unreachable during a sync, the affected articles are marked waiting, the sync finishes the other articles, and the next sync ingests the waiting ones. None is reported as failed.
- AE4. **Covers R7.** Given an open-access article with no PubMed Central copy and no PDF reachable through an official link, it is stored as metadata-only and appears in the metadata-only count.
- AE5. **Covers R14.** Given an article under a no-derivatives licence was ingested, its licence is recorded, and a maintainer can list or remove every article under that licence.
- AE6. **Covers R3, R4.** Given a year that was fully processed, when the backfill runs again, it ingests nothing new and creates no duplicates.

### Success Criteria

- 100 EJPH articles with full text are embedded and searchable in the database.
- Running the same backfill or sync twice changes nothing the second time.
- Killing the process mid-ingestion, or cutting a source for a while, leaves no article that cannot be retried by the next pass.

### Scope Boundaries

**Deferred for later**

- Other journals and sources (WHO, ECDC), and open-access articles outside EJPH.
- Relevance scoring or a review queue for the three narratives.
- The 12 seed articles that are not open access; they stay metadata-only.
- Search behavior when the corpus has nothing good on a claim.
- Re-running the retrieval evaluation in `eval/` on structured text instead of parsed PDFs.
- Local setup and onboarding fixes.

### Dependencies / Assumptions

- Verified read-only on 2026-12-05: OpenAlex lists EJPH works (ISSN 1101-1262 and 1464-360X); open-access research articles number 594 for 2025-2026 (541 with a PubMed Central copy, 91%), 1,488 for 2022-2026 (1,429, 96%) and 5,604 across all years (2,019, 36%); licences since 2022 are CC BY (763) and CC BY-NC (709).
- Verified: NCBI's PubMed Central service returned structured full text, 23-101 KB with 3-27 sections, for 10 of 10 sampled recent EJPH articles. The sample was recent articles only.
- Europe PMC, Crossref and Unpaywall were not responding on that day, and PMC PDF links return 403 to scripts. The plan relies on neither.
- Before 2022 only about a third of open-access EJPH articles have a PubMed Central copy, so older years will be less complete.
- Assumed: the 23 existing seed articles stay in the database, and "100" counts EJPH articles on top of them.
- Not confirmed: that storing, chunking, embedding and showing excerpts of this text is permitted under CC BY-NC and under the no-derivatives licences (9 articles since 2022), and which EU text-and-data-mining rules apply. The user chose to proceed on every open-access licence. Owner: EUPHA or Data For Good to confirm; R14 keeps the choice reversible. The same question applies to the seed articles already stored, some of which are not openly licensed.

### Outstanding Questions

**Deferred to Planning**

- How "nothing is working on it" is established (a lock held by the running process, or a progress heartbeat); a last-update time alone is not enough because a long parse updates nothing for minutes.
- How the pipeline takes structured text beside a PDF, and how the source of each article's text is recorded.
- Where the weekly sync runs in the deployment, and how the backfill is paced given the slow CPU parsing and embedding.
- How per-year progress is stored, and how R13's view is surfaced.
- Whether any licence requires attribution or a notice to be shown with an article's text.
- Request rates and identification for OpenAlex and NCBI (NCBI allows about 3 requests a second without an API key).

### Sources / Research

- `eu_fact_force/ingestion/services.py` (`ingest_by_doi`, `_run_pipeline`, `_record_failure`): the document is created before the risky steps, and the duplicate check treats any existing DOI as ingested.
- `eu_fact_force/ingestion/models.py` (`IngestionRun`): has status, stage, and an updated timestamp that only changes at stage boundaries.
- `eu_fact_force/ingestion/views.py` and `eu_fact_force/ingestion/management/commands/seed_db.py`: the two callers of `ingest_by_doi` today; `ingest_by_pdf` has no caller.
- `README.md` (Scope V0): 100-150 articles across three priority narratives from EJPH, WHO, ECDC and other trusted sources.
- `eval/EVIDENCE_PACK.md` on branch `eval/retrieval-upgrades`: states the intent that new EJPH articles arrive through an API, and records that nothing in the repository does this yet.

---

## Planning Contract

Product Contract unchanged. Planning added only the sections below; every R, A, F and AE ID keeps its meaning.

### Key Technical Decisions

- KTD1. **A failed DOI reuses its existing `Document`; "ingested" means the latest run succeeded.** `Document.doi` has a database unique constraint (`unique_document_doi_when_nonempty`), so a retry cannot create a second record, and `IngestionRun.start` already allows a new run on the same document. A retry therefore clears the failed attempt's derived rows (chunks, parsed artifact, author links), drops its source-file reference, resets its text source and licence, and starts a new run, leaving older runs as history. The duplicate check changes from "a document exists" to "its latest run succeeded" and compares DOIs case-insensitively. Implements R3, R10.
- KTD2. **Two bounded management commands, run by the platform's scheduler.** `ingest_ejph --backfill` and `ingest_ejph --sync` each do a budgeted amount of work and exit; progress lives in the database, so the next invocation resumes. The repository has no task queue or scheduler dependency, and the deployment (Docker, gunicorn) has no cron of its own, so none is added. Implements R4, R5, R12.
- KTD3. **OpenAlex lists what exists; NCBI's PubMed Central `efetch` supplies the text.** OpenAlex was reachable throughout the session and carries the ISSN filter, open-access flag, PubMed Central ID, publication date and licence in one record. NCBI returned structured full text for 10 of 10 sampled recent articles. Europe PMC, Crossref and Unpaywall were unreachable and are not used by this intake. The listing record also supplies the article's metadata, so the intake does not call the six-source `fetch_all`, whose per-source failures are swallowed and would hide an outage; the intake's ingestion paths take that metadata as an argument (U3), and only the form, seed and PDF-upload paths keep calling `fetch_all`. Implements R7, R12. (session-settled: user-directed — chosen over PDF-only and over keeping both: official text is cleaner and skips slow PDF parsing.)
- KTD4. **Structured text becomes a `ParsedArtifact` with no Docling output.** `ParsedArtifact.docling_output` becomes nullable, the parser identity and PubMed Central ID go in `parser_config`, and the text from the article body is chunked by the existing `split_into_paragraph_chunks` and embedded by the existing path. The raw XML is not stored, because it is re-fetchable by its ID. Implements R8.
- KTD5. **`Document` gains `license`, `text_source` and `publication_date`.** Licence is taken from OpenAlex's best open-access location, falling back to the article XML's licence link. `text_source` is `pdf`, `pmc_xml`, or empty for metadata-only. Publication date drives year-by-year backfill and the sync window. Implements R8, R14.
- KTD6. **"Nothing is working on it" is proven with a Postgres advisory lock held for the length of a run.** Each run takes a session-level lock whose bigint key is the first 8 bytes of the SHA-256 of the lowercased DOI (`hash_doi` already hashes a DOI but returns hex text and is unused today) and releases it in a `finally` block; the lock also vanishes when the process or its connection dies. A new attempt that finds a `running` run tries the lock: acquired means abandoned, so the old run is marked failed and the attempt proceeds; refused means a live run, and the caller gets an "in progress" error. A last-update time cannot do this, because `IngestionRun.updated_at` only moves at stage boundaries and a Docling parse can run for minutes within one stage. Implements R11. (session-settled: user-directed — chosen over a fixed timeout, over an explicit retry, and over never creating a record until success: a long parse must never be killed by a clock.)
- KTD7. **A source outage is its own run outcome, `waiting`.** A timeout, connection error, 429 or 5xx from OpenAlex or NCBI raises `SourceUnavailableError`, which sets the run to `waiting` and keeps the stub for reuse. The next pass starts a new run for each waiting article, first in its order, and waiting runs do not count toward KTD8's failed-attempt count. A year is not marked complete while any article in it is waiting. Implements R12.
- KTD8. **Three failed runs stop an article from blocking its year, and it stays retryable.** A year counts as complete when every article in it is full text, metadata-only, or has three `failed` runs in its history (waiting runs do not count). This is how the intake applies F1's "failed for a reason that retrying cannot fix" without a person classifying errors. Failed articles are still retried at the start of every later pass, after waiting articles and before new ones, within the pass budget, so R10 holds for the intake. The number three is an assumption (see Assumptions).
- KTD9. **XML is parsed with `defusedxml`, added as a dependency.** Fetched XML is external input; the standard library parser is not hardened against entity expansion. The implementer may use equivalent protections instead.
- KTD10. **Tests replay metadata but never commit article full text.** OpenAlex listings are recorded with the repository's existing cassette tooling (the `email` filter is extended to `mailto`). NCBI responses are faked with small synthetic JATS fixtures, so no article text is committed while the licence question is open.

### High-Level Technical Design

*This section illustrates the intended shape for review; the Requirements and KTDs govern.*

Per-article decision flow inside one command pass:

```mermaid
flowchart TB
  A[List EJPH open-access research articles for the window] --> B{Latest run already succeeded?}
  B -->|yes| Z[Skip]
  B -->|no| C{Lock on this DOI refused?}
  C -->|yes| Y[Count as in progress and move on]
  C -->|no| D[Take lock, reuse or create the Document, start a run]
  D --> E{Listing shows a PubMed Central copy?}
  E -->|yes| F[Fetch structured text from NCBI]
  F -->|source unreachable| W[Run becomes waiting]
  F -->|text with a body| G[Convert, chunk, embed: full text]
  F -->|no body| H
  E -->|no| H{Open-access PDF reachable by an official link?}
  H -->|yes| I[Parse with Docling, chunk, embed: full text]
  H -->|no| J[Metadata only]
```

Run lifecycle, including retries:

```mermaid
stateDiagram-v2
  [*] --> running: every attempt starts a new run
  running --> success: full text or metadata-only
  running --> failed: error, or found abandoned by a later attempt
  running --> waiting: source unreachable
  success --> [*]
  failed --> [*]
  waiting --> [*]
```

### Assumptions

- The scoping confirmation was skipped because the run is autonomous; the assumptions below were made without it.
- Three failed runs is the year-completion cap (KTD8). The sync lists from the last successful sync minus a 14-day overlap, or the trailing 60 days on its first run, so late-indexed articles are not missed, deduplicating by DOI.
- The converted text covers title, abstract, body paragraphs with their section headings, and figure and table captions. It leaves out reference lists and table cell contents.
- An article whose NCBI response has no body (for example an abstract-only record) falls through to the PDF step and then to metadata-only.
- The database is reached directly, not through a transaction-level connection pooler, because session-level advisory locks do not survive one. If production uses one, KTD6 needs the heartbeat alternative below.

### Alternatives Considered

- **A heartbeat column instead of an advisory lock.** A run would update a timestamp every few seconds and a later attempt would treat a stale one as dead. It works behind a pooler, but a parse that blocks inside one native call cannot beat on schedule, which would let a live run be declared dead. Kept as the fallback if the lock cannot be used.
- **An in-process scheduler (a task queue or a thread in the web process).** It would run the weekly sync without outside help, but it adds a dependency and a failure mode the repository does not have, and a restart would lose the schedule. The platform scheduler already exists.
- **Europe PMC for full text.** It returns the same structured text for articles it flags open access, but it was unreachable repeatedly in this session and answers more slowly than NCBI.
- **Storing the raw XML in object storage.** It would keep the exact source text, but it adds storage and a licence question for no current requirement; the ID makes the text re-fetchable.

### Risks and Dependencies

- **Licence terms are unconfirmed** (R14, Dependencies / Assumptions). Mitigation: the licence is stored per article, so the corpus can be narrowed or removed later without re-fetching.
- **OpenAlex or NCBI changes their API or limits.** Mitigation: both are used through one small client each, with requests spaced to NCBI's published limit of about 3 per second without an API key, and an optional contact email passed from the environment, never written in code.
- **Article XML varies across years and layouts.** Mitigation: the converter is tested on synthetic fixtures covering missing abstracts, nested sections and empty bodies, and an article that cannot be converted falls through to the PDF step.
- **CPU time.** Embedding 100 articles on CPU takes a long time; the bounded budgets (KTD2) keep each scheduled run short, and the structured text path avoids the slower Docling parse.
- **A retry reuses a stub, so clearing derived rows must be complete** or an old chunk could survive into the new run. Covered by U2's test scenarios.

---

## Implementation Units

### U1. Data model for text source, licence, outage and progress

- **Goal:** Add the fields and tables the later units need, in one migration.
- **Requirements:** R6, R12, R13, R14; KTD4, KTD5, KTD7, KTD8.
- **Dependencies:** none.
- **Files:** `eu_fact_force/ingestion/models.py`, `eu_fact_force/ingestion/migrations/0009_*.py`, `eu_fact_force/ingestion/admin.py`, `eu_fact_force/ingestion/intake/__init__.py` (new), `eu_fact_force/ingestion/intake/errors.py` (new), `tests/factories.py`, `tests/ingestion/test_models.py`.
- **Approach:**
  - `Document`: add `license`, `text_source`, `publication_date`.
  - `ParsedArtifact.docling_output`: make nullable.
  - `IngestionRun`: add `waiting` to `Status`. KTD8's failed-run count is derived from an article's run history, so no counter column is added.
  - New `IntakeProgress` model: one row per window (a backfill year, or the sync), holding status, article counts and last-run time. It stays EJPH-specific.
  - Define `SourceUnavailableError` in `intake/errors.py`, so the units that raise or catch it share one definition.
  - Show the new fields in the admin.
- **Patterns to follow:** existing `TimeStampedModel` subclasses and `TextChoices` in `eu_fact_force/ingestion/models.py`; factories in `tests/factories.py`.
- **Test scenarios:**
  - A `Document` saved with a licence, text source and publication date round-trips and defaults to empty values for existing rows.
  - A `ParsedArtifact` with `docling_output=None` saves, and one with Docling output still does.
  - An `IngestionRun` can be saved with `waiting` status.
  - `IntakeProgress` rows are unique per window.
- **Verification:** `makemigrations --check` reports no pending changes, and the existing model tests still pass.

### U2. Retry-safe ingestion and liveness lock

- **Goal:** Make every entry point retry failed and abandoned DOIs automatically and refuse a second run on a live one.
- **Requirements:** R3, R10, R11; F2; AE1, AE2; KTD1, KTD6.
- **Dependencies:** U1.
- **Files:** `eu_fact_force/ingestion/services.py`, `eu_fact_force/ingestion/locks.py` (new), `eu_fact_force/ingestion/views.py`, `eu_fact_force/ingestion/management/commands/seed_db.py`, `tests/ingestion/test_ingest_by_doi.py`, `tests/ingestion/test_locks.py` (new), `tests/ingestion/test_seed_db.py`.
- **Execution note:** Start with failing tests for the retry and lock scenarios; the lock behavior is easy to get subtly wrong.
- **Approach:**
  - Replace the "document exists" duplicate check with the latest-run rule in `ingest_by_doi` and `ingest_by_pdf`.
  - Reuse the stub: clear its chunks, parsed artifact and author links, drop its source-file reference, reset `text_source` and `license`, then start a new run.
  - Wrap each run in the DOI lock from `locks.py` (key and release as in KTD6); a `running` latest run that yields the lock is marked failed as abandoned before the retry.
  - The live-lock scenarios run as `transaction=True` tests with a second real database connection, because the default `django_db` test puts everything on one connection inside one transaction, where a session lock is re-entrant and a second connection cannot see uncommitted rows.
  - Add `IngestionInProgressError`; `views.py` and `seed_db.py` report it as "in progress" and the seed counts it separately from duplicates.
- **Patterns to follow:** the patch-based style in `tests/ingestion/test_ingest_by_doi.py`; `hash_doi` for the lock key.
- **Test scenarios:**
  - Covers AE1. A DOI whose latest run failed at the author step is submitted again: a new run starts, the old failed run remains, and no duplicate error is raised.
  - A DOI whose latest run succeeded, or succeeded as metadata-only, still raises `DuplicateDOIError`.
  - The same DOI in a different letter case is treated as the same article.
  - Covers AE2. A `running` run whose lock is free (simulated by never taking it) is marked failed as abandoned and the attempt proceeds.
  - Covers AE2. A `running` run whose lock is held by a second database connection raises `IngestionInProgressError` and creates no new run.
  - After a failed run is retried, no chunk, parsed artifact or author link from the first attempt survives alongside the new ones.
  - A retry after a failure at the parse stage ends with exactly one parsed artifact and one source-file reference.
  - Two letter-case variants of one DOI take the same lock.
  - The seed command counts an in-progress DOI separately and does not crash the batch.
  - The web form shows the in-progress message, not a generic error.
- **Verification:** All of the above pass against a real Postgres, and the existing `ingest_by_doi` and seed tests still pass.

### U3. Structured full text path

- **Goal:** Turn an NCBI full-text response into chunks and embeddings through the existing pipeline.
- **Requirements:** R7, R8, R9, R12; KTD3, KTD4, KTD9.
- **Dependencies:** U1, U2.
- **Files:** `eu_fact_force/ingestion/intake/jats.py` (new), `eu_fact_force/ingestion/intake/ncbi_pmc.py` (new), `eu_fact_force/ingestion/services.py`, `pyproject.toml`, `uv.lock`, `tests/ingestion/test_jats.py` (new), `tests/ingestion/test_ncbi_pmc.py` (new), `tests/ingestion/fixtures/jats_*.xml` (new, synthetic).
- **Approach:**
  - `jats.py` converts the XML to paragraph text under the Assumptions' coverage rule.
  - `ncbi_pmc.py` fetches one article by PubMed Central ID, spaces requests to NCBI's limit, sends a tool name and an optional contact email taken from the environment, and raises `SourceUnavailableError` on timeout, connection error, 429 or 5xx.
  - `services.py` gains an ingestion path that takes text instead of a PDF, sets `text_source` and `license`, and creates the `ParsedArtifact` and chunks as today.
  - The text path and the intake's PDF fallback take the listing metadata (U4) as an argument and write it to the document, authors and run payload in place of `_acquire_metadata`; only the form, seed and PDF-upload paths keep calling `fetch_all`.
  - A narrow PDF download for the intake fetches only the PDF link from the listing: it raises `SourceUnavailableError` on timeout, connection error, 429 or 5xx, and returns nothing on a 403 or a non-PDF body. The existing `_download_pdf`, which tries every parser, stays for the seed and form paths.
  - Nothing here sets request headers to look like a browser.
- **Patterns to follow:** `eu_fact_force/ingestion/chunking.py` (`split_into_paragraph_chunks`), `_run_pipeline` in `eu_fact_force/ingestion/services.py`.
- **Test scenarios:**
  - A synthetic article with abstract, nested sections and captions converts to text containing each, in order, with headings.
  - Reference lists and table cell contents are absent from the converted text.
  - An article with no abstract, and one with an empty body, convert without error; the empty-body one is reported as "no body".
  - A response with an XML entity-expansion payload is rejected without exhausting memory.
  - Covers AE3. A timeout or 503 from NCBI raises `SourceUnavailableError` and the run ends `waiting`, not `failed`.
  - A successful fetch produces chunks with embeddings requested, a `ParsedArtifact` with no Docling output, `text_source` set to `pmc_xml` and the licence stored.
  - Requests carry the tool name and contact email only when configured, and carry no browser-style headers.
  - Ingesting from listing metadata makes no call to `fetch_all`.
  - The intake's PDF download returns nothing on a 403 and on a non-PDF body, raises `SourceUnavailableError` on a 503, and makes no request to Crossref or Unpaywall.
- **Verification:** The new tests pass offline, and the existing PDF ingestion tests still pass unchanged.

### U4. EJPH discovery from OpenAlex

- **Goal:** List the open-access EJPH research articles for a year or a recent window, with the metadata ingestion needs.
- **Requirements:** R1, R2, R14; KTD3, KTD5.
- **Dependencies:** U1.
- **Files:** `eu_fact_force/ingestion/intake/openalex_listing.py` (new), `tests/ingestion/test_openalex_listing.py` (new), `tests/ingestion/cassettes/` (new cassette), `tests/ingestion/conftest.py`.
- **Approach:**
  - Filter by the journal's ISSNs (1101-1262 and 1464-360X), article type and open access; page through results with OpenAlex's cursor.
  - Return, per work: DOI, title, authors, publication date, PubMed Central ID, licence, an open-access PDF link and the metadata in the shape the pipeline already stores.
  - Works without a DOI are counted as skipped, not ingested.
  - Pass a contact email as `mailto` only when configured; extend the cassette filter to hide it.
- **Patterns to follow:** `eu_fact_force/ingestion/data_collection/parsers/openalex.py` for the work fields and the ORCID cleanup; the cassette setup in `tests/ingestion/conftest.py`.
- **Test scenarios:**
  - A year window returns only works inside that year, newest first.
  - A multi-page result is fully consumed through the cursor, with no work repeated.
  - A work with no DOI is skipped and counted.
  - A work with no PubMed Central ID is returned with that field empty so the PDF step can run.
  - Conference abstracts and other non-research types are not returned.
  - Covers R2. A closed-access work is not returned.
  - A timeout or 5xx raises `SourceUnavailableError`.
  - The cassette contains no `mailto` value.
- **Verification:** Tests pass offline from the cassette and fakes.

### U5. Backfill and sync commands

- **Goal:** Run the whole intake: list, ingest by the decision flow, record progress, and resume.
- **Requirements:** R1, R4, R5, R6, R12; F1; AE3, AE4, AE6; KTD2, KTD7, KTD8.
- **Dependencies:** U2, U3, U4.
- **Files:** `eu_fact_force/ingestion/intake/ejph.py` (new), `eu_fact_force/ingestion/management/commands/ingest_ejph.py` (new), `tests/ingestion/test_ejph_intake.py` (new), `tests/ingestion/test_ingest_ejph_command.py` (new).
- **Execution note:** Cover the resume and outage scenarios with integration-style tests; mocks alone will not show that a stopped pass resumes correctly.
- **Approach:**
  - `ejph.py` holds the pass logic: choose the next incomplete year (newest first) or the trailing sync window; for each article apply the flow in the High-Level Technical Design; update `IntakeProgress`.
  - Order within a pass: waiting articles, then failed ones (R10), then new ones.
  - Mark a year complete only under KTD8's rule.
  - The command takes `--backfill`, `--sync`, `--max-articles`, `--max-minutes`, and `--year` for a targeted run, and exits cleanly when a budget is spent.
- **Test scenarios:**
  - Covers AE6. A year that was completed is skipped on the next backfill and creates no duplicates.
  - A pass stopped by the article budget resumes in the next invocation at the first unfinished article.
  - Covers AE3. With NCBI unreachable for some articles, those end `waiting`, the pass still finishes the others, and a later pass ingests them; none is reported failed.
  - Covers AE4. An article with no PubMed Central copy and no reachable PDF is stored metadata-only and counted as such.
  - A year with a waiting article is not marked complete; one with an article at the failed-run cap is.
  - An article at the cap is still retried on a later pass, after waiting articles and before new ones.
  - The sync lists from the last successful sync minus the overlap (the trailing 60 days on its first run) and ingests only articles not already ingested.
  - Two passes started at once never ingest the same article twice (the second sees the lock).
  - Backfill goes newest year first, and newest article first within a year.
- **Verification:** The tests pass, and a live smoke run described in the Verification Contract ingests a small number of real articles and reruns without changes.

### U6. Progress view

- **Goal:** Let a maintainer see backfill progress and outcome counts without reading logs.
- **Requirements:** R6, R13, R14; AE5.
- **Dependencies:** U5.
- **Files:** `eu_fact_force/ingestion/management/commands/ingest_ejph.py`, `eu_fact_force/ingestion/admin.py`, `tests/ingestion/test_ingest_ejph_command.py`.
- **Approach:** `ingest_ejph --status` prints, per year, listed, ingested and waiting counts and whether the year is complete, then the overall counts of full text, metadata-only, waiting and failed, and progress toward the 100-article milestone. The admin lists `IntakeProgress` and shows `text_source`, licence and latest run status on documents, and the document admin gets a filter on `license`, so a maintainer can list, and with the admin's delete action remove, every article under one licence.
- **Test scenarios:**
  - With mixed outcomes in the database, `--status` prints the correct counts per year and in total.
  - With nothing ingested, `--status` prints zeros without error.
  - Progress toward 100 counts only EJPH articles that hold full text.
  - Covers AE5. Filtering documents by licence lists exactly the articles with that licence, and deleting them removes their chunks and runs.
- **Verification:** The command output matches a database count query on the same data.

### U7. Configuration and operator documentation

- **Goal:** Make the intake runnable and schedulable by someone who has not seen this plan.
- **Requirements:** R5, R9; KTD2.
- **Dependencies:** U5.
- **Files:** `docker-compose.yml`, `.env.template`, `README.md`.
- **Approach:**
  - Pass the optional contact email variable into the app container; other environment gaps in `docker-compose.yml` belong to the local-setup area.
  - Add commented entries to `.env.template`.
  - A README section describes the two commands, the budget flags, and how to schedule the weekly sync and the backfill with the host platform's scheduled-task feature.
  - State that the contact email is optional and sent to NCBI and OpenAlex only when set.
  - State that the intake's lock needs a direct database connection, not a transaction-level pooler.
- **Test expectation:** none -- configuration and documentation only; the commands themselves are covered by U5 and U6.
- **Verification:** `docker compose config` accepts the file, and the container sees the variables when they are set.

---

## Verification Contract

| Gate | Command or check | Proves |
|---|---|---|
| Unit and integration tests | `DATABASE_URL=postgresql://eu_fact_force:eu_fact_force@localhost:5432/eu_fact_force uv run pytest tests/ingestion -q` with Postgres and the S3-compatible service from `docker-compose.yml` running | Every U-ID's test scenarios, against real Postgres locks |
| Migrations | `uv run python manage.py makemigrations --check --dry-run` | U1's migration is complete |
| Lint | `uv run ruff check eu_fact_force tests` | The pre-commit rule set passes |
| Live smoke | In the compose stack, `ingest_ejph --backfill --max-articles 3`, then `--status`, then the same backfill again | Real OpenAlex and NCBI work end to end; the second run ingests nothing new (AE6) |
| Abandoned run | Start an ingestion, kill the process, resubmit the DOI | The new attempt proceeds (AE2) |

Tests that reach embeddings patch `add_embeddings`, following `tests/ingestion/test_ingest_by_doi.py`.

## Definition of Done

- Every unit's test scenarios exist and pass, and the gates in the Verification Contract pass.
- Covers the milestone: a smoke or scheduled run has produced at least 100 EJPH articles with full text, or the shortfall and its cause are reported.
- No request in the new code imitates a browser, and no article full text is committed to the repository.
- Dead-end or experimental code from approaches that did not pan out is removed from the diff.
- The pull request description lists the licence confirmation still owed by EUPHA or Data For Good, and the assumptions above.
