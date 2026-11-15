# Plan: motion scene plan in JSON + free HTML, on OpenCode Go deepseek-v4.1-flash (T051)

Branch: `feat/motion-json-plan-deepseek`. Decision by the project owner (2026-11-15): hybrid
mode (JSON plan rendered by code, `custom` scenes in free HTML) and layout variants for the
existing 10 kit scenes. No new scene types in this round.

## Current state (verified 2026-11-15 on main `3eb8c93`)

- `services/ops/content/motion.py`: `build_motion_messages` sends `MOTION_SYSTEM_PROMPT`
  plus the script, the timeline, the assets and **every kit HTML/CSS file** (`load_kit`);
  the model returns one full HTML document (`MOTION_OUTPUT_MAX_TOKENS = 8000`).
  `compose_with_repairs` runs `static_check.check_html`, repairs one failing scene per request
  (max 2), then swaps failing scenes for presets (`presets.build_scene_section`), or rebuilds
  the whole composition from presets on global/unknown-id findings. `run_motion` writes
  `composition.html` and `render.request`; `run_preset` is the no-model path.
- `services/ops/content/llm.py`: `role_client_from_env` forces `provider="openrouter"` for
  every role except `writer-vn`/`reviewer` (which follow `TEXT_LLM_PROVIDER`). The
  `opencode-go` provider (`OPENCODE_API_KEY`, `x-opencode-session` header) already allows
  `deepseek-v4.1-flash`. `ChatClient.reply(..., response_format={"type": "json_object"})`
  exists (used by `content/scoring.py`).
- Caller: `services/ops/dispatcher.py` around line 3359 builds the motion client with
  `role_client_from_env("motion", ...)`.
- Deploy: `.github/workflows/deploy.yml` passes `vars.MODEL_MOTION`/`vars.TEXT_LLM_PROVIDER`
  to `scripts/write-ops-env.sh` (test: `scripts/test-write-ops-env.sh`); example file
  `infra/secrets/ops.env.example`.
- Kit: `services/video-factory/kit/scenes/*.html` (10 full sample documents), `styles.css`,
  `animations.css`, `presets/*.html` + `presets.py` (fills `{{NAME}}` placeholders with
  HTML-escaped values). `static_check.py` is an allowlist checker.

## Shared contract: the scene plan (both phases implement exactly this)

The model answers with one JSON object (JSON mode):

```json
{
  "scenes": [
    {"id": "s1", "template": "kinetic-quote", "variant": "left",
     "slots": {"kicker": "...", "lines": ["...", "..."], "emphasis": ["1998"]},
     "mood": "curious"},
    {"id": "s2", "template": "custom", "reason": "short reason",
     "html": "<section class=\"scene clip\" data-scene-id=\"s2\" ...>...</section>"}
  ]
}
```

- `id`: must match the script scene ids, same order, each exactly once.
- `template`: one of the 10 kit scene names (`big-number`, `clip-in-frame`,
  `illustrated-narrator`, `kinetic-quote`, `map`, `news-image-zoom`, `split-compare`,
  `sticker-pop`, `timeline`, `transition`) or `custom`.
- `variant`: one of the variants the catalog declares for that template; missing = the
  template's default variant.
- `slots`: per-template typed fields declared by the catalog (strings, short string lists,
  an `asset` path that must be in the package asset list, `emphasis` = substrings of the
  slot text to wrap in `.emphasis-marker`/`.emphasis-underline`). Unknown slots are an error;
  every string is length-capped and HTML-escaped by the renderer, never inserted raw.
- `mood` (only `illustrated-narrator`): `curious | surprised | humorous | reassuring`.
- `custom`: `html` is one `<section>` for that scene; it goes through `static_check` and the
  existing repair loop. Timing attributes are rewritten/validated by code, not trusted.
- Timing (`data-start`, `data-duration`, `--start`, `--d`) always comes from the measured
  `scene_durations`, never from the model.

## Phase 1 — Video Factory: catalog + deterministic renderer (worker 1)

