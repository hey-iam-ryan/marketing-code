---
status: completed
issue: 85
branch: fix/85-harden-story-sources
level: medium
---

# Harden the story-sourcing checks (T030, #85)

## Outcome
Close three open review findings on T030 (Vuong, #85, 2026-11-12) in `services/ops/content/`
without changing the output contract of `python3 -m content stories`.

## Constraints
- Scope is the `content` package only. Keep `domains.source_key` byte-for-byte equivalent to
  `scripts/scene_script._source_key`; its parity test must stay green.
- No new third-party dependency (no public-suffix package); the service image stays as is.
- No extra network request. The second source asserted by the model is **not** fetched
  (owner decision, 2026-11-14); the Director still opens the top-5 sources by hand.
- No secrets, no raw Internet data in tests; fixtures are short hand-written strings.

## Non-goals
- Fetching or validating the second source URL.
- Extending the blocked-domain list (Instagram, Threads, Vimeo): that is a Director decision.
- Changing the subdomain rule in `scripts/scene_script.py` (note it as a limitation in the PR).

## Changes
1. **RSS DOCTYPE/ENTITY** — `sources.py::_parse_feed`: reject a feed whose text contains
   `<!DOCTYPE` or `<!ENTITY` (case-insensitive) before `ET.fromstring`; the feed yields no
   candidates and the run continues with the other sources, like any other unparsable feed.
2. **HTTPS asset URLs** — `assets.py::require_downloadable`: raise `AssetError` unless the
   scheme is `https`. Check every caller of the download path (`fetch_commons_asset`,
   `_download_url`) keeps working with the Commons API URLs, which are already https.
3. **Registrable-domain counting** — `domains.py`: add a helper that maps a host to its
   registrable domain (last two labels; last three when the second-to-last label is a common
   second-level label such as `co`, `com`, `org`, `net`, `gov`, `edu`, `ac` under a two-letter
   ccTLD, e.g. `bbc.co.uk`, `vnexpress.com.vn`). Use it in `source_host`/`distinct_hosts` so
   `en.wikipedia.org` and `vi.wikipedia.org` count as one source, and in the `candidate_url`
   match of `factcheck.is_verified`. `source_key` is unchanged.
4. **Scoring token budget** (added 2026-11-14 after the real run failed twice with
   `model dùng hết max_tokens (reasoning_tokens: 2000)`: every current OpenRouter `:free` model
   reasons, and `scoring.py` hard-codes `max_tokens=2000`). Read the budget from the env name
   `STORY_LLM_MAX_TOKENS` in `client_from_env`, validated like `STORY_LLM_MAX_REQUESTS`
   (integer, range 1000–32000, default 8000, `ModelConfigError` on a bad value → exit 2), and pass
   it to `self.complete(...)` instead of the literal 2000. Document the name in
   `docs/story-sourcing-runbook.md` (table in section 1) and in the existing
   `STORY_LLM_MAX_REQUESTS` line of `services/ops/README.md`; add `STORY_LLM_MAX_TOKENS=` to
   `infra/secrets/ops.env.example` only if `STORY_LLM_MAX_REQUESTS` is already listed there.

## Acceptance criteria
- Test: a feed with `<!DOCTYPE` or `<!ENTITY` raises `SourceError`, which the run reports as a ⚠️ warning while the other sources continue.
- Test: `http://upload.wikimedia.org/...` is refused; the https form is accepted.
- Test: a fact sourced only from `en.wikipedia.org` + `vi.wikipedia.org` is dropped; one from
  `en.wikipedia.org` + `bbc.co.uk` is kept; `news.bbc.co.uk` + `bbc.co.uk` is dropped.
- Test: the candidate-host match still accepts a fact whose source is a sibling subdomain of
  the candidate (`en.wikipedia.org` candidate, `vi.wikipedia.org` + other-site sources).
- Test: scoring sends `max_tokens=8000` by default and the env value when set; a non-integer
  or out-of-range `STORY_LLM_MAX_TOKENS` raises `ModelConfigError`.
- Existing tests, including the `scene_script` parity test, stay green.

## Validation
```sh
cd services/ops && python3 -m unittest discover -s content -t . -p 'test_*.py'
python3 -m unittest discover -s scripts -p 'test_*.py'
python3 scripts/check_repo.py
git diff --check
```

## Risk and rollback
Low: pure functions with unit tests, no schema or deploy change beyond the Ops image rebuild.
Roll back by reverting the merge commit.
