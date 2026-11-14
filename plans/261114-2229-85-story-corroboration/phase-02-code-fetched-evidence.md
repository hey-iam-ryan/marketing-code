---
phase: 2
status: completed
---

# Phase 2 — Code-fetched evidence and an allow-list fact check

## Context
The model can only cite URLs present in the prompt data, and that data holds just the candidate
URL, so no fact reaches 2 domains. Code must fetch real second sources and the fact check must
count only those URLs.

Key code: `pipeline._items` / `pipeline.source_stories` (`services/ops/content/pipeline.py`),
`scoring.SYSTEM_PROMPT` / `scoring.build_prompt` (`scoring.py:54-105`),
`factcheck.is_verified` / `verified_facts` (`factcheck.py`), `domains.source_host` /
`distinct_hosts` / `registrable_domain`, `policy.is_blocked_domain`, `http.fetch_json`,
`sources._headers` / `USER_AGENT`.

## Files
- Create: `services/ops/content/corroborate.py`, `services/ops/content/test_corroborate.py`.
- Modify: `services/ops/content/pipeline.py`, `services/ops/content/scoring.py`,
  `services/ops/content/factcheck.py`.
- Modify tests: `services/ops/content/test_pipeline.py`, `test_scoring.py`, `test_factcheck.py`,
  `test_cli.py` (only where FakeTransport routes must add the new Wikipedia API calls).
- Modify docs: `docs/story-sourcing-runbook.md`, `services/ops/README.md` (story section only).

## Design
### `corroborate.py`
- `@dataclass(frozen=True) Evidence(url: str, title: str, snippet: str)`.
- `evidence_for(transport, candidate, *, language, timeout) -> tuple[Evidence, ...]`, raising
  `SourceError` (or a module error) on fetch/shape failure; the pipeline turns that into a warning.
  - Wikipedia candidate (`domains.source_host(candidate.url) == "wikipedia.org"`): title from the
    URL path `/wiki/<title>` (`urllib.parse.unquote`, `_` → space); call extlinks
    (`prop=extlinks&ellimit=50`); evidence = links with title `""`, snippet `""`.
  - Other candidates: call search (`list=search&srsearch=<candidate title>&srlimit=1`); evidence =
    the article URL `https://{language}.wikipedia.org/wiki/<title with spaces as _, quoted>`,
    title, snippet with HTML tags removed and `clean_text` applied, ≤ 300 chars.
- Filtering, in order: `//x` → `https://x`; only `http`/`https`; drop blocked domains
  (`policy.is_blocked_domain`); drop Wikimedia-family hosts for extlinks; drop the candidate's
  own registrable domain; keep the first URL per registrable domain; cap at 8
  (`MAX_EVIDENCE_PER_CANDIDATE`). Reject URLs longer than 500 chars.
- Same User-Agent and timeout as `sources.py`; one GET per candidate.

### `pipeline.py`
- After `fetch_candidates`, build evidence for each candidate sequentially; failure →
  `warnings.append("nguồn đối chiếu cho <id>: <lỗi>")`, evidence `()`.
- `_items` adds `"evidence": [{"url","title","snippet"}, ...]`.
- Fact check: `verified_facts(facts, candidate_url=candidate.url, allowed_sources=[candidate.url, *evidence urls])`.
- `Story`/`StoryRun.as_dict` unchanged. Update the drop warning text to say sources must be
  code-fetched ("đủ 2 nguồn khác tên miền trong danh sách nguồn đã lấy").

### `scoring.py`
- `build_prompt` copies `evidence` into each data item (url/title/snippet through `clean_text`),
  still inside the escaped `<untrusted_data>` block; tolerate missing `evidence` (empty list).
- `SYSTEM_PROMPT`: "sources" may only contain the candidate `url` or URLs in that candidate's
  `evidence`; cite an evidence URL only when its title/snippet or known content supports the fact;
  prefer facts with ≥ 2 sources; never write any other URL. Keep the JSON schema line and all
  security rules unchanged. Do not change `parse_scores`.

### `factcheck.py`
- `normalize_source(url) -> str`: lowercase scheme and host, `//` → `https:`, `http` → `https`,
  drop fragment, drop trailing `/` on the path, drop `www.`.
- `is_verified(fact, *, candidate_url=None, allowed_sources=None)` and the same keyword on
  `verified_facts`/`check_facts`. When `allowed_sources` is given: keep only fact sources whose
  normalised form matches an allowed one, replace them with the allowed (canonical) URL, then
  apply the existing ≥ 2 distinct hosts + candidate host rule. `verified_facts` returns facts with
  those filtered canonical sources so the Director only sees code-fetched URLs.
- `allowed_sources=None` keeps today's behaviour exactly. Update the module docstring.

### Docs
- Runbook: how second sources are gathered (extlinks / search), the per-URL allow-list, the new
  warning texts, and the limitation that evidence relevance is still checked by the Director.
- `services/ops/README.md`: one or two lines in the stories section.

## Acceptance
- `test_corroborate.py`: extlinks parsing with `//` links, Wikimedia/blocked/candidate-domain
  removal, one per domain, cap 8, long URL rejection; search path builds the article URL and
  strips HTML from the snippet; bad JSON / HTTP error → error the pipeline can warn on.
- `test_factcheck.py`: invented URL on an allowed host is not counted; `http`/trailing slash/
  fragment variants match; candidate + one evidence on another domain → verified with canonical
  URLs; `allowed_sources=None` unchanged.
- `test_scoring.py`: evidence appears in the user prompt inside `<untrusted_data>`, `<`/`>`
  escaped; prompt still builds without `evidence`.
- `test_pipeline.py`: FakeTransport with candidate feeds + Wikipedia API routes and a fake client
  citing candidate + evidence → one story; evidence fetch failure → warning and the run goes on;
  no LLM call count change.

## Validation
```sh
cd services/ops && python3 -m unittest discover -s . -t . -p 'test_*.py'
```
plus the plan-level commands.

## Risk / rollback
Medium: changes the fact rule used for every story. Rollback = revert the PR; `factcheck`
without `allowed_sources` is the old rule.
