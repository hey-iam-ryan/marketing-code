# Assignment table

Values in the "Primary staff code" column are used for the `nv:<code>` label on the **record Issue**
(Ops creates it from the board card). Labels are the source of truth for the pipeline; the `Staff`
field in GitHub Projects is only used if POC #4 passes and the Director changes the convention.

| Work type | Primary staff code | Backup | Notes |
|---|---|---|---|
| Trend collection, topic research, research pack | `trend-scout` | `strategist` | Every figure needs a source (URL) |
| Find true strange stories, verify claims | `trend-scout` | `strategist` | Each claim ≥ 2 independent sources; never use other channels' videos as a source |
| Weekly plan, choose the angle, choose the script frame | `strategist` | `copywriter-vn` | Rotate script frames; never repeat the same frame 3 times in a row |
| VN script (scene-by-scene YAML) | `copywriter-vn` | `copywriter-en` | Follow the VN Channel Bible |
| EN script (localised from the brief, never machine-translated) | `copywriter-en` | `copywriter-vn` | Follow the EN Channel Bible |
| Captions, carousels, threads for each platform | `social-editor` | `copywriter-vn` / `copywriter-en` | No links in X posts |
| Thumbnails, carousel slides | `designer` | — | Text is inserted from a template |
| Content review, acceptance | `brand-guard` | — | **Must use a different model vendor from the writer** |
| Render video from the script (including effect design) | `video-factory` | — | On the server: voice → motion → render; effects are written by the `motion` role in Ops, not by you |
| Metrics, weekly reports, platform scorecards | `analyst` | `strategist` | X: read metrics only once, 7 days after publishing |
| Large feature that needs a spec | `claude-code` | `codex` | Claude Code writes the spec, then creates code cards for Claude Code / Codex |
| Video templates, UI, landing page | `claude-code` | `codex` | Comment `@claude` on the Issue |
| Scripts, automation, bug fixes, Dispatcher | `codex` | `claude-code` | Comment `@codex` on the Issue |

Content cards are created on **Hermes's Kanban board**; Ops creates a **`loai:noi-dung`** Issue in the
**`marketing-code`** repo as the record. Dev cards for `claude-code` and `codex` remain Issues in
`marketing-code`, carry `tt:*` mirrored from `tasks/`, and do not have the `loai:noi-dung` label.

## Selection rules
1. Choose the **primary staff member**. Use the backup only when handling an incident (see
   `xu-ly-su-co.md`).
2. Work that is not in the table: choose the closest staff member, mark `?` on the card, and say so in
   the morning report so the Director can add it to the table.
3. Work that has both a content part and a code part is **split into 2 cards**.
