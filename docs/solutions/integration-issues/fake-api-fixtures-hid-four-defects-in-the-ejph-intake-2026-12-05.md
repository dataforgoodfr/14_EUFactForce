---
title: Hand-written API fixtures hid four real defects in the EJPH intake
date: 2026-12-05
category: integration-issues
module: eu_fact_force/ingestion/intake
problem_type: integration_issue
component: service_layer
symptoms:
  - "Every listed article skipped the full-text path (pmcid was always None)"
  - "OpenAlex answered HTTP 401 on the second page of a listing"
  - "158 of 328 open-access 'articles' for 2024 were supplement conference abstracts"
  - "The newest articles waited at the front of every pass and starved older ones"
root_cause: inadequate_documentation
resolution_type: code_fix
severity: high
tags: [openalex, ncbi, pmc, fixtures, live-smoke, pagination, conference-abstracts, retry]
---

# Hand-written API fixtures hid four real defects in the EJPH intake

## Problem
The EJPH intake (branch `feat/ejph-automatic-intake`, pull request pending) passed its whole offline suite while the first live runs against OpenAlex and NCBI found four defects that the hand-written fake payloads had hidden. None of the four was a logic slip; each was a wrong assumption about what the real service returns or how real data behaves.

## Symptoms
- No article took the PubMed Central full-text path, so every one fell to a publisher PDF link or metadata-only.
- `list_ejph_works` crashed on page 2 with `HTTP 401`.
- A 2024 listing contained conference abstracts such as 10.1093/eurpub/ckae144.263 next to real articles.
- With a small `--max-articles`, the three newest articles were retried first on every pass and the pass never reached older years.

## What Didn't Work
- Writing the fakes from the expected API shape. The fake `ids.pmcid` was `.../articles/PMC1234567`; the real value is `https://www.ncbi.nlm.nih.gov/pmc/articles/11967861` (digits only), so a `PMC\d+` regex matched nothing in production data.
- A first conference-abstract rule, "a DOI ending in a dotted number", validated on 2024 only. It also matched legacy volume.issue.page DOIs such as 10.1093/eurpub/13.4.299. A reviewer measured it against live data: for 1999 it kept 6 of 52 articles.

## Solution
- Read `ids.pmcid` by its trailing digits and rebuild `PMC<digits>` (`_pmcid` in `eu_fact_force/ingestion/intake/openalex_listing.py`), with a test that uses the real shape.
- Page the listing by `page=` number instead of `cursor=`. OpenAlex now asks for a free API key to page past the first page with a cursor; page-number paging still works up to 10,000 results, far above a year of EJPH.
- Treat only `ck<code>.<n>` and `<n>.suppl_<n>.<n>` DOIs as conference abstracts (`_CONFERENCE_ABSTRACT_DOI`), and keep a test with a legacy DOI. Live result after the fix: 1999 keeps 52 of 52.
- In `eu_fact_force/ingestion/intake/ejph.py`, give a waiting article a 6-hour cool-off and an article that already failed three times a 24-hour cool-off, do not charge waiting outcomes to the article budget, and stop a pass after five unreachable-source outcomes in a row (`OUTAGE_BREAKER`).

## Why This Works
Fixtures written from the author's expectation can only confirm that expectation. The live smoke run (`ingest_ejph --backfill --year 2024 --max-articles 3`) is the first thing that compares the code with the real services, and the cross-era check is what exposed that a rule validated on one year was wrong for another. Retry design needs bounded cool-offs and a circuit breaker, not just a `waiting` status, because a permanently refusing host looks identical to a short outage.

## Prevention
- Before writing a fixture for an external API, fetch one real response and copy its shape; keep a live smoke step in the plan's verification contract for any work that depends on external services.
- Validate any classification rule over data from several eras or sources, not the newest slice.
- Any pass that retries must have a cool-off for repeat failures and a limit on consecutive outages.

## Environment notes for this repository
- `uv lock` cannot re-resolve here (the `fitz>=0.0.1.dev2` requirement is unsatisfiable on some platform splits). A new direct dependency that is already locked as a transitive one needs a hand edit of the project entry in `uv.lock`, as was done for `defusedxml`.
- `ROOT_URLCONF` is `app.urls`, which only imports inside the container, so tests call view functions directly with a request factory.
- Every `manage.py` command loads the embedding model at startup and fails when Hugging Face is unreachable; set `HF_HUB_OFFLINE=1` once the model is cached.

## Related Issues
- Plan: `docs/plans/2026-12-05-1039-feat-ejph-automatic-intake-plan.md`.
