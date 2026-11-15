---
phase: 1
status: completed
---

# Phase 1 — Wikipedia Random via the Action API

## Context
`sources.fetch_wikipedia_random` (`services/ops/content/sources.py:248`) calls the REST endpoint
`/page/random/summary`, which answers 303. `content/http.py` refuses redirects on purpose
(`NoRedirectHandler`), so keep that and change the endpoint instead.

## Files
- Modify: `services/ops/content/sources.py` (`fetch_wikipedia_random`, a small Action API base
  constant if useful).
- Modify: `services/ops/content/test_sources.py` (`WikipediaTest.test_random_parses` and new
  cases).

## Steps
1. Call `https://{language}.wikipedia.org/w/api.php` with
   `action=query&format=json&formatversion=2&generator=random&grnnamespace=0&grnlimit=1&prop=extracts|info&exintro=1&explaintext=1&exsentences=3&inprop=url`
   (build with `urllib.parse.urlencode`), same `_headers()` and timeout.
2. Parse `query.pages[0]`: `title`, `extract`, `fullurl` (fallback `canonicalurl`). Reuse
   `_candidate(...)` with publisher `"Wikipedia"`. Missing/odd shapes → `SourceError` with the
   `Wikipedia Random:` prefix, or an empty list when there is no page.
3. Keep the URL `https` only (reuse the existing safe-URL logic in `sources.py`).

## Acceptance
- Test: Action API payload → one candidate with the right title/summary/url; request URL is the
  Action API with `generator=random`; User-Agent header sent.
- Test: non-object payload and missing `query.pages` → `SourceError` / empty list as designed.
- `fetch_candidates` still interleaves sources; existing tests pass.

## Validation
`cd services/ops && python3 -m unittest content.test_sources -v`

## Risk / rollback
Low. Revert the function to the REST call if the Action API shape changes.
