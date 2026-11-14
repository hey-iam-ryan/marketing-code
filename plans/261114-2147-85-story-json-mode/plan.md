---
status: in-progress
issue: 85
branch: fix/85-story-json-mode
level: medium
---

# JSON mode and provider choice for story scoring (T030, #85)

## Outcome
The scoring step of `python3 -m content stories` asks the model for a JSON object through the
provider's JSON mode, and can run on OpenCode Go as well as OpenRouter. The output contract of
the CLI does not change.

Evidence (2026-11-14 real run 3, PR #188 already deployed): exit 1 with
`model trả nội dung không phải JSON hợp lệ (Expecting ',' delimiter tại dòng 1)` on both
attempts. `ChatClient.reply` (`services/ops/content/llm.py`) never sends `response_format`, so
the model writes free-form JSON. The current `MODEL_CHEAP`
(`nvidia/nemotron-3.5-lightning:free`) does not list `response_format` among its OpenRouter
supported parameters, so the owner chose to test first on an OpenCode Go model, which the
container already has a key for (`OPENCODE_API_KEY`, `TEXT_LLM_PROVIDER=opencode-go`).

## Constraints
- Scope: `services/ops/content/llm.py`, `services/ops/content/scoring.py`, their tests, and the
  docs named below. `content.run_text` (writer-vn, reviewer, motion) must send exactly the same
  payload as today: `response_format` is opt-in per call.
- Keys only from env names, only in the `Authorization` header; never in prompt, log, `repr` or
  error text. No new dependency. No network in tests (fake transport).
- Strict parsing stays: `extract_json_text` and `parse_scores` are not loosened.
- OpenRouter path keeps the `:free`-only rule; OpenCode Go path keeps its model allow-list.

## Non-goals
- Changing `MODEL_CHEAP` in GitHub Variables or `ops.env` (owner decides after the test run).
- JSON schema / structured outputs (`json_schema`); `json_object` is enough because the
  output is one object with a single `candidates` key.
- Changing the writer/reviewer/motion roles or `TEXT_LLM_PROVIDER` semantics.

## Changes
1. **`ChatClient.complete` / `reply`** (`llm.py`): new keyword `response_format: Mapping[str, object] | None = None`.
   When set, add `"response_format": dict(response_format)` to the payload. When the provider is
   `openrouter` and `response_format` is set, also add `"provider": {"require_parameters": True}`
   so OpenRouter refuses a model without JSON mode instead of silently ignoring it. When the
   response is HTTP 404 and `response_format` was sent, the `ModelError` text says the model may
   not support `response_format` (JSON mode); other status handling is unchanged.
2. **Scoring provider** (`scoring.py`): new env name `STORY_LLM_PROVIDER`, values `openrouter`
   (default) or `opencode-go`; any other value raises `ModelConfigError` (exit 2). The model id
   still comes from `MODEL_CHEAP`; the key comes from that provider's `key_env`
   (`OPENROUTER_API_KEY` or `OPENCODE_API_KEY`). `OpenRouterClient.__init__` accepts and forwards
   `provider` to `ChatClient`. Error messages name the right key/model env and do not mention
   `:free` for OpenCode Go.
3. **Scoring call** (`scoring.py::OpenRouterClient.score`): pass
   `response_format={"type": "json_object"}` to `self.complete(...)`.
4. **Docs**: add `STORY_LLM_PROVIDER` to the table in section 1 of
   `docs/story-sourcing-runbook.md` (and the exit-code `2` row), note that `MODEL_CHEAP` must
   support JSON mode on OpenRouter, and show a one-off test with
   `-e STORY_LLM_PROVIDER=opencode-go -e MODEL_CHEAP=<model OpenCode Go>`; update the
   `STORY_LLM_*` line in `services/ops/README.md`. Add `STORY_LLM_PROVIDER=` to
   `infra/secrets/ops.env.example` only if `STORY_LLM_MAX_REQUESTS` is already listed there.

## Acceptance criteria
- Test: the scoring request body contains `"response_format": {"type": "json_object"}`, and on
  OpenRouter also `"provider": {"require_parameters": true}`.
- Test: a `run_text` role request (writer-vn/reviewer via `role_client_from_env`) has neither
  `response_format` nor `provider` in its body.
- Test: `STORY_LLM_PROVIDER=opencode-go` + `MODEL_CHEAP=deepseek-v4.1-flash` + `OPENCODE_API_KEY`
  builds a client that posts to the OpenCode Go URL with the session header and without
  `require_parameters`; missing `OPENCODE_API_KEY` raises `ModelConfigError` naming that key;
  a model outside the OpenCode Go allow-list raises `ModelConfigError`.
- Test: an unknown `STORY_LLM_PROVIDER` raises `ModelConfigError`, and the CLI exits 2.
- Test: HTTP 404 on a JSON-mode request raises `ModelError` whose text mentions
  `response_format`; the key never appears in any error text.
- All existing tests stay green.

## Validation
```sh
cd services/ops && python3 -m unittest discover -s . -t . -p 'test_*.py'
python3 -m unittest discover -s scripts -p 'test_*.py'
python3 scripts/check_repo.py
python3 scripts/roadmap.py check
git diff --check
```

## Risk and rollback
Medium-low: one opt-in payload field and one env switch, covered by fake-transport tests.
Roll back by reverting the merge commit; `STORY_LLM_PROVIDER` unset keeps today's behaviour
apart from the JSON-mode fields.