Files: new `services/video-factory/scene_templates.py`, new `kit/templates/*.html` (or a
`<template>`-free equivalent the renderer fills), `kit/styles.css` (variant modifier classes),
`kit/README.md`, `services/video-factory/README.md`, new tests in
`services/video-factory/tests/`.

- `catalog() -> dict`: for each template, its variants (2–3 each, e.g. `left|right|center`,
  `full|split`, `calm|punchy`), its slots with type/limits/required flag, and a one-line
  "use when" hint. This dict is what Ops puts in the prompt (small; no full kit dump).
- `validate_scene_plan(plan, scene_ids, assets) -> (scenes, errors)`: per-scene structured
  errors (`scene_id`, `code`, `message`); an invalid scene does not invalidate the others.
- `render_scene(entry, *, scene_id, start_s, duration_s, assets) -> str`: one `<section>`
  using kit classes only; all text HTML-escaped; emphasis applied by escaped-substring match;
  word-reveal spans get `--i` indexes; respects the safe-area and font-size rules already in
  `MOTION_SYSTEM_PROMPT` via CSS, not via the model.
- Reuse `presets.build_shell` for the document wrapper (or extend it), so the root `<main>`
  stays identical to today.
- Tests: every template × every variant renders and passes `static_check.check_html` with
  the expected timeline; hostile slot text (`<script>`, `"` `onload=`, `url(http://…)`,
  `{{X}}`) stays inert; asset not in the list is rejected; unknown template/variant/slot and
  wrong id order give per-scene errors.

## Phase 2 — Ops: provider switch + hybrid motion flow (worker 2, after phase 1)

Files: `services/ops/content/llm.py`, `services/ops/content/motion.py`,
`services/ops/content/test_motion.py`, `services/ops/content/test_llm.py`,
`services/ops/README.md`, `infra/secrets/ops.env.example`, `.github/workflows/deploy.yml`,
`scripts/write-ops-env.sh`, `scripts/test-write-ops-env.sh`, `docs/` only if they describe
the motion prompt.

- `MOTION_LLM_PROVIDER` env (`openrouter` default, or `opencode-go`) for role `motion` in
  `role_client_from_env`; writer/reviewer keep `TEXT_LLM_PROVIDER`. Wire it through deploy
  like `TEXT_LLM_PROVIDER`.
- New prompt: system prompt keeps the security rules and design direction (variety between
  neighbour scenes, CTA last scene, emphasis, safe area) but asks for the JSON plan; the user
  message carries the script, timeline, assets and `catalog()` (escaped with
  `json_data_text`), plus the custom-scene HTML rules and only the CSS class list needed for
  custom scenes, not the full kit files. `response_format={"type": "json_object"}`.
- Flow in `compose_with_repairs` (keep the function name and return tuple so the dispatcher
  is unchanged): request plan → parse JSON → `validate_scene_plan`; if invalid scenes exist,
  one repair request for the plan entries only; still invalid → preset for those scenes.
  Template scenes → `render_scene`. Custom scenes → `static_check` + existing scene repair
  loop (max 2 total) → preset. Assemble the document, run `static_check` on the whole thing;
  global finding → full preset composition as today.
- `render.request.motion` adds `template_scenes`, `custom_scenes` (lists of ids) next to
  the existing `preset_scenes`, `repairs`, `requests`, `tokens`. Request cap for the role
  stays 3.
- Tests with a fake client: happy path all templates; mix with custom; broken JSON; bad
  entries repaired; bad entries falling back to preset; quota exhausted writes nothing;
  OpenCode Go provider selection and missing key error.

## Checks (both phases)

`python3 -m unittest discover -s services/video-factory -p 'test_*.py'`,
`python3 -m unittest discover -s services/ops -p 'test_*.py'` (from the directory the
existing CI uses), `python3 -m unittest discover -s scripts -p 'test_*.py'`,
`bash scripts/test-write-ops-env.sh`, `python3 scripts/check_repo.py`,
`python3 scripts/roadmap.py check`, `git diff --check`, `actionlint` for `deploy.yml`.

## Out of scope

New scene types, image-factory changes, changing `render.request` version, server deploy or
setting repository variables (the project owner does that).
