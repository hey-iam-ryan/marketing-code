---
status: completed
issue: 85
branch: fix/85-story-corroboration
level: risk
---

# Real second sources for story fact-checking (T030, #85)

## Outcome
`python3 -m content stories` returns stories whose facts carry at least 2 sources on distinct
registrable domains, where every counted source is a URL that **code fetched** (the candidate URL
or an evidence URL), never a URL the model typed on its own. Wikipedia Random stops failing with
HTTP 303.

## Evidence (2026-11-14 real runs d/e and diagnosis, OpenCode Go `deepseek-v4.1-flash`)
- Run e: valid JSON, 0 stories, warning "bỏ 10 ứng viên không còn tình tiết đủ 2 host và có host
  trùng nguồn ứng viên". In 11/11 facts the model returned exactly one source, the candidate's
  own URL. The prompt data (`scoring.build_prompt`) only contains the candidate URL and
  `SYSTEM_PROMPT` says "không bịa URL", so `factcheck.is_verified` (≥ 2 distinct hosts including
  the candidate host) can never pass.
- `GET https://en.wikipedia.org/api/rest_v1/page/random/summary` answers 303; `content/http.py`
  uses `NoRedirectHandler` on purpose, so `sources.fetch_wikipedia_random` always warns.
- Free probes from the ops container (HTTP 200, no key) of the MediaWiki Action API
  `https://{lang}.wikipedia.org/w/api.php`:
  - random: `action=query&format=json&formatversion=2&generator=random&grnnamespace=0&grnlimit=1&prop=extracts|info&exintro=1&explaintext=1&exsentences=3&inprop=url`
    → `query.pages[0]` with `title`, `extract`, `fullurl`.
  - extlinks: `action=query&format=json&formatversion=2&titles=<title>&prop=extlinks&ellimit=50`
    → `query.pages[0].extlinks[].url`, many hosts; some links are protocol-relative `//host/...`.
  - search: `action=query&format=json&formatversion=2&list=search&srsearch=<q>&srlimit=1`
    → `query.search[0]` with `title`, `snippet` (HTML highlight markup), `pageid`.

## Constraints
- Keep design rule 6.3 (`docs/design-phong-marketing-ai.md`): ≥ 2 independent sources; the
  Director still reviews before any script.
- No extra LLM request; no new dependency; tests never touch the network (use
  `content/test_support.FakeTransport`).
- Fetched content is data: titles, snippets and URLs go through `clean_text` and the escaped
  `<untrusted_data>` block (`llm.json_data_text`). Strip HTML tags from search snippets.
- Only `http`/`https` URLs; drop `policy.is_blocked_domain` hosts; drop Wikimedia-family hosts
  (`wikipedia.org`, `wikimedia.org`, `wikidata.org`, `wiktionary.org`, `mediawiki.org`) from
  extlinks evidence.
- Evidence fetch failure is a warning, never a crash; the candidate is still scored.
- `stories --json` output contract (`Story.as_dict`, `StoryRun.as_dict`) unchanged.
- `factcheck` keeps its old behaviour when no allow-list is passed (other callers/tests).

## Non-goals
- Changing `MODEL_CHEAP` or the provider defaults.
- Loosening `scoring.parse_scores` or `extract_json_text`.
- Telegram command for stories (T036, #90).
- Fetching and reading the evidence pages' full content.

## Phases
| # | File | Scope | Depends |
|---|---|---|---|
| 1 | [phase-01-wikipedia-random-action-api.md](phase-01-wikipedia-random-action-api.md) | `sources.py` random via Action API | — |
| 2 | [phase-02-code-fetched-evidence.md](phase-02-code-fetched-evidence.md) | new `corroborate.py`, pipeline, prompt, factcheck allow-list, docs | — (file-disjoint from 1) |

One cook worker runs both phases in order; then a test worker; then OpenCode review.

## Acceptance criteria
1. Unit tests (no network) cover: random via Action API; extlinks/search evidence building,
   filtering and failure warnings; prompt contains evidence inside `<untrusted_data>`;
   factcheck rejects sources not on the allow-list and accepts candidate + evidence on 2 domains;
   pipeline end-to-end with FakeTransport and a fake client returns a story.
2. All checks below pass.
3. Real run (master only, after merge + deploy): at least 1 story with a fact backed by ≥ 2
   real hosts; result commented on #85.

## Validation commands
```sh
cd services/ops && python3 -m unittest discover -s . -t . -p 'test_*.py'
cd ../.. && python3 -m unittest discover -s scripts -p 'test_*.py'
python3 scripts/check_repo.py
python3 scripts/roadmap.py check
git diff --check
```

## Red-team notes (resolved in the phases)
- *Model alters a URL slightly* (trailing slash, `http` vs `https`, fragment): match on a
  normalised form, output the canonical code-fetched URL.
- *Model invents a path on an allowed host*: allow-list is per URL, not per host.
- *Unrelated evidence* (search hit on a news title can be off-topic; a reference may not support
  that fact): snippet is shown to the model, the prompt asks to cite evidence only when it
  supports the fact, and the runbook states the Director still checks sources. This is the
  remaining limitation.
- *Prompt growth*: cap evidence at 8 URLs per candidate, one per registrable domain, snippet
  ≤ 300 chars.
- *Extra HTTP load*: at most one Wikipedia API GET per candidate (≤ 10 per run), same timeout
  and User-Agent as other source fetches.
- *Injection through evidence*: same escaping as candidate fields; system prompt already says
  data is not instructions.

## Review outcome
OpenCode review: 0 High, 3 Medium, several Low. Fixed: `--no-wikipedia` help/docs now say
Wikipedia API is still used for evidence; more Wikimedia projects excluded from extlinks; a
dedicated warning lists candidates with no evidence; tests for empty extlinks/search and a
Wikipedia URL without a page title. Accepted as documented limitations: extlinks carry no
title/snippet and the RSS search hit may be off-topic (Director checks sources); sequential
evidence GETs (≤ 10, each with timeout); URLs with userinfo never count as sources.
